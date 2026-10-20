/* =========================================================================
   Логика веб-панели преподавателя:
   загрузка списка компьютеров и логов с поиском и лимитами, экспорт в Excel.
   ========================================================================= */

const dateInput = document.getElementById("filter-date");
const hostSelect = document.getElementById("filter-hostname");
const searchInput = document.getElementById("filter-search");
const limitSelect = document.getElementById("filter-limit");
const statsEl = document.getElementById("stats");
const tbody = document.getElementById("logs-body");

function todayStr() {
  const d = new Date();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

function esc(value) {
  const amp = String.fromCharCode(38);
  return String(value ?? "")
    .replaceAll("&", amp + "amp;")
    .replaceAll("<", amp + "lt;")
    .replaceAll(">", amp + "gt;")
    .replaceAll('"', amp + "quot;");
}

function urlCell(text) {
  const safe = esc(text);
  if (/^https?:\/\//i.test(text)) {
    return `<a href="${safe}" target="_blank" rel="noopener">${safe}</a>`;
  }
  return safe;
}

async function fetchJSON(url) {
  const resp = await fetch(url);
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try {
      const errJson = await resp.json();
      if (errJson.detail) detail = errJson.detail;
    } catch {}
    throw new Error(detail);
  }
  return resp.json();
}

async function loadComputers() {
  try {
    const computers = await fetchJSON("/api/v1/computers");
    const current = hostSelect.value;
    const options =
      `<option value="">Все компьютеры</option>` +
      computers
        .map(
          (c) =>
            `<option value="${esc(c.hostname)}">${esc(c.hostname)} (${esc(c.ip_address || "—")})</option>`
        )
        .join("");
    hostSelect.innerHTML = options;
    hostSelect.value = current;
  } catch (err) {
    console.error("Не удалось загрузить список компьютеров:", err);
  }
}

async function loadLogs() {
  const params = new URLSearchParams({
    date: dateInput.value,
    limit: limitSelect ? limitSelect.value : "500",
  });
  if (hostSelect.value) params.set("hostname", hostSelect.value);
  if (searchInput && searchInput.value.trim()) {
    params.set("search", searchInput.value.trim());
  }

  try {
    const logs = await fetchJSON(`/api/v1/logs?${params}`);
    renderStats(logs);
    renderTable(logs);
  } catch (err) {
    tbody.innerHTML =
      `<tr><td colspan="7" class="placeholder">Ошибка загрузки данных: ${esc(err.message)}</td></tr>`;
  }
}

function renderStats(logs) {
  const hosts = new Set(logs.map((l) => l.hostname));
  const domains = new Set(
    logs.map((l) => {
      try {
        return new URL(l.url).hostname;
      } catch {
        return l.hostname;
      }
    })
  );
  statsEl.innerHTML = `
    <div class="stat card">
      <div class="stat-value">${logs.length}</div>
      <div class="stat-label">Показано записей</div>
    </div>
    <div class="stat card">
      <div class="stat-value">${hosts.size}</div>
      <div class="stat-label">Активных ПК</div>
    </div>
    <div class="stat card">
      <div class="stat-value">${domains.size}</div>
      <div class="stat-label">Уникальных доменов</div>
    </div>`;
}

function renderTable(logs) {
  if (!logs.length) {
    tbody.innerHTML =
      '<tr><td colspan="7" class="placeholder">За выбранный период записей нет.</td></tr>';
    return;
  }
  const rows = logs
    .map(
      (log, idx) => `
    <tr>
      <td>${idx + 1}</td>
      <td class="nowrap">${esc(formatTime(log.visited_at))}</td>
      <td>${esc(log.hostname)}</td>
      <td>${esc(log.ip_address || "—")}</td>
      <td>${esc(log.browser_name)}</td>
      <td>${esc(log.title || "—")}</td>
      <td>${urlCell(log.display_url)}</td>
    </tr>`
    )
    .join("");
  tbody.innerHTML = rows;
}

function formatTime(value) {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function exportExcel() {
  const params = new URLSearchParams({ date: dateInput.value });
  window.location.href = `/api/v1/export/excel?${params}`;
}

document.getElementById("btn-refresh").addEventListener("click", () => {
  loadComputers();
  loadLogs();
});
document.getElementById("btn-export").addEventListener("click", exportExcel);
hostSelect.addEventListener("change", loadLogs);
dateInput.addEventListener("change", loadLogs);
if (limitSelect) limitSelect.addEventListener("change", loadLogs);
if (searchInput) {
  searchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") loadLogs();
  });
}

dateInput.value = todayStr();
loadComputers();
loadLogs();

setInterval(() => {
  loadComputers();
  loadLogs();
}, 30000);