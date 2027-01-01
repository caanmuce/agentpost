/* AgentPost Progressive Enhancement JS — 100% Offline, Zero Dependencies */
(function () {
  "use strict";

  /* ---- Toast Helper ---- */
  function showToast(message) {
    var stack = document.getElementById("toast-stack");
    if (!stack || !message) return;
    var el = document.createElement("div");
    el.className = "toast";
    el.setAttribute("role", "status");
    el.textContent = message;
    stack.appendChild(el);
    window.setTimeout(function () {
      el.style.opacity = "0";
      el.style.transition = "opacity 180ms ease";
      window.setTimeout(function () {
        if (el.parentNode) el.parentNode.removeChild(el);
      }, 200);
    }, 2400);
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
      labelEl.textContent = "Copied!";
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
      btn.classList.toggle("is-active", btn.getAttribute("data-cal-view") === mode);
      btn.setAttribute("aria-pressed", btn.getAttribute("data-cal-view") === mode ? "true" : "false");
    });
    try {
      window.localStorage.setItem(VIEW_STORAGE_KEY, mode);
    } catch (_err) {}
  }

  function initCalendarView() {
    var gridEl = document.getElementById("calendar-grid-view");
    if (!gridEl) return;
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

  /* ---- File Dropzones ---- */
  function syncDropzone(zone) {
    var input = zone.querySelector('input[type="file"]');
    var nameEl = zone.querySelector("[data-dropzone-name]");
    if (!input || !nameEl) return;
    if (input.files && input.files.length > 0) {
      nameEl.textContent = input.files[0].name;
      zone.classList.add("has-file");
    } else {
      nameEl.textContent = "";
      zone.classList.remove("has-file");
    }
  }

  function initDropzones(root) {
    (root || document).querySelectorAll("[data-dropzone]").forEach(function (zone) {
      syncDropzone(zone);
    });
  }

  /* ---- Live Character Counter & Tag/Hashtag Chip Preview ---- */
  function updateCountersAndChips(root) {
    var scope = root || document;
    scope.querySelectorAll("[data-char-count]").forEach(function (input) {
      var targetId = input.getAttribute("data-char-count");
      var maxLen = input.getAttribute("data-char-max") || "";
      var out = document.getElementById(targetId);
      if (out) {
        out.textContent = maxLen ? input.value.length + " / " + maxLen : String(input.value.length);
      }
    });

    scope.querySelectorAll("[data-chip-preview]").forEach(function (input) {
      var targetId = input.getAttribute("data-chip-preview");
      var mode = input.getAttribute("data-chip-mode") || "comma";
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
        span.className = mode === "space" ? "chip chip--accent" : "chip";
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
            if (!resp.ok) return null;
            return resp.text();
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

  /* ---- Global Event Delegation ---- */
  document.addEventListener("click", function (ev) {
    var target = ev.target;

    var menuBtn = target.closest("[data-sidebar-toggle]");
    if (menuBtn) {
      ev.preventDefault();
      var sidebar = document.getElementById("app-sidebar");
      setSidebarOpen(!sidebar || !sidebar.classList.contains("is-open"));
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
      if (sourceEl) {
        window.agentpostCopyText(copyBtn, sourceEl.textContent || "");
      }
      return;
    }

    var tabBtn = target.closest("[data-mcp-tab]");
    if (tabBtn) {
      ev.preventDefault();
      var tabId = tabBtn.getAttribute("data-mcp-tab");
      var wrapper = tabBtn.closest("[data-mcp-tabs]");
      if (!wrapper) return;
      wrapper.querySelectorAll("[data-mcp-tab]").forEach(function (b) {
        b.classList.toggle("is-active", b === tabBtn);
      });
      wrapper.querySelectorAll("[data-mcp-panel]").forEach(function (p) {
        p.classList.toggle("is-active", p.getAttribute("data-mcp-panel") === tabId);
      });
      return;
    }

    var clearBtn = target.closest("[data-dropzone-clear]");
    if (clearBtn) {
      ev.preventDefault();
      ev.stopPropagation();
      var zone = clearBtn.closest("[data-dropzone]");
      if (zone) {
        var fileInput = zone.querySelector('input[type="file"]');
        if (fileInput) fileInput.value = "";
        syncDropzone(zone);
      }
      return;
    }
  });

  document.addEventListener("change", function (ev) {
    var target = ev.target;
    if (target.matches('[data-dropzone] input[type="file"]')) {
      syncDropzone(target.closest("[data-dropzone]"));
    }
  });

  document.addEventListener("input", function (ev) {
    var target = ev.target;
    if (target.matches("[data-cal-search]")) {
      applyCalendarSearch(target.value);
    }
    if (target.matches("[data-char-count], [data-chip-preview]")) {
      updateCountersAndChips(document);
    }
  });

  document.addEventListener("dragover", function (ev) {
    var zone = ev.target.closest && ev.target.closest("[data-dropzone]");
    if (zone) {
      ev.preventDefault();
      zone.classList.add("is-dragover");
    }
  });

  document.addEventListener("dragleave", function (ev) {
    var zone = ev.target.closest && ev.target.closest("[data-dropzone]");
    if (zone) zone.classList.remove("is-dragover");
  });

  document.addEventListener("drop", function (ev) {
    var zone = ev.target.closest && ev.target.closest("[data-dropzone]");
    if (!zone) return;
    ev.preventDefault();
    zone.classList.remove("is-dragover");
    var fileInput = zone.querySelector('input[type="file"]');
    if (fileInput && ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files.length > 0) {
      fileInput.files = ev.dataTransfer.files;
      syncDropzone(zone);
    }
  });

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") setSidebarOpen(false);
  });

  function initAll(root) {
    revealTauriButtons(root);
    initCalendarView();
    initDropzones(root);
    updateCountersAndChips(root);
    initOfflinePolling(root);
  }

  document.addEventListener("DOMContentLoaded", function () {
    initAll(document);
  });

  document.addEventListener("htmx:afterSwap", function (ev) {
    initAll((ev.detail && ev.detail.target) || document);
  });
})();
