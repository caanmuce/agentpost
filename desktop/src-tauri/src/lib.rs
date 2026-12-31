pub mod process;

use process::{generate_shutdown_token, pick_available_port, SidecarProcess};
use serde::Serialize;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, RunEvent, Url, WindowEvent};
use tauri_plugin_opener::OpenerExt;

const DEFAULT_PORT: u16 = 8765;
const HEALTH_TIMEOUT_SECS: u64 = 30;

struct SidecarState {
    port: u16,
    shutdown_token: String,
    child: Arc<Mutex<Option<SidecarProcess>>>,
}

#[derive(Clone, Serialize)]
struct SidecarErrorPayload {
    reason: String,
    stderr_tail: String,
}

fn resolve_sidecar_path() -> PathBuf {
    let exe_dir = std::env::current_exe()
        .ok()
        .and_then(|p| p.parent().map(|d| d.to_path_buf()))
        .unwrap_or_else(|| PathBuf::from("."));

    let bin_name = if cfg!(windows) {
        "agentpost-sidecar.exe"
    } else {
        "agentpost-sidecar"
    };
    let candidate = exe_dir.join(bin_name);
    if candidate.is_file() {
        return candidate;
    }

    // Development fallback: desktop/src-tauri/binaries/agentpost-sidecar-<triple>
    let target_name = if cfg!(windows) {
        "agentpost-sidecar-x86_64-pc-windows-msvc.exe"
    } else if cfg!(target_os = "macos") && cfg!(target_arch = "aarch64") {
        "agentpost-sidecar-aarch64-apple-darwin"
    } else if cfg!(target_os = "macos") {
        "agentpost-sidecar-x86_64-apple-darwin"
    } else {
        "agentpost-sidecar-x86_64-unknown-linux-gnu"
    };
    let dev_candidate = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("binaries")
        .join(target_name);
    if dev_candidate.is_file() {
        return dev_candidate;
    }
    candidate
}

fn focus_main_window(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn data_dir_path() -> PathBuf {
    if let Ok(raw) = std::env::var("AGENTPOST_DATA_DIR") {
        if !raw.trim().is_empty() {
            return PathBuf::from(raw.trim());
        }
    }
    dirs::home_dir()
        .unwrap_or_else(|| PathBuf::from("."))
        .join(".agentpost")
}

fn shutdown_sidecar(state: &SidecarState) {
    if let Ok(mut guard) = state.child.lock() {
        if let Some(mut proc) = guard.take() {
            proc.shutdown_and_kill(state.port, &state.shutdown_token);
        }
    }
}

fn emit_sidecar_error(app: &AppHandle, reason: String, stderr_tail: String) {
    let _ = app.emit(
        "sidecar-error",
        SidecarErrorPayload {
            reason,
            stderr_tail,
        },
    );
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let port = pick_available_port(DEFAULT_PORT);
    let shutdown_token = generate_shutdown_token();
    let child_arc: Arc<Mutex<Option<SidecarProcess>>> = Arc::new(Mutex::new(None));

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            focus_main_window(app);
        }))
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(SidecarState {
            port,
            shutdown_token: shutdown_token.clone(),
            child: Arc::clone(&child_arc),
        })
        .setup(move |app| {
            // System Tray setup (close-to-tray keeps background scheduler running)
            let open_item = MenuItem::with_id(app, "open", "Open AgentPost", true, None::<&str>)?;
            let run_item =
                MenuItem::with_id(app, "run_now", "Run Queue Now", true, None::<&str>)?;
            let data_item =
                MenuItem::with_id(app, "open_data", "Open Data Folder", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Quit AgentPost", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open_item, &run_item, &data_item, &quit_item])?;

            let mut tray_builder = TrayIconBuilder::new().menu(&menu).tooltip("AgentPost");
            if let Some(icon) = app.default_window_icon() {
                tray_builder = tray_builder.icon(icon.clone());
            }
            tray_builder
                .on_menu_event(move |app, event| match event.id.as_ref() {
                    "open" => focus_main_window(app),
                    "run_now" => {
                        let p = app.state::<SidecarState>().port;
                        thread::spawn(move || {
                            let url = format!("http://127.0.0.1:{}/api/worker/run-now", p);
                            let _ = ureq::post(&url).timeout(Duration::from_secs(30)).call();
                        });
                    }
                    "open_data" => {
                        let dir = data_dir_path();
                        let _ = std::fs::create_dir_all(&dir);
                        let _ = app
                            .opener()
                            .open_path(dir.to_string_lossy().to_string(), None::<&str>);
                    }
                    "quit" => {
                        let state = app.state::<SidecarState>();
                        shutdown_sidecar(&state);
                        app.exit(0);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        focus_main_window(tray.app_handle());
                    }
                })
                .build(app)?;

            // Spawn bundled Python sidecar
            let sidecar_path = resolve_sidecar_path();
            let port_str = port.to_string();
            let sidecar_str = sidecar_path.to_string_lossy().to_string();
            let handle = app.handle().clone();
            let child_slot = Arc::clone(&child_arc);

            match SidecarProcess::spawn(
                &sidecar_path,
                &["serve", "--host", "127.0.0.1", "--port", &port_str, "--desktop"],
                &[
                    ("AGENTPOST_DESKTOP_MODE", "1"),
                    ("AGENTPOST_MODE", "desktop"),
                    ("AGENTPOST_SIDECAR_PATH", &sidecar_str),
                    ("AGENTPOST_DESKTOP_SHUTDOWN_TOKEN", &shutdown_token),
                ],
            ) {
                Ok(proc) => {
                    if let Ok(mut guard) = child_slot.lock() {
                        *guard = Some(proc);
                    }
                }
                Err(err) => {
                    emit_sidecar_error(
                        &handle,
                        format!("Could not launch sidecar ({}): {}", sidecar_str, err),
                        String::new(),
                    );
                    return Ok(());
                }
            }

            // Poll /healthz in a background thread; navigate WebView once healthy
            thread::spawn(move || {
                let health_url = format!("http://127.0.0.1:{}/healthz", port);
                let deadline = Instant::now() + Duration::from_secs(HEALTH_TIMEOUT_SECS);

                while Instant::now() < deadline {
                    if let Ok(resp) = ureq::get(&health_url)
                        .timeout(Duration::from_millis(500))
                        .call()
                    {
                        if resp.status() == 200 {
                            if let Some(win) = handle.get_webview_window("main") {
                                if let Ok(url) =
                                    Url::parse(&format!("http://127.0.0.1:{}/", port))
                                {
                                    let _ = win.navigate(url);
                                }
                            }
                            return;
                        }
                    }

                    // Check if sidecar exited prematurely
                    if let Ok(mut guard) = child_slot.lock() {
                        if let Some(ref mut proc) = *guard {
                            if let Some(code) = proc.try_exit_code() {
                                let tail = proc.stderr_tail();
                                emit_sidecar_error(
                                    &handle,
                                    format!("Sidecar exited unexpectedly with code {}.", code),
                                    tail,
                                );
                                return;
                            }
                        }
                    }
                    thread::sleep(Duration::from_millis(250));
                }

                let tail = child_slot
                    .lock()
                    .ok()
                    .and_then(|g| g.as_ref().map(|p| p.stderr_tail()))
                    .unwrap_or_default();
                emit_sidecar_error(
                    &handle,
                    format!(
                        "Timed out waiting {}s for local AgentPost server on port {}.",
                        HEALTH_TIMEOUT_SECS, port
                    ),
                    tail,
                );
            });

            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .build(tauri::generate_context!())
        .expect("error while building AgentPost desktop application");

    app.run(|app_handle, event| {
        if let RunEvent::Exit = event {
            let state = app_handle.state::<SidecarState>();
            shutdown_sidecar(&state);
        }
    });
}
