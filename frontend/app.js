/* BookMyShow 24/7 Ticket Availability Monitor - Vanilla JS Dashboard */

const state = {
  activeTab: "overview",
  watches: [],
  overview: null,
  simulatorEnabled: true,
  timezone: "Asia/Kolkata",
  cities: [],
  selectedCitySlug: "hyderabad",
  discoveredTheatres: [],
  selectedTheatreIds: new Set(),
  campaigns: [],
};

const TAB_META = {
  overview: ["Overview", "Real-time monitoring status & availability summary"],
  discovery: ["City Discovery", "Discover theatres across a city and monitor one movie everywhere"],
  watchlist: ["Watchlist", "Add, edit, pause, check, and inspect BookMyShow watches"],
  notifications: ["Notifications", "Deduplicated ntfy Android & SMTP email alert history"],
  settings: ["Settings", "Configure intervals, ntfy push, SMTP email, and timezone"],
  logs: ["Logs", "Live background monitoring and error logs"],
};

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtTime(iso) {
  if (!iso) return "Never";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  try {
    return d.toLocaleString("en-IN", {
      timeZone: state.timezone || "Asia/Kolkata",
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: true,
    });
  } catch {
    return d.toLocaleString();
  }
}

function statusBadge(status, isSimulated = false) {
  const s = (status || "WAITING").toUpperCase();
  const label = s.replace("_", " ");
  const sim = isSimulated ? `<span class="badge badge-SIM">SIMULATED</span>` : "";
  return `<span class="badge badge-${esc(s)}">${esc(label)}</span>${sim}`;
}

function toast(message, kind = "info") {
  const box = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4200);
}

async function api(path, options = {}) {
  const opts = {
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  const resp = await fetch(path, opts);
  if (resp.status === 401 && path !== "/api/auth/login") {
    showLogin();
    throw new Error("Please sign in.");
  }
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    const errMsg = (data && (data.detail || data.message)) || `HTTP ${resp.status}`;
    throw new Error(typeof errMsg === "string" ? errMsg : JSON.stringify(errMsg));
  }
  return data;
}

function showLogin() {
  document.getElementById("app-shell").classList.add("hidden");
  document.getElementById("login-view").classList.remove("hidden");
}

function showApp() {
  document.getElementById("login-view").classList.add("hidden");
  document.getElementById("app-shell").classList.remove("hidden");
}

function openModal(id) {
  document.getElementById(id).classList.remove("hidden");
}
function closeModal(id) {
  document.getElementById(id).classList.add("hidden");
}

function switchTab(tab) {
  state.activeTab = tab;
  document.querySelectorAll(".nav-item").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tab);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tab}`);
  });
  const [title, sub] = TAB_META[tab] || ["Dashboard", ""];
  document.getElementById("page-title").textContent = title;
  document.getElementById("page-subtitle").textContent = sub;

  if (tab === "overview") loadOverviewAndWatches();
  if (tab === "discovery") loadDiscoveryTab();
  if (tab === "watchlist") loadWatches();
  if (tab === "notifications") loadNotifications();
  if (tab === "settings") loadSettings();
  if (tab === "logs") loadLogs();
}

async function loadOverviewAndWatches() {
  try {
    const [ov, watches, notifs] = await Promise.all([
      api("/api/overview"),
      api("/api/watches"),
      api("/api/notifications?limit=6"),
    ]);
    state.overview = ov;
    state.watches = watches;
    state.timezone = ov.timezone || "Asia/Kolkata";
    state.simulatorEnabled = Boolean(ov.simulator_enabled);

    document.getElementById("sidebar-tz").textContent = state.timezone;
    const sched = document.getElementById("scheduler-status");
    sched.classList.toggle("online", Boolean(ov.scheduler_running));
    sched.querySelector("span:last-child").textContent = ov.scheduler_running
      ? `Scheduler ON (${ov.scheduled_jobs} jobs)`
      : "Scheduler OFF";

    document.getElementById("kpi-active").textContent = ov.total_active_watches;
    document.getElementById("kpi-total-meta").textContent = `${ov.total_watches} total | ${ov.paused_watches} paused`;
    document.getElementById("kpi-available").textContent = ov.available_screenings;
    document.getElementById("kpi-seats").textContent = ov.available_seat_matches;
    document.getElementById("kpi-soldout").textContent = ov.sold_out_screenings;
    document.getElementById("kpi-errors").textContent = ov.failed_monitoring_tasks;
    document.getElementById("kpi-last-activity").textContent = fmtTime(ov.last_monitoring_activity);
    document.getElementById("kpi-last-summary").textContent = ov.last_activity_summary || "No checks recorded yet";

    renderWatchTable(watches.slice(0, 6), "overview-watches", true);
    renderAlertCards(notifs);
    renderWatchTable(watches, "watchlist-table", false);
    document.getElementById("watchlist-count").textContent = `${watches.length} watch(es)`;
  } catch (err) {
    toast(err.message, "err");
  }
}

async function loadWatches() {
  try {
    const watches = await api("/api/watches");
    state.watches = watches;
    renderWatchTable(watches, "watchlist-table", false);
    document.getElementById("watchlist-count").textContent = `${watches.length} watch(es)`;
  } catch (err) {
    toast(err.message, "err");
  }
}

function formatSeatFilter(w) {
  const parts = [];
  if (w.preferred_row) parts.push(`Row ${w.preferred_row}`);
  if (w.seat_range_start || w.seat_range_end) parts.push(`${w.seat_range_start || 1}-${w.seat_range_end || "end"}`);
  if (w.min_consecutive_seats > 1) parts.push(`${w.min_consecutive_seats}+ adj`);
  return parts.length ? parts.join(" · ") : "Any seat";
}

function renderWatchTable(watches, containerId, compact) {
  const el = document.getElementById(containerId);
  if (!watches.length) {
    el.innerHTML = `<div class="empty-state">No watches yet. Click <strong>+ Add Watch</strong> to paste a BookMyShow URL.</div>`;
    return;
  }

  const rows = watches
    .map((w) => {
      const seatPills = (w.matched_seats || [])
        .map((s) => `<span class="seat-pill">${esc(s)}</span>`)
        .join("");
      const errHtml = w.last_error
        ? `<div class="error-inline">[${esc(w.last_error_code || "ERROR")}] ${esc(w.last_error)}</div>`
        : "";
      const toggleBtn = w.is_paused
        ? `<button class="btn btn-secondary btn-sm" data-act="resume" data-id="${w.id}">Resume</button>`
        : `<button class="btn btn-secondary btn-sm" data-act="pause" data-id="${w.id}">Pause</button>`;

      return `
        <tr>
          <td>
            <strong>${esc(w.movie_name || w.name)}</strong>
            <div class="hint-text">${esc(w.theatre_name || "Any theatre")}${w.screen_number ? ` · Screen ${esc(w.screen_number)}` : ""}</div>
            ${seatPills ? `<div style="margin-top:4px;">${seatPills}</div>` : ""}
          </td>
          <td>
            <div>${esc(w.show_date || "Any date")}</div>
            <div class="hint-text">${esc(w.showtime || "Any time")}</div>
          </td>
          ${compact ? "" : `<td><div>${esc(formatSeatFilter(w))}</div><div class="hint-text">Every ${w.interval_seconds}s</div></td>`}
          <td>
            ${statusBadge(w.status, w.is_simulated)}
            ${errHtml}
          </td>
          ${compact ? "" : `<td><div>${esc(fmtTime(w.last_successful_check))}</div><div class="hint-text">Try: ${esc(fmtTime(w.last_attempted_check))}</div></td>`}
          <td>
            <div class="btn-group">
              <button class="btn btn-secondary btn-sm" data-act="details" data-id="${w.id}">Details</button>
              <button class="btn btn-secondary btn-sm" data-act="check" data-id="${w.id}">Check</button>
              ${compact ? "" : toggleBtn}
              ${compact ? "" : `<button class="btn btn-secondary btn-sm" data-act="edit" data-id="${w.id}">Edit</button>`}
              ${compact ? "" : `<button class="btn btn-danger btn-sm" data-act="delete" data-id="${w.id}">Delete</button>`}
            </div>
          </td>
        </tr>`;
    })
    .join("");

  el.innerHTML = `
    <table>
      <thead>
        <tr>
          <th>Movie / Theatre</th>
          <th>Date / Time</th>
          ${compact ? "" : "<th>Filters / Interval</th>"}
          <th>Status</th>
          ${compact ? "" : "<th>Last OK Check</th>"}
          <th>Actions</th>
        </tr>
      </thead>
      <tbody>${rows}</tbody>
    </table>`;
}

function renderAlertCards(items) {
  const el = document.getElementById("overview-alerts");
  if (!items.length) {
    el.innerHTML = `<div class="empty-state">No notifications sent yet.</div>`;
    return;
  }
  el.innerHTML = items
    .map(
      (n) => `
      <div class="alert-item">
        <div class="alert-item-top">
          <span>${esc(n.title)}</span>
          <span class="badge badge-${esc(n.status)}">${esc(n.channel)} · ${esc(n.status)}</span>
        </div>
        <div class="alert-item-meta">
          ${esc(fmtTime(n.sent_at))}
          ${n.verified_seats?.length ? ` · Seats: ${esc(n.verified_seats.join(", "))}` : ""}
          ${n.is_simulated ? ` <span class="badge badge-SIM">SIM</span>` : ""}
        </div>
      </div>`
    )
    .join("");
}

async function loadNotifications() {
  try {
    const items = await api("/api/notifications?limit=100");
    const el = document.getElementById("notifications-table");
    if (!items.length) {
      el.innerHTML = `<div class="empty-state">No notification history yet.</div>`;
      return;
    }
    const rows = items
      .map(
        (n) => `
        <tr>
          <td>${esc(fmtTime(n.sent_at))}</td>
          <td><strong>${esc(n.channel.toUpperCase())}</strong></td>
          <td>
            <div>${esc(n.title)} ${n.is_simulated ? '<span class="badge badge-SIM">SIMULATED</span>' : ""} ${n.is_test ? '<span class="badge badge-PAUSED">TEST</span>' : ""}</div>
            <div class="hint-text">${esc(n.availability_type)}${n.verified_seats?.length ? ` · Seats: ${esc(n.verified_seats.join(", "))}` : ""}</div>
            ${n.action_url ? `<a class="hint-text" style="color:#7dd3fc;" href="${esc(n.action_url)}" target="_blank" rel="noopener">Open in BookMyShow &rarr;</a>` : ""}
          </td>
          <td>
            <span class="badge badge-${esc(n.status)}">${esc(n.status)}</span>
            ${n.error_detail ? `<div class="error-inline">${esc(n.error_detail)}</div>` : ""}
          </td>
          <td><code>${esc((n.event_key || "").slice(0, 12))}…</code></td>
        </tr>`
      )
      .join("");

    el.innerHTML = `
      <table>
        <thead><tr><th>Time (IST)</th><th>Channel</th><th>Alert</th><th>Status</th><th>Dedup Key</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>`;
  } catch (err) {
    toast(err.message, "err");
  }
}

async function loadSettings() {
  try {
    const s = await api("/api/settings");
    document.getElementById("set-interval").value = s.default_interval_seconds ?? 120;
    document.getElementById("set-timezone").value = s.timezone || "Asia/Kolkata";
    document.getElementById("set-fetch-mode").value = s.fetch_mode || "auto";

    document.getElementById("set-ntfy-enabled").checked = Boolean(s.ntfy_enabled);
    document.getElementById("set-ntfy-server").value = s.ntfy_server_url || "https://ntfy.sh";
    document.getElementById("set-ntfy-topic").value = s.ntfy_topic || "";
    document.getElementById("set-ntfy-priority").value = s.ntfy_priority ?? 5;
    document.getElementById("set-ntfy-token").value = s.ntfy_token || "";

    document.getElementById("set-email-enabled").checked = Boolean(s.email_enabled);
    document.getElementById("set-smtp-host").value = s.smtp_host || "";
    document.getElementById("set-smtp-port").value = s.smtp_port ?? 587;
    document.getElementById("set-smtp-user").value = s.smtp_username || "";
    document.getElementById("set-smtp-pass").value = s.smtp_password || "";
    document.getElementById("set-smtp-from").value = s.smtp_from_email || "";
    document.getElementById("set-email-to").value = s.email_to || "";
    document.getElementById("set-smtp-tls").checked = Boolean(s.smtp_use_tls);
    document.getElementById("set-smtp-ssl").checked = Boolean(s.smtp_use_ssl);
  } catch (err) {
    toast(err.message, "err");
  }
}

async function loadLogs() {
  try {
    const level = document.getElementById("log-level-filter").value;
    const url = level ? `/api/logs?level=${encodeURIComponent(level)}` : "/api/logs";
    const logs = await api(url);
    const box = document.getElementById("logs-viewer");
    if (!logs.length) {
      box.innerHTML = `<div class="empty-state">No logs captured yet.</div>`;
      return;
    }
    box.innerHTML = logs
      .map(
        (l) =>
          `<div class="log-line"><span class="muted">${esc(fmtTime(l.timestamp))}</span> <span class="log-level-${esc(l.level)}">[${esc(l.level)}]</span> <strong>${esc(l.logger)}</strong>: ${esc(l.message)}</div>`
      )
      .join("");
  } catch (err) {
    toast(err.message, "err");
  }
}

function resetWatchForm() {
  document.getElementById("watch-form").reset();
  document.getElementById("w-id").value = "";
  document.getElementById("w-min-consec").value = 2;
  document.getElementById("w-interval").value = 120;
  document.getElementById("inspect-feedback").textContent = "";
  document.getElementById("watch-form-error").classList.add("hidden");
  document.getElementById("watch-modal-title").textContent = "Add BookMyShow Watch";
}

function openEditWatch(watchId) {
  const w = state.watches.find((x) => x.id === watchId);
  if (!w) return;
  resetWatchForm();
  document.getElementById("watch-modal-title").textContent = `Edit Watch #${w.id}`;
  document.getElementById("w-id").value = w.id;
  document.getElementById("w-primary-url").value = w.primary_url || "";
  document.getElementById("w-movie").value = w.movie_name || "";
  document.getElementById("w-theatre").value = w.theatre_name || "";
  document.getElementById("w-screen").value = w.screen_number || "";
  document.getElementById("w-date").value = w.show_date || "";
  document.getElementById("w-showtime").value = w.showtime || "";
  document.getElementById("w-row").value = w.preferred_row || "";
  document.getElementById("w-range-start").value = w.seat_range_start ?? "";
  document.getElementById("w-range-end").value = w.seat_range_end ?? "";
  document.getElementById("w-min-consec").value = w.min_consecutive_seats ?? 1;
  document.getElementById("w-interval").value = w.interval_seconds ?? 120;
  document.getElementById("w-city").value = w.city || "";
  document.getElementById("w-movie-url").value = w.movie_url || "";
  document.getElementById("w-theatre-url").value = w.theatre_url || "";
  document.getElementById("w-showtime-url").value = w.showtime_url || "";
  document.getElementById("w-seat-url").value = w.seat_layout_url || "";
  openModal("watch-modal");
}

async function openWatchDetails(watchId) {
  try {
    const data = await api(`/api/watches/${watchId}`);
    const w = data.watch;
    document.getElementById("detail-title").innerHTML = `${esc(w.movie_name || w.name)} ${statusBadge(w.status, w.is_simulated)}`;
    document.getElementById("detail-subtitle").textContent = `${w.theatre_name || "Any theatre"}${w.screen_number ? ` · Screen ${w.screen_number}` : ""} · ${w.show_date || "Any date"} ${w.showtime || ""}`;

    const simControls = state.simulatorEnabled
      ? `
      <div class="detail-section">
        <div class="sim-bar">
          <span class="sim-bar-label">SIMULATOR (TEST ONLY):</span>
          <button class="btn btn-secondary btn-sm" data-sim="sold_out" data-id="${w.id}">Sold Out</button>
          <button class="btn btn-secondary btn-sm" data-sim="reopened" data-id="${w.id}">Reopen Showtime</button>
          <button class="btn btn-secondary btn-sm" data-sim="available_seats" data-id="${w.id}">Seats ${esc((w.preferred_row || "K").split(",")[0])}17-${esc((w.preferred_row || "K").split(",")[0])}18</button>
          <button class="btn btn-danger btn-sm" data-sim="waf_error" data-id="${w.id}">WAF 403 Error</button>
        </div>
      </div>`
      : "";

    const availRows = data.availability_history.length
      ? data.availability_history
          .map(
            (a) => `<tr><td>${esc(fmtTime(a.detected_at))}</td><td><strong>${esc(a.event_type)}</strong> ${a.is_simulated ? '<span class="badge badge-SIM">SIM</span>' : ""}</td><td>${esc(a.previous_status)} &rarr; ${esc(a.new_status)}</td><td>${esc(a.details)}</td></tr>`
          )
          .join("")
      : `<tr><td colspan="4" class="empty-state">No availability transitions recorded yet.</td></tr>`;

    const checkRows = data.check_history.length
      ? data.check_history
          .map(
            (c) => `<tr><td>${esc(fmtTime(c.checked_at))}</td><td>${esc(c.fetch_method)} ${c.is_simulated ? '<span class="badge badge-SIM">SIM</span>' : ""}</td><td><span class="badge badge-${c.success ? esc(c.resulting_status) : "ERROR"}">${c.success ? esc(c.resulting_status) : esc(c.error_code || "ERROR")}</span></td><td>${esc(c.summary)}${c.error_message ? `<div class="error-inline">${esc(c.error_message)}</div>` : ""}</td></tr>`
          )
          .join("")
      : `<tr><td colspan="4" class="empty-state">No checks recorded yet.</td></tr>`;

    const notifRows = data.notification_history.length
      ? data.notification_history
          .map(
            (n) => `<tr><td>${esc(fmtTime(n.sent_at))}</td><td>${esc(n.channel.toUpperCase())}</td><td>${esc(n.availability_type)} ${n.verified_seats?.length ? `(${esc(n.verified_seats.join(", "))})` : ""}</td><td><span class="badge badge-${esc(n.status)}">${esc(n.status)}</span></td></tr>`
          )
          .join("")
      : `<tr><td colspan="4" class="empty-state">No alerts sent for this watch yet.</td></tr>`;

    document.getElementById("detail-body").innerHTML = `
      <div class="detail-section">
        <div class="detail-meta-grid">
          <div class="meta-box"><div class="label">Seat Filter</div><div class="val">${esc(formatSeatFilter(w))}</div></div>
          <div class="meta-box"><div class="label">Interval</div><div class="val">${w.interval_seconds}s</div></div>
          <div class="meta-box"><div class="label">Matched Seats</div><div class="val">${w.matched_seats?.length ? esc(w.matched_seats.join(", ")) : "None"}</div></div>
          <div class="meta-box"><div class="label">Action URL</div><div class="val"><a style="color:#7dd3fc;" href="${esc(w.action_url)}" target="_blank" rel="noopener">Open in BookMyShow &rarr;</a></div></div>
        </div>
      </div>
      ${simControls}
      <div class="detail-section">
        <h4>Availability History</h4>
        <div class="table-wrap"><table><thead><tr><th>Time (IST)</th><th>Event</th><th>Transition</th><th>Details</th></tr></thead><tbody>${availRows}</tbody></table></div>
      </div>
      <div class="detail-section">
        <h4>Notification History</h4>
        <div class="table-wrap"><table><thead><tr><th>Time (IST)</th><th>Channel</th><th>Alert</th><th>Status</th></tr></thead><tbody>${notifRows}</tbody></table></div>
      </div>
      <div class="detail-section">
        <h4>Check &amp; Error History</h4>
        <div class="table-wrap"><table><thead><tr><th>Time (IST)</th><th>Method</th><th>Result</th><th>Summary / Error</th></tr></thead><tbody>${checkRows}</tbody></table></div>
      </div>`;

    openModal("detail-modal");
  } catch (err) {
    toast(err.message, "err");
  }
}

async function handleTableAction(e) {
  const btn = e.target.closest("[data-act]");
  if (!btn) return;
  const id = Number(btn.dataset.id);
  const act = btn.dataset.act;

  if (act === "details") return openWatchDetails(id);
  if (act === "edit") return openEditWatch(id);

  try {
    if (act === "check") {
      btn.disabled = true;
      toast("Running check...", "info");
      const res = await api(`/api/watches/${id}/check`, { method: "POST" });
      toast(res.ok ? `Check complete: ${res.status}` : `Check failed: ${res.error_code || res.error_message || res.reason}`, res.ok ? "ok" : "err");
      await loadOverviewAndWatches();
    } else if (act === "pause") {
      await api(`/api/watches/${id}/pause`, { method: "POST" });
      toast("Watch paused.", "ok");
      await loadOverviewAndWatches();
    } else if (act === "resume") {
      await api(`/api/watches/${id}/resume`, { method: "POST" });
      toast("Watch resumed.", "ok");
      await loadOverviewAndWatches();
    } else if (act === "delete") {
      if (!confirm(`Delete watch #${id} and its history?`)) return;
      await api(`/api/watches/${id}`, { method: "DELETE" });
      toast("Watch deleted.", "ok");
      await loadOverviewAndWatches();
    }
  } catch (err) {
    toast(err.message, "err");
  } finally {
    btn.disabled = false;
  }
}

async function triggerTestChannel(channel) {
  try {
    const endpoint = channel === "ntfy" ? "/api/settings/test-ntfy" : "/api/settings/test-email";
    const res = await api(endpoint, { method: "POST" });
    if (res.ok) {
      toast(`Test ${channel} notification sent!`, "ok");
    } else {
      toast(`Test ${channel} ${res.result.status}: ${res.result.error_detail || "check settings"}`, "err");
    }
    if (state.activeTab === "notifications") loadNotifications();
  } catch (err) {
    toast(err.message, "err");
  }
}

/* --- City-Wide Theatre Discovery --- */
async function loadDiscoveryTab() {
  document.getElementById("disc-sim-btn").classList.toggle("hidden", !state.simulatorEnabled);
  try {
    if (!state.cities.length) {
      state.cities = await api("/api/discovery/cities");
    }
    renderCitySelect(document.getElementById("disc-city-search").value);
    await Promise.all([
      loadCityTheatres(state.selectedCitySlug),
      loadCampaigns(),
    ]);
  } catch (err) {
    toast(err.message, "err");
  }
}

function renderCitySelect(query = "") {
  const q = (query || "").trim().toLowerCase();
  const filtered = q
    ? state.cities.filter(
        (c) =>
          c.name.toLowerCase().includes(q) ||
          c.state.toLowerCase().includes(q) ||
          c.code.toLowerCase().includes(q) ||
          c.slug.toLowerCase().includes(q)
      )
    : state.cities;
  const sel = document.getElementById("disc-city-select");
  document.getElementById("disc-city-count").textContent = `${filtered.length} cities`;
  sel.innerHTML = filtered
    .map(
      (c) =>
        `<option value="${esc(c.slug)}" ${c.slug === state.selectedCitySlug ? "selected" : ""}>${esc(c.name)} (${esc(c.state)})</option>`
    )
    .join("");
  if (filtered.length && !filtered.some((c) => c.slug === state.selectedCitySlug)) {
    state.selectedCitySlug = filtered[0].slug;
    sel.value = state.selectedCitySlug;
  }
}

async function loadCityTheatres(citySlug) {
  if (!citySlug) return;
  const q = document.getElementById("disc-theatre-filter").value.trim();
  const url = `/api/discovery/theatres?city_slug=${encodeURIComponent(citySlug)}${q ? `&q=${encodeURIComponent(q)}` : ""}`;
  state.discoveredTheatres = await api(url);
  // Drop stale selections no longer present in this city
  const validIds = new Set(state.discoveredTheatres.map((t) => t.id));
  if (!q) {
    for (const id of Array.from(state.selectedTheatreIds)) {
      if (!validIds.has(id)) state.selectedTheatreIds.delete(id);
    }
  }
  renderTheatreList();
}

function renderTheatreList() {
  const box = document.getElementById("disc-theatre-list");
  const list = state.discoveredTheatres;
  const supportedCount = list.filter((t) => t.is_supported).length;
  document.getElementById("disc-theatre-count").textContent = `(${list.length} total, ${supportedCount} supported)`;
  document.getElementById("disc-selected-summary").textContent = `${state.selectedTheatreIds.size} theatre(s) selected`;

  if (!list.length) {
    box.innerHTML = `<div class="empty-state">No theatres saved for this city yet. Click <strong>Discover Theatres</strong> or add a real BookMyShow cinema URL above.</div>`;
    return;
  }

  box.innerHTML = list
    .map((t) => {
      const checked = state.selectedTheatreIds.has(t.id) ? "checked" : "";
      const disabled = t.is_supported ? "" : "disabled";
      const badge = t.is_supported
        ? `<span class="badge badge-AVAILABLE">SUPPORTED</span>`
        : `<span class="badge badge-ERROR">UNSUPPORTED</span>`;
      const sim = t.is_simulated ? `<span class="badge badge-SIM">SIMULATED</span>` : "";
      return `
        <label class="theatre-row ${t.is_supported ? "" : "unsupported"}">
          <input type="checkbox" data-tid="${t.id}" ${checked} ${disabled} />
          <div class="theatre-meta">
            <div class="theatre-title">${esc(t.theatre_name)} ${badge}${sim}</div>
            <div class="theatre-sub">
              ${esc(t.location || "Location not exposed")}
              ${t.venue_code ? ` · Code: ${esc(t.venue_code)}` : ""}
              ${t.support_note ? `<div class="error-inline">${esc(t.support_note)}</div>` : ""}
            </div>
          </div>
        </label>`;
    })
    .join("");
}

function showDiscoveryBanner(msg, kind = "ok") {
  const b = document.getElementById("disc-banner");
  b.className = `alert-banner alert-${kind}`;
  b.textContent = msg;
  b.classList.remove("hidden");
}

async function triggerTheatreDiscovery(simulate = false) {
  const citySlug = document.getElementById("disc-city-select").value || state.selectedCitySlug;
  const btn = document.getElementById(simulate ? "disc-sim-btn" : "disc-fetch-btn");
  btn.disabled = true;
  showDiscoveryBanner(simulate ? "Loading test theatre fixture..." : "Fetching theatres from BookMyShow...", "warn");
  try {
    const res = await api("/api/discovery/theatres/discover", {
      method: "POST",
      body: JSON.stringify({ city_slug: citySlug, simulate, simulate_include_extra: false }),
    });
    state.discoveredTheatres = res.theatres || [];
    renderTheatreList();
    if (res.ok) {
      const prefix = res.is_simulated ? "[SIMULATED] " : "";
      const newW = (res.new_watch_ids || []).length;
      showDiscoveryBanner(
        `${prefix}Found ${res.total_found} theatre(s) in ${res.city.name} (${res.added} new, ${res.updated} updated)${newW ? ` · Auto-added ${newW} to active campaigns` : ""}.`,
        "ok"
      );
      await loadCampaigns();
    } else {
      showDiscoveryBanner(`[${res.error_code}] ${res.error_message}`, "error");
    }
  } catch (err) {
    showDiscoveryBanner(err.message, "error");
  } finally {
    btn.disabled = false;
  }
}

async function loadCampaigns() {
  const camps = await api("/api/discovery/campaigns");
  state.campaigns = camps;
  document.getElementById("campaigns-count").textContent = `${camps.length} campaign(s)`;
  const box = document.getElementById("campaigns-list");
  if (!camps.length) {
    box.innerHTML = `<div class="empty-state">No city-wide campaigns yet. Select theatres and click <strong>Start City-Wide Monitoring</strong>.</div>`;
    return;
  }
  box.innerHTML = camps
    .map((c) => {
      const simBadge = c.is_simulated ? `<span class="badge badge-SIM">SIMULATED</span>` : "";
      const watchRows = (c.watches || [])
        .map(
          (w) => `
          <tr>
            <td><strong>${esc(w.theatre_name)}</strong>${w.venue_code ? `<div class="hint-text">${esc(w.venue_code)}</div>` : ""}</td>
            <td>${statusBadge(w.status, w.is_simulated)}${w.last_error ? `<div class="error-inline">[${esc(w.last_error_code)}] ${esc(w.last_error)}</div>` : ""}</td>
            <td>${w.matched_seats?.length ? w.matched_seats.map((s) => `<span class="seat-pill">${esc(s)}</span>`).join("") : esc(w.showtime || "All shows")}</td>
            <td>${esc(fmtTime(w.last_successful_check))}</td>
            <td>
              <div class="btn-group">
                <button class="btn btn-secondary btn-sm" data-act="details" data-id="${w.id}">Details</button>
                <button class="btn btn-secondary btn-sm" data-act="check" data-id="${w.id}">Check</button>
              </div>
            </td>
          </tr>`
        )
        .join("");

      const toggleBtn = c.is_paused
        ? `<button class="btn btn-secondary btn-sm" data-camp="resume" data-cid="${c.id}">Resume</button>`
        : `<button class="btn btn-secondary btn-sm" data-camp="pause" data-cid="${c.id}">Pause</button>`;

      return `
        <div class="campaign-card">
          <div class="campaign-head">
            <div>
              <div class="campaign-title">${esc(c.movie_name)} — ${esc(c.city_name)} ${simBadge}</div>
              <div class="campaign-stats">
                <span>${c.theatre_count} theatre(s)</span> ·
                <span style="color:#86efac;">${c.available_count} available</span> ·
                <span style="color:#fcd34d;">${c.sold_out_count} sold out</span> ·
                <span style="color:#fca5a5;">${c.error_count} errors</span> ·
                <span>${c.notifications_sent} alerts sent</span>
                ${c.show_date ? ` · Date: ${esc(c.show_date)}` : ""}
                ${c.preferred_row ? ` · Row ${esc(c.preferred_row)}` : ""}
              </div>
              ${c.last_discovery_error ? `<div class="error-inline" style="margin-top:4px;">Discovery: ${esc(c.last_discovery_error)}</div>` : ""}
            </div>
            <div class="btn-group">
              <button class="btn btn-secondary btn-sm" data-camp="discover-new" data-cid="${c.id}">Discover New</button>
              <button class="btn btn-secondary btn-sm" data-camp="check-all" data-cid="${c.id}">Check All</button>
              ${toggleBtn}
              <button class="btn btn-danger btn-sm" data-camp="delete" data-cid="${c.id}">Delete</button>
            </div>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Theatre</th><th>Status</th><th>Availability / Filter</th><th>Last OK Check</th><th>Actions</th></tr></thead>
              <tbody>${watchRows}</tbody>
            </table>
          </div>
        </div>`;
    })
    .join("");
}

function bindEvents() {
  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("login-error");
    errEl.classList.add("hidden");
    try {
      await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          username: document.getElementById("login-username").value.trim(),
          password: document.getElementById("login-password").value,
        }),
      });
      showApp();
      await loadOverviewAndWatches();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  document.getElementById("logout-btn").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" });
    showLogin();
  });

  document.querySelectorAll(".nav-item").forEach((b) =>
    b.addEventListener("click", () => switchTab(b.dataset.tab))
  );
  document.querySelectorAll("[data-goto]").forEach((b) =>
    b.addEventListener("click", () => switchTab(b.dataset.goto))
  );
  document.querySelectorAll("[data-close]").forEach((el) =>
    el.addEventListener("click", () => closeModal(el.dataset.close))
  );

  document.getElementById("refresh-btn").addEventListener("click", () => switchTab(state.activeTab));
  document.getElementById("new-watch-btn").addEventListener("click", () => {
    resetWatchForm();
    openModal("watch-modal");
  });

  document.getElementById("inspect-url-btn").addEventListener("click", async () => {
    const url = document.getElementById("w-primary-url").value.trim();
    const fb = document.getElementById("inspect-feedback");
    if (!url) return;
    fb.textContent = "Inspecting URL...";
    try {
      const res = await api("/api/watches/inspect-url", {
        method: "POST",
        body: JSON.stringify({ url }),
      });
      const p = res.parsed;
      if (p.movie_name && !document.getElementById("w-movie").value) document.getElementById("w-movie").value = p.movie_name;
      if (p.theatre_name && !document.getElementById("w-theatre").value) document.getElementById("w-theatre").value = p.theatre_name;
      if (p.show_date && !document.getElementById("w-date").value) document.getElementById("w-date").value = p.show_date;
      if (p.city && !document.getElementById("w-city").value) document.getElementById("w-city").value = p.city;
      fb.textContent = `Detected ${p.url_type.replace("_", " ")} URL${p.event_code ? ` · ${p.event_code}` : ""}${p.venue_code ? ` · Venue ${p.venue_code}` : ""}${p.session_id ? ` · Session ${p.session_id}` : ""}`;
    } catch (err) {
      fb.textContent = `Invalid URL: ${err.message}`;
    }
  });

  document.getElementById("watch-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("watch-form-error");
    errEl.classList.add("hidden");
    const id = document.getElementById("w-id").value;
    const rangeStart = document.getElementById("w-range-start").value;
    const rangeEnd = document.getElementById("w-range-end").value;

    const payload = {
      primary_url: document.getElementById("w-primary-url").value.trim(),
      movie_url: document.getElementById("w-movie-url").value.trim(),
      theatre_url: document.getElementById("w-theatre-url").value.trim(),
      showtime_url: document.getElementById("w-showtime-url").value.trim(),
      seat_layout_url: document.getElementById("w-seat-url").value.trim(),
      movie_name: document.getElementById("w-movie").value.trim(),
      theatre_name: document.getElementById("w-theatre").value.trim(),
      screen_number: document.getElementById("w-screen").value.trim(),
      city: document.getElementById("w-city").value.trim(),
      show_date: document.getElementById("w-date").value,
      showtime: document.getElementById("w-showtime").value.trim(),
      preferred_row: document.getElementById("w-row").value.trim(),
      seat_range_start: rangeStart ? Number(rangeStart) : null,
      seat_range_end: rangeEnd ? Number(rangeEnd) : null,
      min_consecutive_seats: Number(document.getElementById("w-min-consec").value || 1),
      interval_seconds: Number(document.getElementById("w-interval").value || 120),
    };

    try {
      if (id) {
        await api(`/api/watches/${id}`, { method: "PUT", body: JSON.stringify(payload) });
        toast("Watch updated.", "ok");
      } else {
        await api("/api/watches", { method: "POST", body: JSON.stringify(payload) });
        toast("Watch created & scheduled.", "ok");
      }
      closeModal("watch-modal");
      await loadOverviewAndWatches();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });

  document.getElementById("watchlist-table").addEventListener("click", handleTableAction);
  document.getElementById("overview-watches").addEventListener("click", handleTableAction);

  document.getElementById("detail-body").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-sim]");
    if (!btn) return;
    const id = Number(btn.dataset.id);
    const scenario = btn.dataset.sim;
    const w = state.watches.find((x) => x.id === id);
    const row = ((w && w.preferred_row) || "K").split(",")[0].trim().toUpperCase() || "K";
    const body = { scenario };
    if (scenario === "available_seats") body.available_seats = [`${row}17`, `${row}18`];
    try {
      const res = await api(`/api/watches/${id}/simulate`, { method: "POST", body: JSON.stringify(body) });
      toast(`[SIMULATED] ${scenario} -> ${res.status}`, res.ok ? "ok" : "err");
      await loadOverviewAndWatches();
      await openWatchDetails(id);
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("settings-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      default_interval_seconds: Number(document.getElementById("set-interval").value || 120),
      timezone: document.getElementById("set-timezone").value.trim() || "Asia/Kolkata",
      fetch_mode: document.getElementById("set-fetch-mode").value,
      ntfy_enabled: document.getElementById("set-ntfy-enabled").checked,
      ntfy_server_url: document.getElementById("set-ntfy-server").value.trim(),
      ntfy_topic: document.getElementById("set-ntfy-topic").value.trim(),
      ntfy_priority: Number(document.getElementById("set-ntfy-priority").value || 5),
      ntfy_token: document.getElementById("set-ntfy-token").value,
      email_enabled: document.getElementById("set-email-enabled").checked,
      smtp_host: document.getElementById("set-smtp-host").value.trim(),
      smtp_port: Number(document.getElementById("set-smtp-port").value || 587),
      smtp_username: document.getElementById("set-smtp-user").value.trim(),
      smtp_password: document.getElementById("set-smtp-pass").value,
      smtp_from_email: document.getElementById("set-smtp-from").value.trim(),
      email_to: document.getElementById("set-email-to").value.trim(),
      smtp_use_tls: document.getElementById("set-smtp-tls").checked,
      smtp_use_ssl: document.getElementById("set-smtp-ssl").checked,
    };
    try {
      await api("/api/settings", { method: "PUT", body: JSON.stringify(payload) });
      toast("Settings saved to persistent database.", "ok");
      await loadSettings();
    } catch (err) {
      toast(err.message, "err");
    }
  });

  document.getElementById("test-ntfy-btn").addEventListener("click", () => triggerTestChannel("ntfy"));
  document.getElementById("test-email-btn").addEventListener("click", () => triggerTestChannel("email"));
  document.getElementById("quick-test-ntfy").addEventListener("click", () => triggerTestChannel("ntfy"));
  document.getElementById("quick-test-email").addEventListener("click", () => triggerTestChannel("email"));
  document.getElementById("refresh-logs-btn").addEventListener("click", loadLogs);
  document.getElementById("log-level-filter").addEventListener("change", loadLogs);

  // City Discovery listeners
  document.getElementById("disc-city-search").addEventListener("input", (e) => {
    renderCitySelect(e.target.value);
    loadCityTheatres(state.selectedCitySlug);
  });
  document.getElementById("disc-city-select").addEventListener("change", async (e) => {
    state.selectedCitySlug = e.target.value;
    state.selectedTheatreIds.clear();
    document.getElementById("disc-banner").classList.add("hidden");
    await loadCityTheatres(state.selectedCitySlug);
  });
  document.getElementById("disc-fetch-btn").addEventListener("click", () => triggerTheatreDiscovery(false));
  document.getElementById("disc-sim-btn").addEventListener("click", () => triggerTheatreDiscovery(true));
  document.getElementById("disc-theatre-filter").addEventListener("input", () => {
    loadCityTheatres(state.selectedCitySlug);
  });
  document.getElementById("disc-theatre-list").addEventListener("change", (e) => {
    const cb = e.target.closest("input[data-tid]");
    if (!cb) return;
    const tid = Number(cb.dataset.tid);
    if (cb.checked) state.selectedTheatreIds.add(tid);
    else state.selectedTheatreIds.delete(tid);
    document.getElementById("disc-selected-summary").textContent = `${state.selectedTheatreIds.size} theatre(s) selected`;
  });
  document.getElementById("disc-select-all").addEventListener("click", () => {
    for (const t of state.discoveredTheatres) {
      if (t.is_supported) state.selectedTheatreIds.add(t.id);
    }
    renderTheatreList();
  });
  document.getElementById("disc-deselect-all").addEventListener("click", () => {
    state.selectedTheatreIds.clear();
    renderTheatreList();
  });
  document.getElementById("manual-theatre-add-btn").addEventListener("click", async () => {
    const url = document.getElementById("manual-theatre-url").value.trim();
    if (!url) return toast("Enter a valid BookMyShow theatre URL.", "err");
    try {
      await api("/api/discovery/theatres/manual", {
        method: "POST",
        body: JSON.stringify({
          city_slug: state.selectedCitySlug,
          cinema_url: url,
          theatre_name: document.getElementById("manual-theatre-name").value.trim(),
          location: document.getElementById("manual-theatre-loc").value.trim(),
        }),
      });
      document.getElementById("manual-theatre-url").value = "";
      document.getElementById("manual-theatre-name").value = "";
      document.getElementById("manual-theatre-loc").value = "";
      toast("Theatre saved to city directory.", "ok");
      await loadCityTheatres(state.selectedCitySlug);
    } catch (err) {
      toast(err.message, "err");
    }
  });
  document.getElementById("camp-movie-url").addEventListener("blur", async (e) => {
    const url = e.target.value.trim();
    if (!url || document.getElementById("camp-movie-name").value.trim()) return;
    try {
      const res = await api("/api/watches/inspect-url", { method: "POST", body: JSON.stringify({ url }) });
      if (res.parsed?.movie_name) document.getElementById("camp-movie-name").value = res.parsed.movie_name;
    } catch { /* ignore invalid blur */ }
  });
  document.getElementById("campaign-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const errEl = document.getElementById("campaign-form-error");
    errEl.classList.add("hidden");
    const ids = Array.from(state.selectedTheatreIds);
    if (!ids.length) {
      errEl.textContent = "Select at least one supported theatre first.";
      errEl.classList.remove("hidden");
      return;
    }
    const rs = document.getElementById("camp-range-start").value;
    const re = document.getElementById("camp-range-end").value;
    try {
      const res = await api("/api/discovery/campaigns", {
        method: "POST",
        body: JSON.stringify({
          city_slug: state.selectedCitySlug,
          theatre_ids: ids,
          movie_name: document.getElementById("camp-movie-name").value.trim(),
          movie_url: document.getElementById("camp-movie-url").value.trim(),
          show_date: document.getElementById("camp-date").value,
          preferred_screen: document.getElementById("camp-screen").value.trim(),
          preferred_showtime: document.getElementById("camp-showtime").value.trim(),
          preferred_row: document.getElementById("camp-row").value.trim(),
          seat_range_start: rs ? Number(rs) : null,
          seat_range_end: re ? Number(re) : null,
          min_consecutive_seats: Number(document.getElementById("camp-min-consec").value || 1),
          interval_seconds: Number(document.getElementById("camp-interval").value || 120),
          auto_add_new_theatres: document.getElementById("camp-auto-add").checked,
        }),
      });
      toast(`Campaign started for ${res.theatre_count} theatre(s)!`, "ok");
      state.selectedTheatreIds.clear();
      renderTheatreList();
      await loadCampaigns();
      await loadOverviewAndWatches();
    } catch (err) {
      errEl.textContent = err.message;
      errEl.classList.remove("hidden");
    }
  });
  document.getElementById("campaigns-list").addEventListener("click", async (e) => {
    const watchBtn = e.target.closest("[data-act]");
    if (watchBtn) return handleTableAction(e);
    const btn = e.target.closest("[data-camp]");
    if (!btn) return;
    const cid = Number(btn.dataset.cid);
    const act = btn.dataset.camp;
    try {
      if (act === "discover-new") {
        const res = await api(`/api/discovery/campaigns/${cid}/discover-new`, {
          method: "POST",
          body: JSON.stringify({ simulate: false }),
        });
        toast(res.ok ? `Discovered ${res.added} new theatre(s), enrolled ${(res.new_watch_ids || []).length}.` : `[${res.error_code}] ${res.error_message}`, res.ok ? "ok" : "err");
      } else if (act === "check-all") {
        toast("Checking all theatres in campaign...", "info");
        await api(`/api/discovery/campaigns/${cid}/check-all`, { method: "POST" });
        toast("Campaign check completed.", "ok");
      } else if (act === "pause") {
        await api(`/api/discovery/campaigns/${cid}/pause`, { method: "POST" });
        toast("Campaign paused.", "ok");
      } else if (act === "resume") {
        await api(`/api/discovery/campaigns/${cid}/resume`, { method: "POST" });
        toast("Campaign resumed.", "ok");
      } else if (act === "delete") {
        if (!confirm(`Delete campaign #${cid} and all its theatre watches?`)) return;
        await api(`/api/discovery/campaigns/${cid}`, { method: "DELETE" });
        toast("Campaign deleted.", "ok");
      }
      await loadCampaigns();
      await loadOverviewAndWatches();
    } catch (err) {
      toast(err.message, "err");
    }
  });
}

async function bootstrap() {
  bindEvents();
  try {
    const me = await api("/api/auth/me");
    if (me.authenticated) {
      showApp();
      await loadOverviewAndWatches();
    } else {
      showLogin();
    }
  } catch {
    showLogin();
  }
}

bootstrap();
