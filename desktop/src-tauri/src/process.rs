use rand::RngCore;
use std::collections::VecDeque;
use std::io::{BufRead, BufReader};
use std::net::TcpListener;
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

const MAX_STDERR_LINES: usize = 50;

/// Pick `preferred` port on 127.0.0.1 if available, otherwise allocate a free ephemeral port.
pub fn pick_available_port(preferred: u16) -> u16 {
    if let Ok(listener) = TcpListener::bind(("127.0.0.1", preferred)) {
        let port = listener.local_addr().map(|a| a.port()).unwrap_or(preferred);
        drop(listener);
        return port;
    }
    TcpListener::bind(("127.0.0.1", 0))
        .and_then(|l| l.local_addr())
        .map(|a| a.port())
        .unwrap_or(preferred)
}

/// Generate a 64-character cryptographically random hex token for `/api/desktop/shutdown`.
pub fn generate_shutdown_token() -> String {
    let mut bytes = [0u8; 32];
    rand::rngs::OsRng.fill_bytes(&mut bytes);
    bytes.iter().map(|b| format!("{:02x}", b)).collect()
}

/// Redact common secret patterns before displaying sidecar stderr diagnostics to the user.
pub fn redact_stderr_line(line: &str) -> String {
    let lower = line.to_ascii_lowercase();
    let sensitive_markers = [
        "bearer ",
        "access_token",
        "refresh_token",
        "client_secret",
        "private_key",
        "agentpost_api_token",
        "x-agentpost-shutdown-token",
        "agentpost_desktop_shutdown_token",
    ];
    if sensitive_markers.iter().any(|m| lower.contains(m)) {
        return "[REDACTED LINE CONTAINING SENSITIVE CREDENTIAL]".to_string();
    }
    line.to_string()
}

#[cfg(windows)]
mod win_job {
    use std::os::windows::io::AsRawHandle;
    use std::process::Child;
    use windows_sys::Win32::Foundation::{CloseHandle, HANDLE};
    use windows_sys::Win32::System::JobObjects::{
        AssignProcessToJobObject, CreateJobObjectW, JobObjectExtendedLimitInformation,
        SetInformationJobObject, TerminateJobObject, JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
    };

    pub struct JobHandle(HANDLE);

    // SAFETY: Windows Job Object handles are kernel handles safe to transfer across threads.
    unsafe impl Send for JobHandle {}

    impl JobHandle {
        pub fn attach(child: &Child) -> Option<Self> {
            unsafe {
                let job = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if job.is_null() {
                    return None;
                }
                let mut info: JOBOBJECT_EXTENDED_LIMIT_INFORMATION = std::mem::zeroed();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                let ok = SetInformationJobObject(
                    job,
                    JobObjectExtendedLimitInformation,
                    &info as *const _ as *const _,
                    std::mem::size_of::<JOBOBJECT_EXTENDED_LIMIT_INFORMATION>() as u32,
                );
                if ok == 0 {
                    CloseHandle(job);
                    return None;
                }
                let proc_handle = child.as_raw_handle() as HANDLE;
                if AssignProcessToJobObject(job, proc_handle) == 0 {
                    CloseHandle(job);
                    return None;
                }
                Some(Self(job))
            }
        }

        pub fn terminate(&self) {
            unsafe {
                TerminateJobObject(self.0, 1);
            }
        }
    }

    impl Drop for JobHandle {
        fn drop(&mut self) {
            unsafe {
                CloseHandle(self.0);
            }
        }
    }
}

/// Manages the lifecycle of the bundled PyInstaller sidecar and its entire process tree.
pub struct SidecarProcess {
    child: Child,
    stderr_lines: Arc<Mutex<VecDeque<String>>>,
    #[cfg(windows)]
    job: Option<win_job::JobHandle>,
}

impl SidecarProcess {
    /// Spawn a process in its own process group (Unix) or Job Object + CREATE_NO_WINDOW (Windows).
    pub fn spawn(program: &Path, args: &[&str], envs: &[(&str, &str)]) -> std::io::Result<Self> {
        let mut cmd = Command::new(program);
        cmd.args(args)
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::piped());

        // Desktop sidecar binds exclusively to loopback and is controlled by the local WebView
        // and tray menu; shadow any inherited or .env AGENTPOST_API_TOKEN so UI/tray calls don't 401.
        cmd.env("AGENTPOST_API_TOKEN", "");

        for (k, v) in envs {
            cmd.env(k, v);
        }

        #[cfg(unix)]
        {
            use std::os::unix::process::CommandExt;
            // SAFETY: setpgid(0, 0) is async-signal-safe and isolates the sidecar process group.
            unsafe {
                cmd.pre_exec(|| {
                    if libc::setpgid(0, 0) != 0 {
                        return Err(std::io::Error::last_os_error());
                    }
                    Ok(())
                });
            }
        }

        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            const CREATE_NO_WINDOW: u32 = 0x0800_0000;
            cmd.creation_flags(CREATE_NO_WINDOW);
        }

        let mut child = cmd.spawn()?;

        #[cfg(windows)]
        let job = win_job::JobHandle::attach(&child);

        let stderr_lines = Arc::new(Mutex::new(VecDeque::with_capacity(MAX_STDERR_LINES)));
        if let Some(stderr) = child.stderr.take() {
            let sink = Arc::clone(&stderr_lines);
            thread::spawn(move || {
                let reader = BufReader::new(stderr);
                for line in reader.lines().map_while(Result::ok) {
                    let safe = redact_stderr_line(&line);
                    if let Ok(mut buf) = sink.lock() {
                        if buf.len() >= MAX_STDERR_LINES {
                            buf.pop_front();
                        }
                        buf.push_back(safe);
                    }
                }
            });
        }

        Ok(Self {
            child,
            stderr_lines,
            #[cfg(windows)]
            job,
        })
    }

    pub fn pid(&self) -> u32 {
        self.child.id()
    }

    pub fn try_exit_code(&mut self) -> Option<i32> {
        match self.child.try_wait() {
            Ok(Some(status)) => Some(status.code().unwrap_or(-1)),
            _ => None,
        }
    }

    pub fn stderr_tail(&self) -> String {
        self.stderr_lines
            .lock()
            .map(|buf| buf.iter().cloned().collect::<Vec<_>>().join("\n"))
            .unwrap_or_default()
    }

    /// Gracefully request shutdown over localhost HTTP, then kill the entire process tree.
    pub fn shutdown_and_kill(&mut self, port: u16, shutdown_token: &str) {
        let url = format!("http://127.0.0.1:{}/api/desktop/shutdown", port);
        let _ = ureq::post(&url)
            .set("X-AgentPost-Shutdown-Token", shutdown_token)
            .timeout(Duration::from_secs(2))
            .call();

        let deadline = Instant::now() + Duration::from_secs(3);
        while Instant::now() < deadline {
            if self.try_exit_code().is_some() {
                return;
            }
            thread::sleep(Duration::from_millis(100));
        }

        self.terminate_tree();
    }

    /// Terminate the sidecar and all of its child processes (handles PyInstaller `--onefile` child).
    pub fn terminate_tree(&mut self) {
        #[cfg(unix)]
        {
            let pgid = self.child.id() as libc::pid_t;
            // SAFETY: Sends SIGTERM to the isolated process group created in pre_exec.
            unsafe {
                libc::kill(-pgid, libc::SIGTERM);
            }
            let deadline = Instant::now() + Duration::from_secs(2);
            while Instant::now() < deadline {
                if self.try_exit_code().is_some() {
                    return;
                }
                thread::sleep(Duration::from_millis(50));
            }
            // Fallback SIGKILL for any stubborn child in the group.
            unsafe {
                libc::kill(-pgid, libc::SIGKILL);
            }
            let _ = self.child.wait();
        }

        #[cfg(windows)]
        {
            if let Some(ref job) = self.job {
                job.terminate();
            }
            let _ = self.child.kill();
            let _ = self.child.wait();
        }
    }
}

impl Drop for SidecarProcess {
    fn drop(&mut self) {
        if self.try_exit_code().is_none() {
            self.terminate_tree();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_pick_available_port_prefers_free_and_falls_back_when_occupied() {
        let holder = TcpListener::bind(("127.0.0.1", 0)).expect("bind ephemeral port");
        let busy_port = holder.local_addr().unwrap().port();

        let fallback = pick_available_port(busy_port);
        assert_ne!(fallback, busy_port);
        assert!(fallback > 0);
        drop(holder);

        // Verify that a genuinely free preferred port is returned as-is (retry a few
        // ephemeral candidates in case the OS transiently reuses one on busy CI runners).
        let mut matched_preferred = false;
        for _ in 0..5 {
            let probe = TcpListener::bind(("127.0.0.1", 0)).expect("bind free probe port");
            let free_port = probe.local_addr().unwrap().port();
            drop(probe);
            if pick_available_port(free_port) == free_port {
                matched_preferred = true;
                break;
            }
        }
        assert!(
            matched_preferred,
            "expected pick_available_port to return an available preferred port"
        );
    }

    #[test]
    fn test_generate_shutdown_token_is_random_64_hex_chars() {
        let t1 = generate_shutdown_token();
        let t2 = generate_shutdown_token();
        assert_eq!(t1.len(), 64);
        assert!(t1.chars().all(|c| c.is_ascii_hexdigit()));
        assert_ne!(t1, t2);
    }

    #[test]
    fn test_redact_stderr_line_hides_secrets() {
        assert_eq!(
            redact_stderr_line("Authorization: Bearer SUPER_SECRET"),
            "[REDACTED LINE CONTAINING SENSITIVE CREDENTIAL]"
        );
        assert_eq!(
            redact_stderr_line("INFO: Uvicorn running on http://127.0.0.1:8765"),
            "INFO: Uvicorn running on http://127.0.0.1:8765"
        );
    }

    #[cfg(unix)]
    #[test]
    fn test_terminate_tree_kills_process_group_children() {
        let mut proc = SidecarProcess::spawn(
            Path::new("/bin/sh"),
            &["-c", "sleep 60 & echo child_started >&2; wait"],
            &[],
        )
        .expect("spawn shell process group");

        let pgid = proc.pid() as libc::pid_t;
        thread::sleep(Duration::from_millis(200));
        assert!(proc.stderr_tail().contains("child_started"));

        proc.terminate_tree();
        thread::sleep(Duration::from_millis(100));

        // Signal 0 on the negative pgid returns ESRCH (-1) once every process in the group is gone.
        let alive = unsafe { libc::kill(-pgid, 0) };
        assert_eq!(alive, -1);
    }

    #[cfg(unix)]
    #[test]
    fn test_spawn_strips_inherited_api_token_env() {
        // Verify that AGENTPOST_API_TOKEN is overridden to "" (shadowing inherited env & .env).
        std::env::set_var("AGENTPOST_API_TOKEN", "INHERITED_SYNTH_TOKEN");
        let mut proc = SidecarProcess::spawn(
            Path::new("/bin/sh"),
            &[
                "-c",
                "if [ -n \"${AGENTPOST_API_TOKEN+x}\" ] && [ -z \"$AGENTPOST_API_TOKEN\" ]; then echo token_shadowed >&2; else echo token_leaked >&2; fi",
            ],
            &[],
        )
        .expect("spawn env check");

        let deadline = Instant::now() + Duration::from_secs(2);
        while proc.try_exit_code().is_none() && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(25));
        }
        thread::sleep(Duration::from_millis(50));
        std::env::remove_var("AGENTPOST_API_TOKEN");

        let tail = proc.stderr_tail();
        assert!(tail.contains("token_shadowed"), "unexpected stderr: {tail}");
        assert!(!tail.contains("token_leaked"), "unexpected stderr: {tail}");
    }
}
