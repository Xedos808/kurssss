/* =========================================================================
   Логика веб-панели преподавателя:
   загрузка списка компьютеров и логов, фильтрация, экспорт в Excel.
   ========================================================================= */

const dateInput = document.getElementById("filter-date");
const hostSelect = document.getElementById("filter-hostname");
const statsEl = document.getElementById("stats");
const tbody = document.getElementById("logs-body");

// Текущая дата в локальном формате YYYY-MM-DD (не UTC, чтобы не было сдвига дня).
function todayStr() {
  const d = new Date();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

// Экранирование HTML: данные из браузеров не должны «ломать» страницу.
function esc(value) {
  // Символ '&' собираем через fromCharCode, чтобы в исходном коде
  // не было последовательностей вида & (они должны появиться
  // только в итоговой HTML-строке).
  const amp = String.fromCharCode(38);
  return String(value ?? "")
    .replaceAll("&", amp + "amp;")
    .replaceAll("<", amp + "lt;")
    .replaceAll(">", amp + "gt;")
    .replaceAll('"', amp + "quot;");
}

// URL превращаем в ссылку, поисковый запрос оставляем текстом.
function urlCell(text) {
  const safe = esc(text);
  if (/^https?:\/\//i.test(text)) {
    return `<a href="${safe}" target="_blank" rel="noopener">${safe}</a>`;
  }
  return safe;
}

async function fetchJSON(url) {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.json();
}

// Заполняем выпадающий список компьютеров.
async function loadComputers() {
  try {
    const computers = await fetchJSON("/api/v1/computers");
    const options = computers
      .map(
        (c) =>
          `<option value="${esc(c.hostname)}">${esc(c.hostname)} (${esc(c.ip_address || "—")})</option>`
      )
      .join("");
    hostSelect.insertAdjacentHTML("beforeend", options);
  } catch (err) {
    console.error("Не удалось загрузить список компьютеров:", err);
  }
}

// Загружаем и отображаем логи за выбранную дату / ПК.
async function loadLogs() {
  const params = new URLSearchParams({ date: dateInput.value });
  if (hostSelect.value) params.set("hostname", hostSelect.value);

  try {
    const logs = await fetchJSON(`/api/v1/logs?${params}`);
    renderStats(logs);
    renderTable(logs);
  } catch (err) {
    tbody.innerHTML =
      `<tr><td colspan="7" class="placeholder">Ошибка загрузки данных: ${esc(err.message)}</td></tr>`;
  }
}

// Сводные карточки статистики.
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
      <div class="stat-label">Посещений за день</div>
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

// Таблица посещений.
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

// '2026-10-03T18:02:02' -> '03.10.2026 18:02'
function formatTime(value) {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getDate())}.${pad(d.getMonth() + 1)}.${d.getFullYear()} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

// Переход по ссылке на эндпоинт экспорта — браузер сам скачает файл.
function exportExcel() {
  const params = new URLSearchParams({ date: dateInput.value });
  window.location.href = `/api/v1/export/excel?${params}`;
}

// ---------- Подписка на события ----------

document.getElementById("btn-refresh").addEventListener("click", loadLogs);
document.getElementById("btn-export").addEventListener("click", exportExcel);
hostSelect.addEventListener("change", loadLogs);
dateInput.addEventListener("change", loadLogs);

// ---------- Инициализация ----------

dateInput.value = todayStr();
loadComputers();
loadLogs();

// Автообновление панели каждые 30 секунд.
setInterval(loadLogs, 30000);