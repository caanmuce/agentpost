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

  /* ---- Calendar View Toggle (Month | Week | List) & Search ---- */
  var VIEW_STORAGE_KEY = "agentpost_calendar_view";

  function normalizeCalendarView(view) {
    if (view === "week" || view === "list") return view;
    return "month"; // maps "grid" or unknown -> "month"
  }

  function applyCalendarView(view) {
    var monthEl = document.getElementById("calendar-grid-view");
    var weekEl = document.getElementById("calendar-week-view");
    var listEl = document.getElementById("calendar-list-view");
    if (!monthEl || !listEl) return;

    var mode = normalizeCalendarView(view);
    monthEl.style.display = mode === "month" ? "" : "none";
    if (weekEl) weekEl.style.display = mode === "week" ? "" : "none";
    listEl.style.display = mode === "list" ? "" : "none";

    document.querySelectorAll("[data-cal-view]").forEach(function (btn) {
      var btnMode = normalizeCalendarView(btn.getAttribute("data-cal-view"));
      var active = btnMode === mode;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });

    // Update topbar range label and prev/today/next links for Month vs Week
    var titleEl = document.getElementById("cal-period-title");
    if (titleEl) {
      var nextTitle =
        mode === "week"
          ? titleEl.getAttribute("data-week-label")
          : titleEl.getAttribute("data-month-label");
      if (nextTitle) titleEl.textContent = nextTitle;
    }

    ["cal-prev-btn", "cal-today-btn", "cal-next-btn"].forEach(function (id) {
      var link = document.getElementById(id);
      if (!link) return;
      var href =
        mode === "week"
          ? link.getAttribute("data-week-href")
          : link.getAttribute("data-month-href");
      if (href) link.setAttribute("href", href);
    });

    try {
      window.localStorage.setItem(VIEW_STORAGE_KEY, mode);
    } catch (_err) {}
  }

  function initCalendarView() {
    if (!document.getElementById("calendar-grid-view")) return;
    var params = new URLSearchParams(window.location.search);
    var saved = "month";
    try {
      saved = window.localStorage.getItem(VIEW_STORAGE_KEY) || "month";
    } catch (_err) {}
    if (params.has("week") && !params.has("month")) {
      saved = "week";
    }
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

  /* ---- Live Uploaded Video Preview (YouTube Long, YouTube Short, TikTok) ---- */
  var activeThumbObjectUrl = null;

  function basename(raw) {
    if (!raw) return "";
    var clean = raw.trim().replace(/\\/g, "/");
    var parts = clean.split("/");
    return parts[parts.length - 1] || clean;
  }

  function formatPreviewDate(isoVal) {
    if (!isoVal) return "Unscheduled";
    var d = new Date(isoVal);
    if (isNaN(d.getTime())) return isoVal.replace("T", " ");
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) +
      " · " +
      d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit", hour12: false });
  }

  function updateVideoPreview() {
    var root = document.querySelector("[data-video-preview]");
    if (!root) return;

    var titleInput = document.querySelector('input[name="title"]');
    var descInput = document.querySelector('textarea[name="description"]');
    var hashInput = document.querySelector('input[name="hashtags"]');
    var channelSelect = document.querySelector('select[name="channel_slug"]');
    var typeSelect = document.querySelector('select[name="content_type"]');
    var schedInput = document.querySelector('input[name="scheduled_local"]');
    var videoInput = document.querySelector('input[name="video_source"]');
    var privacyRadio = document.querySelector('input[name="privacy"]:checked');

    var title = (titleInput && titleInput.value.trim()) || "Untitled video";
    var desc = (descInput && descInput.value.trim()) || "";
    var hashtags =
      (hashInput && hashInput.value.trim()) ||
      root.getAttribute("data-hashtags") ||
      "";
    var contentType =
      (typeSelect && typeSelect.value) ||
      root.getAttribute("data-content-type") ||
      "youtube_long";
    var channelName = root.getAttribute("data-channel-name") || "Channel";
    var channelSlug = root.getAttribute("data-channel-slug") || "channel";

    if (channelSelect && channelSelect.selectedOptions && channelSelect.selectedOptions[0]) {
      var opt = channelSelect.selectedOptions[0];
      channelName = opt.getAttribute("data-name") || opt.textContent.trim();
      channelSlug = opt.getAttribute("data-slug") || opt.value;
    }

    var privacy =
      (privacyRadio && privacyRadio.value) ||
      root.getAttribute("data-privacy") ||
      "public";
    var privacyLabel = privacy.charAt(0).toUpperCase() + privacy.slice(1);
    var schedLabel = schedInput ? formatPreviewDate(schedInput.value) : (root.getAttribute("data-scheduled") || "");
    var videoName = basename(
      videoInput ? videoInput.value : (root.getAttribute("data-video-name") || "")
    );

    var isVertical = contentType === "youtube_short" || contentType === "short" || contentType === "tiktok";
    var isTikTok = contentType === "tiktok";

    var ytLongBox = document.getElementById("preview-youtube-long");
    var verticalBox = document.getElementById("preview-vertical-box");
    var badgeEl = document.getElementById("preview-format-badge");

    if (ytLongBox) ytLongBox.style.display = isVertical ? "none" : "";
    if (verticalBox) verticalBox.style.display = isVertical ? "" : "none";
    if (badgeEl) {
      badgeEl.textContent = isTikTok
        ? "TikTok · 9:16"
        : (isVertical ? "YouTube Short · 9:16" : "YouTube · 16:9");
    }

    // Populate YouTube 16:9 card
    var elYtTitle = document.getElementById("pv-yt-title");
    var elYtSub = document.getElementById("pv-yt-sub");
    var elYtDesc = document.getElementById("pv-yt-desc");
    var elYtAvatar = document.getElementById("pv-yt-avatar");
    var elYtFile = document.getElementById("pv-yt-filename");

    if (elYtTitle) elYtTitle.textContent = title;
    if (elYtSub) elYtSub.textContent = channelName + " · " + privacyLabel + (schedLabel ? " · " + schedLabel : "");
    if (elYtDesc) {
      var combinedDesc = [desc, hashtags].filter(Boolean).join(" ");
      elYtDesc.textContent = combinedDesc || "No description yet.";
    }
    if (elYtAvatar) elYtAvatar.textContent = (channelName.trim().charAt(0) || "A").toUpperCase();
    if (elYtFile) elYtFile.textContent = videoName || "16:9 thumbnail preview";

    // Populate Vertical 9:16 card (Shorts / TikTok)
    var elVPlatform = document.getElementById("pv-v-platform");
    var elVHandle = document.getElementById("pv-v-handle");
    var elVCaption = document.getElementById("pv-v-caption");
    var elVTags = document.getElementById("pv-v-tags");
    var elVFile = document.getElementById("pv-v-filename");

    if (elVPlatform) {
      elVPlatform.textContent = isTikTok ? "TikTok" : "Shorts";
      elVPlatform.style.color = isTikTok ? "var(--tt)" : "var(--yt)";
    }
    if (elVHandle) elVHandle.textContent = "@" + channelSlug;
    if (elVCaption) elVCaption.textContent = isTikTok ? (desc || title) : title;
    if (elVTags) elVTags.textContent = hashtags || (isVertical && !isTikTok ? "#shorts" : "");
    if (elVFile) elVFile.textContent = videoName || "9:16 vertical preview";
  }

  function applyLocalThumbPreview(file) {
    if (activeThumbObjectUrl) {
      URL.revokeObjectURL(activeThumbObjectUrl);
      activeThumbObjectUrl = null;
    }
    var imgs = document.querySelectorAll("[data-preview-thumb-img]");
    var placeholders = document.querySelectorAll("[data-preview-placeholder]");
    if (file) {
      activeThumbObjectUrl = URL.createObjectURL(file);
      imgs.forEach(function (img) {
        img.src = activeThumbObjectUrl;
        img.classList.add("is-visible");
      });
      placeholders.forEach(function (ph) {
        ph.style.display = "none";
      });
    } else {
      imgs.forEach(function (img) {
        var serverSrc = img.getAttribute("data-server-src") || "";
        if (serverSrc) {
          img.src = serverSrc;
          img.classList.add("is-visible");
        } else {
          img.removeAttribute("src");
          img.classList.remove("is-visible");
        }
      });
      placeholders.forEach(function (ph) {
        var hasServer = ph.getAttribute("data-has-server-thumb") === "1";
        ph.style.display = hasServer ? "none" : "";
      });
    }
  }

  /* ---- Offline Progressive Polling for [hx-get][hx-trigger^="every "] ---- */
  var activePollers = new WeakSet();

  function initOfflinePolling(root) {
    var scope = root || document;
    var targets = [];
    if (
      scope !== document &&
      typeof scope.matches === "function" &&
      scope.matches("[hx-get][hx-trigger]")
    ) {
      targets.push(scope);
    }
    scope.querySelectorAll("[hx-get][hx-trigger]").forEach(function (el) {
      targets.push(el);
    });
    targets.forEach(function (el) {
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
        if (inp) {
          inp.value = "";
          if (inp.hasAttribute("data-thumb-preview-file")) {
            applyLocalThumbPreview(null);
          }
        }
        syncFilePicker(picker);
      }
      return;
    }
  });

  document.addEventListener("change", function (ev) {
    var target = ev.target;
    if (target.matches('[data-file-picker] input[type="file"]')) {
      syncFilePicker(target.closest("[data-file-picker]"));
    }
    if (target.matches("[data-thumb-preview-file]")) {
      applyLocalThumbPreview(target.files && target.files[0] ? target.files[0] : null);
    }
    if (target.matches('select[name="channel_slug"]')) {
      var opt = target.selectedOptions && target.selectedOptions[0];
      var typeSel = document.querySelector('select[name="content_type"]');
      if (opt && typeSel) {
        var plat = opt.getAttribute("data-platform");
        if (plat === "tiktok" && typeSel.value !== "tiktok") {
          typeSel.value = "tiktok";
        } else if (plat === "youtube" && typeSel.value === "tiktok") {
          typeSel.value = "youtube_long";
        }
      }
      updateVideoPreview();
    } else if (target.matches('select[name="content_type"], input[name="privacy"], input[name="scheduled_local"]')) {
      updateVideoPreview();
    }
  });

  document.addEventListener("input", function (ev) {
    var target = ev.target;
    if (target.matches("[data-cal-search]")) {
      applyCalendarSearch(target.value);
    }
    if (target.matches("[data-char-count], [data-tag-preview]")) {
      updateCountersAndTags(document);
    }
    if (target.matches('input[name="title"], textarea[name="description"], input[name="hashtags"], input[name="video_source"], input[name="scheduled_local"]')) {
      updateVideoPreview();
    }
  });

  document.addEventListener("submit", function (ev) {
    var form = ev.target;
    if (form && form.hasAttribute && form.hasAttribute("data-confirm")) {
      var msg = form.getAttribute("data-confirm") || "Are you sure?";
      if (!window.confirm(msg)) {
        ev.preventDefault();
      }
    }
  });

  /* ---- Native Keyboard Shortcuts (ignored while typing in form controls) ---- */
  function isTypingTarget(el) {
    if (!el) return false;
    var tag = (el.tagName || "").toLowerCase();
    return tag === "input" || tag === "textarea" || tag === "select" || el.isContentEditable;
  }

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") {
      setSidebarOpen(false);
      if (document.activeElement && document.activeElement.matches("[data-cal-search]")) {
        document.activeElement.blur();
      }
      return;
    }
    if (ev.ctrlKey || ev.metaKey || ev.altKey || isTypingTarget(ev.target)) return;

    var key = ev.key.toLowerCase();
    if (key === "n") {
      ev.preventDefault();
      window.location.href = "/publications/new";
    } else if (ev.key === "/") {
      var search = document.querySelector("[data-cal-search]");
      if (search) {
        ev.preventDefault();
        search.focus();
      }
    } else if (key === "m" || key === "g") {
      if (document.getElementById("calendar-grid-view")) {
        ev.preventDefault();
        applyCalendarView("month");
      }
    } else if (key === "w") {
      if (document.getElementById("calendar-week-view")) {
        ev.preventDefault();
        applyCalendarView("week");
      }
    } else if (key === "l") {
      if (document.getElementById("calendar-list-view")) {
        ev.preventDefault();
        applyCalendarView("list");
      }
    } else if (ev.key === "[") {
      var prev = document.getElementById("cal-prev-btn");
      if (prev) {
        ev.preventDefault();
        window.location.href = prev.getAttribute("href");
      }
    } else if (ev.key === "]") {
      var next = document.getElementById("cal-next-btn");
      if (next) {
        ev.preventDefault();
        window.location.href = next.getAttribute("href");
      }
    } else if (key === "t") {
      var today = document.getElementById("cal-today-btn");
      if (today) {
        ev.preventDefault();
        window.location.href = today.getAttribute("href");
      }
    }
  });

  function initAll(root) {
    revealTauriButtons(root);
    initCalendarView();
    initFilePickers(root);
    updateCountersAndTags(root);
    updateVideoPreview();
    initOfflinePolling(root);
  }

  document.addEventListener("DOMContentLoaded", function () {
    initAll(document);
  });

  document.addEventListener("htmx:afterSwap", function (ev) {
    initAll((ev.detail && ev.detail.target) || document);
  });
})();
