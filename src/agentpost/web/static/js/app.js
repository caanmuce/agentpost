/* AgentPost Progressive Enhancement JS — 100% Offline, Zero Dependencies */
(function () {
  "use strict";

  function showToast(message) {
    var stack = document.getElementById("toast-stack");
    if (!stack || !message) return;
    var el = document.createElement("div");
    el.className = "toast";
    el.setAttribute("role", "status");
    el.textContent = message;
    stack.appendChild(el);
    window.setTimeout(function () {
      if (el.parentNode) el.parentNode.removeChild(el);
    }, 2000);
  }
  window.agentpostToast = showToast;

  /* ---- Tauri Native File Picker Bridge ---- */
  function hasTauriDialog() {
    return Boolean(
      window.__TAURI__ && window.__TAURI__.dialog && window.__TAURI__.dialog.open
    );
  }

  function revealTauriButtons(root) {
    if (!hasTauriDialog()) return;
    (root || document).querySelectorAll(".desktop-browse-btn").forEach(function (btn) {
      btn.style.display = "inline-flex";
    });
  }

  window.agentpostPickPath = async function (inputId, directory, extensions) {
    if (!hasTauriDialog()) return;
    var opts = { multiple: false, directory: Boolean(directory) };
    if (!directory && Array.isArray(extensions) && extensions.length > 0) {
      opts.filters = [{ name: "Media", extensions: extensions }];
    }
    var selected = await window.__TAURI__.dialog.open(opts);
    if (typeof selected === "string" && selected.length > 0) {
      var el = document.getElementById(inputId);
      if (el) {
        el.value = selected;
        el.dispatchEvent(new Event("input", { bubbles: true }));
      }
    }
  };

  /* ---- Copy to Clipboard ---- */
  window.agentpostCopyText = function (btn, text) {
    if (!navigator.clipboard) return;
    navigator.clipboard.writeText(text).then(function () {
      var labelEl = btn.querySelector("[data-copy-label]") || btn;
      var orig = labelEl.textContent;
      labelEl.textContent = "Copied";
      showToast("Copied to clipboard");
      window.setTimeout(function () {
        labelEl.textContent = orig;
      }, 1500);
    });
  };

  /* ---- Sidebar Drawer (< 900px) ---- */
  function setSidebarOpen(open) {
    var sidebar = document.getElementById("app-sidebar");
    var backdrop = document.getElementById("sidebar-backdrop");
    if (!sidebar || !backdrop) return;
    sidebar.classList.toggle("is-open", open);
    backdrop.classList.toggle("is-open", open);
  }

  /* ---- Calendar View Toggle (Grid | List) & Search ---- */
  var VIEW_STORAGE_KEY = "agentpost_calendar_view";

  function applyCalendarView(view) {
    var gridEl = document.getElementById("calendar-grid-view");
    var listEl = document.getElementById("calendar-list-view");
    if (!gridEl || !listEl) return;
    var mode = view === "list" ? "list" : "grid";
    gridEl.style.display = mode === "grid" ? "" : "none";
    listEl.style.display = mode === "list" ? "" : "none";
    document.querySelectorAll("[data-cal-view]").forEach(function (btn) {
      var active = btn.getAttribute("data-cal-view") === mode;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    try {
      window.localStorage.setItem(VIEW_STORAGE_KEY, mode);
    } catch (_err) {}
  }

  function initCalendarView() {
    if (!document.getElementById("calendar-grid-view")) return;
    var saved = "grid";
    try {
      saved = window.localStorage.getItem(VIEW_STORAGE_KEY) || "grid";
    } catch (_err) {}
    applyCalendarView(saved);
  }

  function applyCalendarSearch(query) {
    var q = (query || "").trim().toLowerCase();
    document.querySelectorAll("[data-search-item]").forEach(function (el) {
      var hay = (el.getAttribute("data-search-text") || "").toLowerCase();
      el.style.display = !q || hay.indexOf(q) !== -1 ? "" : "none";
    });
  }

  /* ---- Compact Inline File Pickers ---- */
  function syncFilePicker(picker) {
    var input = picker.querySelector('input[type="file"]');
    var nameEl = picker.querySelector("[data-file-name]");
    if (!input || !nameEl) return;
    var placeholder = nameEl.getAttribute("data-placeholder") || "No file selected";
    if (input.files && input.files.length > 0) {
      nameEl.textContent = input.files[0].name;
      picker.classList.add("has-file");
    } else {
      nameEl.textContent = placeholder;
      picker.classList.remove("has-file");
    }
  }

  function initFilePickers(root) {
    (root || document).querySelectorAll("[data-file-picker]").forEach(function (picker) {
      syncFilePicker(picker);
    });
  }

  /* ---- Live Character Counters & Plain Tag Previews ---- */
  function updateCountersAndTags(root) {
    var scope = root || document;
    scope.querySelectorAll("[data-char-count]").forEach(function (input) {
      var targetId = input.getAttribute("data-char-count");
      var maxLen = input.getAttribute("data-char-max") || "";
      var out = document.getElementById(targetId);
      if (out) {
        out.textContent = maxLen ? input.value.length + " / " + maxLen : String(input.value.length);
      }
    });

    scope.querySelectorAll("[data-tag-preview]").forEach(function (input) {
      var targetId = input.getAttribute("data-tag-preview");
      var mode = input.getAttribute("data-tag-mode") || "comma";
      var container = document.getElementById(targetId);
      if (!container) return;
      var raw = input.value.trim();
      container.innerHTML = "";
      if (!raw) return;
      var parts =
        mode === "space"
          ? raw.replace(/,/g, " ").split(/\s+/)
          : raw.replace(/;/g, ",").split(",");
      parts.forEach(function (part) {
        var cleaned = part.trim();
        if (!cleaned) return;
        var span = document.createElement("span");
        span.className = "tag-item";
        span.textContent = cleaned;
        container.appendChild(span);
      });
    });
  }

  /* ---- Offline Progressive Polling for [hx-get][hx-trigger^="every "] ---- */
  var activePollers = new WeakSet();

  function initOfflinePolling(root) {
    (root || document).querySelectorAll("[hx-get][hx-trigger]").forEach(function (el) {
      if (activePollers.has(el)) return;
      var trigger = el.getAttribute("hx-trigger") || "";
      var match = trigger.match(/^every\s+(\d+)s$/i);
      if (!match) return;
      activePollers.add(el);
      var intervalMs = Math.max(1000, parseInt(match[1], 10) * 1000);
      var url = el.getAttribute("hx-get");
      window.setTimeout(function () {
        if (!document.body.contains(el)) return;
        fetch(url, { headers: { Accept: "text/html" }, credentials: "same-origin" })
          .then(function (resp) {
            return resp.ok ? resp.text() : null;
          })
          .then(function (html) {
            if (!html || !document.body.contains(el)) return;
            var tmp = document.createElement("div");
            tmp.innerHTML = html.trim();
            var replacement = tmp.firstElementChild;
            if (replacement) {
              el.replaceWith(replacement);
              document.dispatchEvent(new CustomEvent("htmx:afterSwap", { detail: { target: replacement } }));
            }
          })
          .catch(function () {});
      }, intervalMs);
    });
  }

  /* ---- Delegated Listeners ---- */
  document.addEventListener("click", function (ev) {
    var target = ev.target;

    if (target.closest("[data-sidebar-toggle]")) {
      ev.preventDefault();
      var sb = document.getElementById("app-sidebar");
      setSidebarOpen(!sb || !sb.classList.contains("is-open"));
      return;
    }

    if (target.id === "sidebar-backdrop") {
      setSidebarOpen(false);
      return;
    }

    var viewBtn = target.closest("[data-cal-view]");
    if (viewBtn) {
      ev.preventDefault();
      applyCalendarView(viewBtn.getAttribute("data-cal-view"));
      return;
    }

    var moreBtn = target.closest("[data-cal-more]");
    if (moreBtn) {
      ev.preventDefault();
      var cell = moreBtn.closest(".cal-cell");
      if (cell) {
        var expanded = cell.classList.toggle("is-expanded");
        moreBtn.textContent = expanded ? "Show less" : moreBtn.getAttribute("data-cal-more");
      }
      return;
    }

    var copyBtn = target.closest("[data-copy-target]");
    if (copyBtn) {
      ev.preventDefault();
      var sourceEl = document.getElementById(copyBtn.getAttribute("data-copy-target"));
      if (sourceEl) window.agentpostCopyText(copyBtn, sourceEl.textContent || "");
      return;
    }

    var tabBtn = target.closest("[data-mcp-tab]");
    if (tabBtn) {
      ev.preventDefault();
      var tabId = tabBtn.getAttribute("data-mcp-tab");
      var wrap = tabBtn.closest("[data-mcp-tabs]");
      if (!wrap) return;
      wrap.querySelectorAll("[data-mcp-tab]").forEach(function (b) {
        b.classList.toggle("is-active", b === tabBtn);
      });
      wrap.querySelectorAll("[data-mcp-panel]").forEach(function (p) {
        p.classList.toggle("is-active", p.getAttribute("data-mcp-panel") === tabId);
      });
      return;
    }

    var clearBtn = target.closest("[data-file-clear]");
    if (clearBtn) {
      ev.preventDefault();
      var picker = clearBtn.closest("[data-file-picker]");
      if (picker) {
        var inp = picker.querySelector('input[type="file"]');
        if (inp) inp.value = "";
        syncFilePicker(picker);
      }
      return;
    }
  });

  document.addEventListener("change", function (ev) {
    if (ev.target.matches('[data-file-picker] input[type="file"]')) {
      syncFilePicker(ev.target.closest("[data-file-picker]"));
    }
  });

  document.addEventListener("input", function (ev) {
    if (ev.target.matches("[data-cal-search]")) {
      applyCalendarSearch(ev.target.value);
    }
    if (ev.target.matches("[data-char-count], [data-tag-preview]")) {
      updateCountersAndTags(document);
    }
  });

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") setSidebarOpen(false);
  });

  function initAll(root) {
    revealTauriButtons(root);
    initCalendarView();
    initFilePickers(root);
    updateCountersAndTags(root);
    initOfflinePolling(root);
  }

  document.addEventListener("DOMContentLoaded", function () {
    initAll(document);
  });

  document.addEventListener("htmx:afterSwap", function (ev) {
    initAll((ev.detail && ev.detail.target) || document);
  });
})();
