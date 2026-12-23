"""Веб-интерфейс админ-панели: /admin-panel.

Ключ вводится на странице и хранится в localStorage; каждый запрос несёт
X-Admin-Key — сервер проверяет роль и либо применяет изменение, либо отклоняет.
UI подсвечивает разделы, недоступные роли ключа, но сервер — окончательный судья.
"""
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["admin-frontend"])

PAGE = r"""<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Админ-панель · Battle for the Galaxy</title>
<style>
:root { color-scheme: dark; }
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; background: #0b1020; color: #e7ecf5; min-height: 100vh; }
header { padding: 16px 20px; background: #101736; border-bottom: 1px solid #232c4d; display: flex; gap: 12px; align-items: center; flex-wrap: wrap; }
header h1 { font-size: 18px; margin-right: auto; }
.keybox { display: flex; gap: 8px; align-items: center; }
input, select, textarea { background: #141b31; border: 1px solid #2a3560; color: #e7ecf5; border-radius: 8px; padding: 9px 12px; font-size: 14px; }
input:focus, select:focus { outline: none; border-color: #4d7cff; }
button { background: linear-gradient(90deg,#4d7cff,#9b5bff); color: #fff; border: none; border-radius: 8px; padding: 9px 16px; font-size: 14px; font-weight: 600; cursor: pointer; }
button.ghost { background: #1b2444; border: 1px solid #2a3560; }
button:disabled { opacity: .35; cursor: not-allowed; }
.rolebadge { font-size: 12px; padding: 4px 10px; border-radius: 20px; background: #223; border: 1px solid #35406e; }
.role-admin { color: #ffd479; } .role-moderator { color: #7ad0ff; } .role-content_manager { color: #9dff9d; }
nav { display: flex; gap: 6px; padding: 12px 20px 0; flex-wrap: wrap; }
nav button { border-radius: 10px 10px 0 0; background: #131a33; border: 1px solid #232c4d; border-bottom: none; }
nav button.active { background: #182142; color: #9fb4ff; }
main { padding: 20px; max-width: 860px; }
section { display: none; }
section.active { display: block; }
.card { background: #141b31; border: 1px solid #232c4d; border-radius: 12px; padding: 16px; margin-bottom: 14px; }
.card h2 { font-size: 13px; color: #9fb4ff; text-transform: uppercase; letter-spacing: .6px; margin-bottom: 12px; }
.formrow { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.formrow > * { flex: 1 1 140px; }
.result { background: #0d1330; border: 1px solid #232c4d; border-radius: 8px; padding: 12px; font-size: 13px; white-space: pre-wrap; word-break: break-all; margin-top: 10px; max-height: 320px; overflow: auto; }
.result.ok { border-color: #2f6f4f; } .result.err { border-color: #7a3030; color: #ff9d9d; }
.hit { display: flex; gap: 10px; align-items: center; padding: 8px 0; border-bottom: 1px dashed #1d2745; font-size: 14px; flex-wrap: wrap; }
.hit:last-child { border-bottom: none; }
.hit .id { color: #8b96ad; font-size: 12px; }
.mono { font-family: ui-monospace, Consolas, monospace; }
.note { color: #8b96ad; font-size: 13px; margin-top: 6px; }
.lbl { flex: 1 1 240px; color: #9fb4ff; font-size: 13px; align-self: center; }
textarea { width: 100%; resize: vertical; }
textarea.mono, input.mono { font-family: ui-monospace, Consolas, monospace; font-size: 13px; }
.jsonbar { display: flex; gap: 8px; align-items: center; margin-top: 6px; flex-wrap: wrap; }
.jsonbar button { padding: 5px 10px; font-size: 12px; }
.jsonstate { font-size: 12px; color: #8b96ad; }
.jsonstate.ok { color: #7ad0a0; }
.jsonstate.err { color: #ff9d9d; }
.list { display: flex; flex-direction: column; gap: 6px; margin-top: 6px; }
.list-row { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; background: #101736; border: 1px solid #232c4d; border-radius: 8px; padding: 6px; }
.list-row > input, .list-row > select { flex: 1 1 110px; padding: 7px 9px; }
.list-row > .lbl { flex: 1 1 90px; font-size: 12px; }
.list-row > button { flex: 0 0 auto; padding: 6px 10px; }
.listempty { color: #8b96ad; font-size: 13px; }
.fieldhint { color: #7f8ba3; font-size: 12px; margin-top: 4px; }
.badge { display: inline-block; font-size: 11px; color: #9fb4ff; border: 1px solid #35406e; border-radius: 10px; padding: 1px 7px; margin-left: 4px; }
</style>
</head>
<body>
<header>
  <h1>⚙ Админ-панель</h1>
  <span id="role" class="rolebadge">нет ключа</span>
  <div class="keybox">
    <input id="key" type="password" placeholder="API-ключ (X-Admin-Key)" style="width:260px">
    <button onclick="saveKey()" class="ghost">Применить ключ</button>
  </div>
</header>
<nav id="tabs"></nav>
<main>
  <section data-tab="config"><div class="card"><h2>Конфигурация баланса (hot reload)</h2>
    <div class="formrow"><input id="cfg-key" placeholder="ключ, напр. expedition.return_delay_sec"><button class="ghost" onclick="cfgGet()">Прочитать</button></div>
    <div class="formrow"><textarea id="cfg-value" rows="2" placeholder='значение (JSON), напр. 45 или "text"'></textarea></div>
    <button onclick="cfgSet()">Сохранить</button>
    <div class="note">Примеры ключей: inventory.base_size, combat.retreat_chance_pct, market.reference_price_quant, auction.commission_pct, module.level_thresholds</div>
  </div>
  <div id="config-sections"></div></section>

  <section data-tab="moderation"><div class="card"><h2>Модерация игроков</h2>
    <div class="formrow"><input id="find-name" placeholder="имя персонажа"><button class="ghost" onclick="findChar()">Найти</button></div>
    <div id="hits"></div>
  </div>
  <div class="card" id="ban-card" style="display:none"><h2>Действия по выбранному игроку</h2>
    <div class="note" id="chosen"></div>
    <div class="formrow" style="margin-top:8px">
      <input id="ban-reason" placeholder="причина бана">
      <input id="ban-hours" type="number" placeholder="часы (пусто = навсегда)" min="1">
    </div>
    <div class="formrow">
      <button onclick="banChar()">Забанить</button>
      <button class="ghost" onclick="unbanChar()">Разбанить</button>
    </div>
  </div>
  <div class="card"><h2>Эффекты (белый список)</h2>
    <div class="formrow">
      <select id="effect-code"></select>
      <input id="effect-params" placeholder='параметры JSON, напр. {"power": 2}'>
    </div>
    <button onclick="applyEffect()">Наложить эффект</button>
    <div class="note">Сначала найдите игрока — эффект применится к выбранному.</div>
  </div></section>

  <section data-tab="content"><div class="card"><h2>Публикация контента (зона контент-менеджера)</h2>
    <div class="formrow">
      <select id="ct-table">
        <option value="event_templates">event_templates (события)</option>
        <option value="quest_templates">quest_templates (задания)</option>
        <option value="recipe_templates">recipe_templates (рецепты)</option>
      </select>
      <input id="ct-code" placeholder="код, напр. quiet_drift">
      <select id="ct-status">
        <option value="published">published</option>
        <option value="draft">draft</option>
        <option value="archived">archived</option>
      </select>
    </div>
    <button onclick="setContent()">Применить статус</button>
  </div>
  <div class="card"><h2>Изменить или удалить контент</h2>
    <div class="formrow">
      <select id="ce-type" onchange="contentEditSelect()" title="Тип контента">
        <option value="event">Событие</option>
        <option value="quest">Задание</option>
        <option value="recipe">Рецепт</option>
        <option value="module">Модуль</option>
        <option value="story">Сюжет</option>
        <option value="ship">Корабль</option>
        <option value="faction">Фракция</option>
        <option value="enemy">Враг</option>
      </select>
      <select id="ce-code" onchange="contentEditFill()" title="Контент"></select>
    </div>
    <div id="ce-form"></div>
    <div class="formrow" id="ce-buttons" style="display:none">
      <button class="ghost" onclick="contentCancel('edit')">Отменить изменения</button>
      <button class="ghost" onclick="contentDelete()">Удалить контент</button>
      <button onclick="contentSave('edit')">Сохранить изменения</button>
    </div>
  </div>
  <div class="card"><h2>Добавить контент</h2>
    <div class="formrow"><button class="ghost" onclick="contentAddStart()">Добавить</button></div>
    <div class="formrow" id="ca-kind-row" style="display:none">
      <select id="ca-type" onchange="contentAddForm()" title="Тип контента">
        <option value="event">Событие</option>
        <option value="quest">Задание</option>
        <option value="recipe">Рецепт</option>
        <option value="module">Модуль</option>
        <option value="story">Сюжет</option>
        <option value="ship">Корабль</option>
        <option value="faction">Фракция</option>
        <option value="enemy">Враг</option>
      </select>
    </div>
    <div id="ca-form"></div>
    <div class="formrow" id="ca-buttons" style="display:none">
      <button class="ghost" onclick="contentCancel('add')">Отменить изменения</button>
      <button onclick="contentSave('add')">Сохранить изменения</button>
    </div>
  </div></section>

  <section data-tab="items">
  <div class="card"><h2>Предметы</h2>
    <div class="formrow">
      <button class="ghost" onclick="itemsMode('edit')">Изменить параметры предмета</button>
      <button class="ghost" onclick="itemsMode('create')">Добавить новый предмет</button>
    </div>
    <div class="formrow" id="item-select-row" style="display:none">
      <select id="item-select" onchange="fillItemForm()"></select>
    </div>
  </div>
  <div class="card" id="item-form" style="display:none"><h2 id="item-form-title">Предмет</h2>
    <div class="formrow">
      <input id="it-code" placeholder="Код предмета (a-z, 0-9, _)">
      <input id="it-name" placeholder="Название предмета">
    </div>
    <div class="formrow"><textarea id="it-desc" rows="2" placeholder="Описание"></textarea></div>
    <div class="formrow">
      <select id="it-category" title="Тип предмета"></select>
      <select id="it-rarity" title="Редкость"></select>
      <input id="it-stack" type="number" min="1" placeholder="Лимит стека" title="Лимит стека">
    </div>
    <div class="formrow" style="align-items:center">
      <label><input type="checkbox" id="it-unique"> Уникальный</label>
      <label><input type="checkbox" id="it-sellable" checked> Продаваемый</label>
      <label><input type="checkbox" id="it-tradable" checked> Обмениваемый</label>
      <label><input type="checkbox" id="it-losable"> Теряется при поражении</label>
    </div>
    <div class="formrow">
      <input id="it-drop-weight" type="number" min="0" max="100" step="any" placeholder="Дроп в экспедиции, %" title="Вероятность выпадения после события экспедиции, % (можно дробную, напр. 0.001)">
      <input id="it-battle-drop" type="number" min="0" max="100" step="any" placeholder="Дроп в бою, %" title="Вероятность выпадения при победе в бою, % (можно дробную, напр. 0.001)">
      <input id="it-qty-min" type="number" min="1" placeholder="Количество: от" title="Количество выпадаемых предметов: от">
      <input id="it-qty-max" type="number" min="1" placeholder="Количество: до" title="Количество выпадаемых предметов: до">
    </div>
    <div class="note">Вероятности (0–100%): дроп после события экспедиции и дроп при победе в бою; 0% — не выпадает. Диапазон количества общий.</div>
    <div id="it-params-wrap"></div>
    <div class="formrow">
      <button class="ghost" onclick="cancelItem()">Отменить</button>
      <button onclick="saveItem()">Сохранить</button>
    </div>
  </div></section>

  <section data-tab="tools">
  <div class="card"><h2>Проверка работоспособности</h2>
    <div class="formrow">
      <button class="ghost" onclick="healthCheck('vk')">Проверить ВК</button>
      <button class="ghost" onclick="healthCheck('tg')">Проверить TG</button>
      <button class="ghost" onclick="healthCheck('server')">Проверить сервер</button>
      <button onclick="healthCheck('all')">Проверить всё</button>
    </div>
    <div id="health-status" class="result">Загрузка…</div>
  </div>
  <div class="card"><h2>Расписание проверок</h2>
    <div class="formrow">
      <input id="health-interval" type="number" min="0" placeholder="Интервал, секунд (0 — выкл)" title="Интервал автоматической проверки, секунд">
      <button onclick="healthSchedule()">Задать расписание</button>
      <button class="ghost" onclick="loadHealth()">Обновить статус</button>
    </div>
    <div class="note">Плановые проверки выполняет worker. Результат последней проверки (дата и время МСК + статусы) — в блоке выше.</div>
  </div>
  <div class="card"><h2>Рекламные сегменты (VK Реклама)</h2>
    <div class="formrow">
      <input id="ads-days" type="number" min="1" max="365" value="30" title="Дней неактивности">
      <button onclick="downloadSegment()">Скачать .txt</button>
    </div>
    <div class="note">Файл со ссылками vk.com/id на игроков, которые не заходили
      указанное число дней (по последней активности, только VK-привязки).
      Загрузите список как аудиторию в кабинете VK Рекламы для возвратных кампаний.</div>
  </div>
  <div class="card"><h2>Пульс системы (бета-мониторинг)</h2>
    <div class="formrow">
      <button onclick="loadPulse()">Обновить пульс</button>
    </div>
    <div id="system-pulse" class="result">Нажмите «Обновить пульс».</div>
    <div class="note">Очередь сообщений (лаг = возраст самого старого pending), таймеры,
      онлайн за 15 минут, фаза войны, мутатор недели, размер БД. Лаг > 60 сек или
      failed > 0 — повод разбираться до того, как игроки заметят.</div>
  </div></section>

  <section data-tab="analytics">
  <div class="card"><h2>Нагрузка на сервер</h2>
    <button class="ghost" onclick="toggleSection('srvload', loadServerLoad, this)">Показать</button>
    <div id="srvload" class="result" style="display:none"></div>
  </div>
  <div class="card"><h2>Аналитика игрового мира</h2>
    <button class="ghost" onclick="toggleSection('world', loadWorldAnalytics, this)">Показать</button>
    <div id="world" class="result" style="display:none"></div>
  </div>
  <div class="card"><h2>Журнал аудита</h2>
    <button class="ghost" onclick="toggleSection('auditlog', loadAuditLog, this)">Показать</button>
    <div id="auditlog" class="result" style="display:none"></div>
    <div class="note">Последние 50 действий администрации. Время — московское.</div>
  </div></section>
</main>
<div id="out"></div>
<datalist id="dl-items"></datalist>
<datalist id="dl-modules"></datalist>
<datalist id="dl-factions"></datalist>
<datalist id="dl-abilities"></datalist>
<datalist id="dl-bonuses"></datalist>

<script>
const TABS = [
  ["config", "Конфигурация", ["admin"]],
  ["moderation", "Модерация", ["admin", "moderator"]],
  ["content", "Контент", ["admin", "content_manager"]],
  ["items", "Предметы", ["admin"]],
  ["analytics", "Аналитика", ["admin"]],
  ["tools", "Инструменты", ["admin"]],
];
let ROLE = null, CHOSEN = null, ITEM_MODE = null, ITEMS = [], CONTENT = null;
let CONFIG_SECTIONS = [], OPEN_SECTIONS = new Set();
// ключи конфига с построчным редактором (один элемент = одна строка)
const LINE_LIST_KEYS = new Set(["tips.list", "travel.texts"]);
const $ = (id) => document.getElementById(id);
const KEY = () => $("key").value.trim();
const H = () => ({ "X-Admin-Key": KEY(), "Content-Type": "application/json" });

/* Экранирование: данные из БД (имена игроков, названия контента) попадают в HTML. */
const ESC_MAP = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
const esc = (v) => String(v === undefined || v === null ? "" : v).replace(/[&<>"']/g, c => ESC_MAP[c]);
const pretty = (v) => {
  if (v === undefined || v === null || v === "") return "";
  try { return JSON.stringify(v, null, 2); } catch (e) { return String(v); }
};

function out(text, ok) {
  const el = document.createElement("div");
  el.className = "result " + (ok ? "ok" : "err");
  el.textContent = typeof text === "string" ? text : JSON.stringify(text, null, 2);
  $("out").prepend(el);
}
async function api(method, path, body, silent) {
  const r = await fetch(path, { method, headers: H(), body: body === undefined ? undefined : JSON.stringify(body) });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const msg = apiErrorText(data.detail, r.status);
    if (!silent) out(msg, false);
    throw new Error(msg);
  }
  return data;
}
// FastAPI отдаёт detail объектом {code, message} либо списком ошибок валидации.
function apiErrorText(detail, status) {
  if (typeof detail === "string" && detail) return detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const message = detail.message || detail.code;
    if (message) {
      const details = Array.isArray(detail.details) && detail.details.length
        ? ": " + detail.details.map(d => (typeof d === "string" ? d : JSON.stringify(d))).join("; ")
        : "";
      return String(message) + details;
    }
  }
  if (Array.isArray(detail) && detail.length) {
    return "Проверьте поля: " + detail.map(e => {
      const where = Array.isArray(e.loc) ? e.loc.filter(x => x !== "body" && x !== "query").join(".") : "";
      return (where ? where + ": " : "") + (e.msg || JSON.stringify(e));
    }).join("; ");
  }
  return "HTTP " + status;
}
function renderTabs() {
  $("tabs").innerHTML = "";
  TABS.forEach(([id, label, roles]) => {
    const b = document.createElement("button");
    b.textContent = label;
    const allowed = ROLE && roles.includes(ROLE);
    b.disabled = !allowed;
    b.title = allowed ? "" : "Недоступно для роли: " + ROLE;
    b.onclick = () => {
      document.querySelectorAll("nav button").forEach(x => x.classList.remove("active"));
      document.querySelectorAll("section").forEach(x => x.classList.remove("active"));
      b.classList.add("active");
      document.querySelector('section[data-tab="' + id + '"]').classList.add("active");
    };
    $("tabs").appendChild(b);
  });
  const first = TABS.find(t => ROLE && t[2].includes(ROLE));
  if (first) $("tabs").children[TABS.indexOf(first)].click();
}
async function saveKey() {
  const key = KEY();
  if (!key) { out("Введите API-ключ", false); return; }
  try {
    const me = await api("GET", "/admin/whoami", undefined, true);
    localStorage.setItem("admin-key", key);
    ROLE = me.role;
    $("role").textContent = me.login + " · " + me.role;
    $("role").className = "rolebadge role-" + me.role;
    renderTabs();
    out("Ключ принят: " + me.login + " (" + me.role + ")", true);
    loadEffects();
    if (me.role === "admin") { loadItems(); loadHealth(); loadConfigSections(); }
    if (me.role === "admin" || me.role === "content_manager") {
      restrictContentKinds();
      loadContentList();
    }
  } catch (e) {
    ROLE = null;
    $("role").textContent = "ключ не принят";
    $("role").className = "rolebadge";
    renderTabs();
    out("Ключ не принят: " + e.message, false);
  }
}
async function loadEffects() {
  try {
    const d = await api("GET", "/admin/effects", undefined, true);
    $("effect-code").innerHTML = d.effects.map(e => '<option value="' + esc(e.code) + '">' + esc(e.code) + "</option>").join("");
  } catch (e) {}
}

/* --- JSON-редактор: форматирование, шаблон, живая валидация ---------------------- */
const JSON_TEMPLATES = {
  "event_script:automatic": { variants: [{ chance: 0.6, message: "Удачная разведка.", hull_damage: 0, grants: [{ code: "scrap_metal", qty: 5 }] }] },
  "event_script:interactive": { choices: [
    { key: "1", text: "Принять бой", outcome: { message: "Пираты идут на абордаж!", battle: { enemy: "pirate_scout" } } },
    { key: "2", text: "Уйти с курса", outcome: { message: "Вы ушли от засады." } },
  ] },
  event_conditions: {},
  quest_rewards: { quant: 100, xp: 10, items: [{ code: "nano_patch", qty: 1 }], reputation: { azimuth: 10 } },
  recipe_requirements: {},
  module_params: { attack_bonus: { base: 2, per_level: 1 } },
  module_restrictions: {},
  story_script: { text: "Текст шага…", choices: [{ key: "1", text: "Продолжить", quant: 100 }] },
  enemy_passives: { passive_example: { chance: 0.3, effect: "damage_reduction" } },
  enemy_weaknesses: { weakness_example: { multiplier: 1.5 } },
  item_params: { heal: 15 },
  module_levels: [0, 100, 300, 600],
  allowed_consumables: ["nano_patch", "medkit"],
};
function templateFor(key, el) {
  if (key === "event_script") {
    const prefix = el.dataset.prefix || "";
    const kind = ($(prefix + "-kind") || {}).value || "automatic";
    return JSON_TEMPLATES["event_script:" + (kind === "interactive" ? "interactive" : "automatic")];
  }
  if (key === "item_params") {
    const cat = ($("it-category") || {}).value || "";
    if (cat === "consumable") return { heal: 15 };
    if (cat === "module") return { power: 2 };
    if (cat === "repair_kit") return { repairs: 1 };
    return {};
  }
  return JSON_TEMPLATES[key] !== undefined ? JSON_TEMPLATES[key] : {};
}
function jsonField(id, label, value, opts) {
  opts = opts || {};
  const raw = value === undefined || value === null ? "" : pretty(value);
  return '<div class="formrow" style="display:block">' +
    '<span class="lbl">' + esc(label) + '</span>' +
    '<textarea id="' + id + '" rows="' + (opts.rows || 5) + '" class="mono json-input"' +
    ' data-shape="' + esc(opts.shape || "any") + '" data-template="' + esc(opts.templateKey || "") + '"' +
    ' data-prefix="' + esc(opts.prefix || "") + '" data-refine="' + esc(opts.refine || "") + '"' +
    ' data-label="' + esc(label) + '">' + esc(raw) + "</textarea>" +
    '<div class="jsonbar"><button type="button" class="ghost" data-json-format="' + id + '">Форматировать</button>' +
    '<button type="button" class="ghost" data-json-template="' + id + '">Шаблон</button>' +
    '<span class="jsonstate" id="' + id + '-state"></span></div>' +
    '<div class="fieldhint">' + esc(opts.hint || "") + "</div></div>";
}
function parseJsonText(raw, shape, refine, el) {
  const text = String(raw || "").trim();
  if (!text) {
    if (shape === "array") return { ok: true, value: [] };
    return { ok: true, value: {} };
  }
  let value;
  try { value = JSON.parse(text); } catch (e) { return { ok: false, error: "некорректный JSON: " + e.message }; }
  if (shape === "object" && (value === null || Array.isArray(value) || typeof value !== "object")) {
    return { ok: false, error: "ожидается JSON-объект {...}" };
  }
  if (shape === "array" && !Array.isArray(value)) {
    return { ok: false, error: "ожидается JSON-список [...]" };
  }
  if (refine === "event_script" && value && typeof value === "object") {
    const prefix = (el && el.dataset.prefix) || "";
    const kind = ($(prefix + "-kind") || {}).value || "";
    if (kind === "automatic" && (!Array.isArray(value.variants) || !value.variants.length)) {
      return { ok: false, error: "для automatic нужен непустой variants" };
    }
    // пустой сценарий допустим: служебные события собирают варианты в рантайме
    if (kind === "interactive" && Object.keys(value).length === 0) return { ok: true, value };
    if (kind === "interactive" && (!Array.isArray(value.choices) || !value.choices.length)) {
      return { ok: false, error: "для interactive нужен непустой choices" };
    }
  }
  return { ok: true, value };
}
function setJsonState(el) {
  const state = $(el.id + "-state");
  if (!state) return true;
  const parsed = parseJsonText(el.value, el.dataset.shape, el.dataset.refine, el);
  state.textContent = parsed.ok ? "JSON корректен" : parsed.error;
  state.className = "jsonstate " + (parsed.ok ? "ok" : "err");
  return parsed.ok;
}
function readJson(id) {
  const el = $(id);
  if (!el) throw new Error("Поле JSON не найдено");
  const parsed = parseJsonText(el.value, el.dataset.shape, el.dataset.refine, el);
  if (!parsed.ok) throw new Error("поле «" + (el.dataset.label || "JSON") + "»: " + parsed.error);
  return parsed.value;
}
function formatJson(id) {
  const el = $(id);
  try {
    const parsed = parseJsonText(el.value, el.dataset.shape, el.dataset.refine, el);
    if (!parsed.ok) { setJsonState(el); out("Ошибка: " + parsed.error, false); return; }
    el.value = pretty(parsed.value);
    setJsonState(el);
  } catch (e) { out("Ошибка: " + e.message, false); }
}
function useJsonTemplate(id) {
  const el = $(id);
  const key = el.dataset.template;
  if (!key) return;
  const tmpl = templateFor(key, el);
  if (el.value.trim() && el.value.trim() !== "{}" && !confirm("Заменить текущее содержимое шаблоном?")) return;
  el.value = pretty(tmpl);
  setJsonState(el);
}

/* --- структурированные списки (материалы, цели, товары, бонусы) ------------------ */
const LIST_DEFS = {
  materials: { mode: "array", label: "Материалы", add: "+ материал", fields: [
    { key: "code", label: "Код предмета", type: "item", required: true, placeholder: "scrap_metal" },
    { key: "qty", label: "Кол-во", type: "number", min: 1, default: 1 },
  ] },
  objectives: { mode: "array", label: "Цели задания", add: "+ цель", fields: [
    { key: "type", label: "Тип цели", type: "select", required: true, options: ["expedition_start", "event_resolved", "battle_won", "crafted"] },
    { key: "count", label: "Сколько", type: "number", min: 1, default: 1 },
  ] },
  trader_offers: { mode: "array", label: "Товары торговца", add: "+ товар", fields: [
    { key: "code", label: "Код предмета", type: "item", required: true },
    { key: "qty", label: "Кол-во", type: "number", min: 1, default: 1 },
    { key: "price", label: "Цена", type: "number", min: 0, default: 0 },
    { key: "min_rep", label: "Мин. репутация", type: "number", min: 0, default: 0 },
  ] },
  bonuses: { mode: "map", label: "Бонусы фракции", add: "+ бонус", fields: [
    { key: "key", label: "Ключ бонуса", type: "bonus", required: true, placeholder: "hull_bonus_pct" },
    { key: "value", label: "Значение", type: "number", default: 0 },
  ] },
  reputation: { mode: "map", label: "Репутация", add: "+ фракция", fields: [
    { key: "key", label: "Код фракции", type: "faction", required: true, placeholder: "azimuth" },
    { key: "value", label: "Изменение", type: "number", default: 0 },
  ] },
  abilities: { mode: "strings", label: "Способности (коды)", add: "+ способность", fields: [
    { key: "value", label: "Код способности", type: "ability", required: true, placeholder: "ion_salvo" },
  ] },
};
function listFieldHtml(field, value, name) {
  const attrs = ' data-field="' + name + '" title="' + esc(field.label) + '"';
  if (field.type === "select") {
    let opts = field.options.map(o => '<option value="' + esc(o) + '"' + (o === value ? " selected" : "") + ">" + esc(o) + "</option>").join("");
    if (value && !field.options.includes(value)) {
      opts = '<option value="' + esc(value) + '" selected>' + esc(value) + "</option>" + opts;
    }
    return "<select" + attrs + ">" + opts + "</select>";
  }
  if (field.type === "number") {
    const val = value === undefined || value === null ? "" : value;
    const min = field.min === undefined ? "" : ' min="' + field.min + '"';
    return '<input type="number"' + min + attrs + ' value="' + esc(val) + '" placeholder="' + esc(field.label) + '">';
  }
  const lists = { item: "dl-items", faction: "dl-factions", ability: "dl-abilities", bonus: "dl-bonuses" };
  const listAttr = lists[field.type] ? ' list="' + lists[field.type] + '"' : "";
  return '<input type="text"' + listAttr + attrs + ' value="' + esc(value) + '" placeholder="' + esc(field.placeholder || field.label) + '">';
}
function listRowHtml(listKind, row) {
  const def = LIST_DEFS[listKind];
  let fields;
  if (def.mode === "map") {
    fields = listFieldHtml(def.fields[0], row ? row.key : "", "key") +
      listFieldHtml(def.fields[1], row ? row.value : 0, "value");
  } else if (def.mode === "strings") {
    fields = listFieldHtml(def.fields[0], row || "", "value");
  } else {
    fields = def.fields.map(f => listFieldHtml(f, row ? row[f.key] : f.default, f.key)).join("");
  }
  return '<div class="list-row" data-list-row>' + fields +
    '<button type="button" class="ghost" data-list-del title="Удалить строку">×</button></div>';
}
function listField(id, listKind, value) {
  const def = LIST_DEFS[listKind];
  let rows = "";
  if (def.mode === "map") {
    rows = Object.entries(value || {}).map(([k, v]) => listRowHtml(listKind, { key: k, value: v })).join("");
  } else if (def.mode === "strings") {
    rows = (Array.isArray(value) ? value : []).map(v => listRowHtml(listKind, v)).join("");
  } else {
    rows = (Array.isArray(value) ? value : []).map(v => listRowHtml(listKind, v)).join("");
  }
  return '<div class="formrow" style="display:block"><span class="lbl">' + esc(def.label) + "</span>" +
    '<div class="list" id="' + id + '">' + rows + "</div>" +
    '<div class="jsonbar"><button type="button" class="ghost" data-list-add="' + listKind + '" data-list-target="' + id + '">' + esc(def.add) + "</button></div></div>";
}
function addListRow(btn) {
  const kind = btn.dataset.listAdd, target = btn.dataset.listTarget;
  const box = $(target);
  if (!box) return;
  box.insertAdjacentHTML("beforeend", listRowHtml(kind, null));
  const last = box.lastElementChild;
  const input = last && last.querySelector("input,select");
  if (input) input.focus();
}
function readList(id, listKind) {
  const box = $(id);
  const def = LIST_DEFS[listKind];
  const rows = box ? Array.from(box.querySelectorAll("[data-list-row]")) : [];
  const result = def.mode === "map" ? {} : [];
  rows.forEach((row, index) => {
    const label = def.label + " (строка " + (index + 1) + ")";
    const values = {};
    let any = false;
    def.fields.forEach(f => {
      const el = row.querySelector('[data-field="' + f.key + '"]');
      let raw = el ? el.value.trim() : "";
      if (raw) any = true;
      if (!raw) {
        if (f.default !== undefined) { values[f.key] = f.default; return; }
        if (f.required) throw new Error(label + ": поле «" + f.label + "» не заполнено");
        values[f.key] = "";
        return;
      }
      if (f.type === "number") {
        const n = Number(raw);
        if (!Number.isFinite(n)) throw new Error(label + ": «" + f.label + "» — число");
        if (f.min !== undefined && n < f.min) throw new Error(label + ": «" + f.label + "» не меньше " + f.min);
        values[f.key] = n;
      } else {
        values[f.key] = raw;
      }
    });
    if (!any) return;  // пустая строка — не сохраняем
    if (def.mode === "map") {
      if (!values.key) throw new Error(label + ": ключ не заполнен");
      if (Object.prototype.hasOwnProperty.call(result, values.key)) throw new Error(label + ": ключ «" + values.key + "» повторяется");
      result[values.key] = values.value;
    } else if (def.mode === "strings") {
      result.push(values.value);
    } else {
      result.push(values);
    }
  });
  return result;
}
function fillDatalist(id, entries, valueKey, labelKey) {
  const el = $(id);
  if (!el) return;
  el.innerHTML = (entries || []).map(e => '<option value="' + esc(e[valueKey]) + '">' + esc(e[labelKey] || e[valueKey]) + "</option>").join("");
}

/* --- конфигурация ------------------------------------------------------------- */
const CONFIG_JSON_SHAPES = { "module.level_thresholds": "array", "combat.allowed_consumables": "array" };
const CONFIG_JSON_TEMPLATES = { "module.level_thresholds": "module_levels", "combat.allowed_consumables": "allowed_consumables" };
function csId(sid, key) { return "cs-" + sid + "-" + key.replace(/\./g, "_"); }
async function loadConfigSections() {
  try {
    const d = await api("GET", "/admin/config-sections", undefined, true);
    CONFIG_SECTIONS = d.sections;
    renderConfigSections();
  } catch (e) {}
}
function renderConfigSections() {
  const root = $("config-sections");
  root.innerHTML = "";
  CONFIG_SECTIONS.forEach(s => {
    const card = document.createElement("div");
    card.className = "card";
    let fields = "";
    s.fields.forEach(f => {
      const id = csId(s.id, f.key);
      if (LINE_LIST_KEYS.has(f.key)) {
        // построчный редактор: один элемент = одна строка (ТЗ)
        const items = Array.isArray(f.value) ? f.value : [];
        fields += '<div class="formrow" style="display:block">' +
          '<span class="lbl">' + esc(f.label) + ' (' + items.length + " шт.)</span>" +
          '<textarea id="' + id + '" rows="12" class="mono">' +
          esc(items.join("\\n")) + "</textarea>" +
          '<div class="fieldhint">Каждый элемент — на отдельной строке. Пустые строки игнорируются. Сохраните изменения кнопкой ниже.</div></div>';
      } else if (f.type === "json") {
        fields += jsonField(id, f.label, f.value, {
          shape: CONFIG_JSON_SHAPES[f.key] || "any",
          templateKey: CONFIG_JSON_TEMPLATES[f.key] || "",
          hint: "JSON-значение. Кнопка «Шаблон» подставит пример; ошибки подсвечиваются до сохранения.",
          rows: 4,
        });
      } else {
        const min = f.min === null ? "" : ' min="' + f.min + '"';
        const max = f.max === null ? "" : ' max="' + f.max + '"';
        const step = f.type === "float" ? ' step="any"' : "";
        fields += '<div class="formrow"><span class="lbl">' + esc(f.label) + "</span>" +
          '<input id="' + id + '" type="' + (f.type === "str" ? "text" : "number") + '"' + min + max + step +
          ' value="' + esc(f.value === null ? "" : f.value) + '" style="flex:2"></div>';
      }
    });
    const open = OPEN_SECTIONS.has(s.id);
    card.innerHTML =
      '<div class="formrow" style="align-items:center;margin-bottom:0">' +
      '<h2 style="flex:3;margin:0">' + esc(s.title) + ' <span class="note">(' + s.fields.length + ")</span></h2>" +
      '<button class="ghost" style="flex:0 0 auto" onclick="toggleCard(this, \'' + esc(s.id) + '\')">' + (open ? "Скрыть" : "Показать") + "</button></div>" +
      '<div class="card-body" style="display:' + (open ? "block" : "none") + ';margin-top:12px">' + fields +
      '<div class="formrow"><button class="ghost" onclick="configSectionCancel()">Отменить изменения</button>' +
      '<button onclick="configSectionSave(\'' + esc(s.id) + '\')">Сохранить изменения</button></div></div>';
    root.appendChild(card);
  });
}
function toggleCard(btn, sid) {
  const body = btn.closest(".card").querySelector(".card-body");
  const hidden = body.style.display === "none";
  body.style.display = hidden ? "block" : "none";
  btn.textContent = hidden ? "Скрыть" : "Показать";
  if (hidden) OPEN_SECTIONS.add(sid); else OPEN_SECTIONS.delete(sid);
}
function configSectionCancel() {
  renderConfigSections();
  out("Изменения отменены", true);
}
async function configSectionSave(sid) {
  const s = CONFIG_SECTIONS.find(x => x.id === sid);
  if (!s) return;
  const values = {};
  try {
    for (const f of s.fields) {
      const id = csId(sid, f.key);
      if (LINE_LIST_KEYS.has(f.key)) {
        values[f.key] = $(id).value.split("\\n").map(x => x.trim()).filter(Boolean);
      } else if (f.type === "json") {
        values[f.key] = readJson(id);
      } else {
        const raw = $(id).value.trim();
        if (!raw) throw new Error("поле «" + f.label + "» не заполнено");
        values[f.key] = raw;
      }
    }
    const d = await api("PUT", "/admin/config-sections/" + sid, { values }, true);
    CONFIG_SECTIONS = d.sections;
    renderConfigSections();
    out("Конфигурация сохранена", true);
  } catch (e) {
    out("Ошибка при сохранении. Некорректные значения полей. " + e.message, false);
  }
}
async function cfgGet() {
  const key = $("cfg-key").value.trim();
  if (!key) { out("Введите ключ параметра", false); return; }
  try { out(await api("GET", "/admin/config/" + encodeURIComponent(key), undefined, true), true); }
  catch (e) { out("Ошибка: " + e.message, false); }
}
async function cfgSet() {
  const key = $("cfg-key").value.trim();
  if (!key) { out("Введите ключ параметра", false); return; }
  const raw = $("cfg-value").value.trim();
  if (!raw) { out("Введите значение (JSON)", false); return; }
  let value;
  try { value = JSON.parse(raw); }
  catch (e) { out("Некорректный JSON: строки заключайте в кавычки, например \"text\". " + e.message, false); return; }
  try { out(await api("PUT", "/admin/config/" + encodeURIComponent(key), { value }, true), true); }
  catch (e) { out("Ошибка: " + e.message, false); }
}

/* --- модерация ---------------------------------------------------------------- */
async function findChar() {
  const name = $("find-name").value.trim();
  if (!name) { out("Введите имя персонажа", false); return; }
  try {
    const d = await api("GET", "/admin/lookup?name=" + encodeURIComponent(name), undefined, true);
    $("hits").innerHTML = d.results.map(r =>
      '<div class="hit"><b>' + esc(r.name) + '</b><span class="id mono">' + esc(r.character_id) + "</span>" +
      '<button class="ghost" data-choose data-cid="' + esc(r.character_id) + '" data-aid="' + esc(r.account_id) + '" data-name="' + esc(r.name) + '">Выбрать</button></div>'
    ).join("") || '<div class="note">Никого не найдено.</div>';
  } catch (e) { out("Ошибка поиска: " + e.message, false); }
}
function choose(cid, aid, name) {
  CHOSEN = { cid, aid, name };
  $("ban-card").style.display = "block";
  $("chosen").textContent = name + " · character_id: " + cid;
}
async function banChar() {
  if (!CHOSEN) { out("Сначала найдите и выберите игрока", false); return; }
  const hoursRaw = $("ban-hours").value.trim();
  const hours = hoursRaw ? Number(hoursRaw) : null;
  if (hours !== null && (!Number.isInteger(hours) || hours < 1)) {
    out("Часы бана: целое число от 1 (пусто — навсегда)", false);
    return;
  }
  try {
    await api("POST", "/admin/accounts/" + CHOSEN.aid + "/ban", {
      reason: $("ban-reason").value.trim() || "нарушение",
      hours,
    }, true);
    out("Забанен: " + CHOSEN.name, true);
  } catch (e) { out("Ошибка: " + e.message, false); }
}
async function unbanChar() {
  if (!CHOSEN) { out("Сначала найдите и выберите игрока", false); return; }
  try {
    await api("POST", "/admin/accounts/" + CHOSEN.aid + "/unban", undefined, true);
    out("Разбанен: " + CHOSEN.name, true);
  } catch (e) { out("Ошибка: " + e.message, false); }
}
async function applyEffect() {
  if (!CHOSEN) { out("Сначала найдите и выберите игрока", false); return; }
  if (!$("effect-code").value) { out("Выберите эффект", false); return; }
  let params = {};
  const raw = $("effect-params").value.trim();
  if (raw) {
    try { params = JSON.parse(raw); }
    catch (e) { out("Параметры эффекта: некорректный JSON. " + e.message, false); return; }
  }
  try {
    await api("POST", "/admin/characters/" + CHOSEN.cid + "/effects", {
      code: $("effect-code").value, params,
    }, true);
    out("Эффект " + $("effect-code").value + " наложен на " + CHOSEN.name, true);
  } catch (e) { out("Ошибка: " + e.message, false); }
}
async function setContent() {
  const code = $("ct-code").value.trim();
  if (!code) { out("Введите код контента", false); return; }
  try {
    out(await api("POST", "/admin/content/" + $("ct-table").value + "/" + encodeURIComponent(code) + "/status", { status: $("ct-status").value }, true), true);
  } catch (e) { out("Ошибка: " + e.message, false); }
}

/* --- редактор контента -------------------------------------------------------- */
const CONTENT_LIST_KEYS = { event: "events", quest: "quests", recipe: "recipes", ship: "ships", faction: "factions", enemy: "enemies", module: "modules", story: "story" };
const CONTENT_FIELDS = {
  event: [
    { key: "code", label: "Код (a-z, 0-9, _)", type: "text", required: true },
    { key: "name", label: "Название", type: "text", required: true },
    { key: "description", label: "Описание", type: "textarea" },
    { key: "kind", label: "Тип события", type: "select", options: ["automatic", "interactive"] },
    { key: "fuel_cost", label: "Стоимость топлива", type: "number", min: 0, max: 1000 },
    { key: "danger_min", label: "Опасность: от (1-10)", type: "number", min: 1, max: 10 },
    { key: "danger_max", label: "Опасность: до (1-10)", type: "number", min: 1, max: 10 },
    { key: "can_refuse", label: "Можно отказаться", type: "checkbox" },
    { key: "is_unique_per_expedition", label: "Уникальное за экспедицию", type: "checkbox" },
    { key: "script", label: "Сценарий события (JSON)", type: "json", shape: "object", required: true,
      templateKey: "event_script", refine: "event_script",
      hint: "automatic → {\"variants\": [...]}; interactive → {\"choices\": [...]}. Исход: message, grants[{code,qty}], hull_damage, reputation, battle{enemy}. Кнопка «Шаблон» подставит пример для выбранного типа." },
    { key: "conditions", label: "Условия появления (JSON)", type: "json", shape: "object", templateKey: "event_conditions",
      hint: "Пока не используется игровой логикой; сохраняется как есть. Пусто = {}." },
    { key: "status", label: "Статус", type: "select", options: ["published", "draft", "archived"] },
  ],
  quest: [
    { key: "code", label: "Код (a-z, 0-9, _)", type: "text", required: true },
    { key: "name", label: "Название", type: "text", required: true },
    { key: "description", label: "Описание", type: "textarea" },
    { key: "kind", label: "Тип задания", type: "select", options: ["tutorial", "story", "faction"] },
    { key: "chain_order", label: "Порядок в цепочке", type: "number", min: 0, max: 1000 },
    { key: "objectives", label: "Цели задания", type: "list", list: "objectives" },
    { key: "rewards", label: "Награды (JSON)", type: "json", shape: "object", templateKey: "quest_rewards",
      hint: "{\"quant\": 100, \"xp\": 10, \"items\": [{\"code\": \"nano_patch\", \"qty\": 1}], \"reputation\": {\"azimuth\": 10}}. Неизвестные ключи сохраняются." },
    { key: "status", label: "Статус", type: "select", options: ["published", "draft", "archived"] },
  ],
  story: [
    { key: "code", label: "Код (a-z, 0-9, _)", type: "text", required: true },
    { key: "name", label: "Название шага", type: "text", required: true },
    { key: "description", label: "Примечание (для редакторов)", type: "text" },
    { key: "chapter", label: "Глава", type: "number", min: 1, max: 1000 },
    { key: "step", label: "Шаг в главе", type: "number", min: 1, max: 1000 },
    { key: "script", label: "Сценарий шага (JSON)", type: "json", shape: "object", templateKey: "story_script",
      hint: '{"text": "Текст шага…", "choices": [{"key": "1", "text": "Кнопка", "quant": 100, "grants": [{"code": "microchips", "qty": 1}], "battle": "pirate_scout"}]}. Выборы: quant — кванты, grants — предметы, battle — код врага для сюжетного боя. Для главы нужны ВСЕ её шаги — иначе встроенные шаги главы не подхватятся.' },
    { key: "status", label: "Статус", type: "select", options: ["published", "draft", "archived"] },
  ],
  recipe: [
    { key: "code", label: "Код (a-z, 0-9, _)", type: "text", required: true },
    { key: "name", label: "Название", type: "text", required: true },
    { key: "result_item_code", label: "Предмет результата (код)", type: "item", required: true },
    { key: "result_module_code", label: "Модуль результата (код, если крафт модуля)", type: "module",
      hint: "Для крафта модуля укажите тот же код, что и у предмета результата." },
    { key: "result_qty", label: "Количество результата", type: "number", min: 1, max: 1000 },
    { key: "materials", label: "Материалы", type: "list", list: "materials" },
    { key: "duration_sec", label: "Длительность крафта, сек", type: "number", min: 0, max: 604800 },
    { key: "cancel_return_pct", label: "Возврат материалов при отмене, %", type: "number", min: 0, max: 100 },
    { key: "requirements", label: "Требования (JSON)", type: "json", shape: "object", templateKey: "recipe_requirements",
      hint: "Пока не используется игровой логикой; сохраняется как есть. Пусто = {}." },
    { key: "status", label: "Статус", type: "select", options: ["published", "draft", "archived"] },
  ],
  module: [
    { key: "code", label: "Код (a-z, 0-9, _)", type: "text", required: true },
    { key: "name", label: "Название", type: "text", required: true },
    { key: "description", label: "Описание", type: "textarea" },
    { key: "kind", label: "Тип модуля", type: "select", options: ["skill", "ability"],
      hint: "skill — пассивный бонус из params; ability — активная способность в бою." },
    { key: "faction", label: "Фракция (пусто — универсальный)", type: "faction" },
    { key: "params", label: "Параметры (JSON)", type: "json", shape: "object", templateKey: "module_params",
      hint: "Навык: {\"attack_bonus\": {\"base\": 2, \"per_level\": 1}}. Способность: {\"ability\": \"код\", ...}. Пусто = {}." },
    { key: "max_per_ship", label: "Макс. на корабле", type: "number", min: 1, max: 20 },
    { key: "in_combat_restrictions", label: "Ограничения в бою (JSON)", type: "json", shape: "object", templateKey: "module_restrictions",
      hint: "Свободная структура; сохраняется как есть. Пусто = {}." },
    { key: "status", label: "Статус", type: "select", options: ["published", "draft", "archived"] },
  ],
  faction: [
    { key: "code", label: "Код (a-z, 0-9, _)", type: "text", required: true },
    { key: "name", label: "Название", type: "text", required: true },
    { key: "description", label: "Описание (лор, абзацы через пустую строку)", type: "textarea" },
    { key: "kind", label: "Вид фракции", type: "select", options: ["main", "neutral"] },
    { key: "bonuses", label: "Бонусы фракции", type: "list", list: "bonuses" },
    { key: "trader_offers", label: "Товары торговца", type: "list", list: "trader_offers" },
  ],
  enemy: [
    { key: "code", label: "Код (a-z, 0-9, _)", type: "text", required: true },
    { key: "name", label: "Название", type: "text", required: true },
    { key: "category", label: "Категория", type: "select", options: ["normal", "dangerous", "elite", "boss"] },
    { key: "faction", label: "Фракция", type: "faction" },
    { key: "hull", label: "Здоровье (прочность корпуса)", type: "number", min: 1, max: 1000000 },
    { key: "damage", label: "Урон", type: "number", min: 1, max: 1000000 },
    { key: "xp", label: "xp шаблона (устарело: ядра считаются от боевого потенциала)", type: "number", min: 0, max: 1000000 },
    { key: "reputation", label: "Репутация за победу", type: "list", list: "reputation" },
    { key: "abilities", label: "Способности (коды)", type: "list", list: "abilities" },
    { key: "passives", label: "Пассивы (JSON, elite/boss)", type: "json", shape: "object", templateKey: "enemy_passives",
      hint: "Свободная структура; сохраняется как есть. Пусто = {}." },
    { key: "weaknesses", label: "Слабости (JSON, elite/boss)", type: "json", shape: "object", templateKey: "enemy_weaknesses",
      hint: "Свободная структура; сохраняется как есть. Пусто = {}." },
  ],
  ship: [
    { key: "code", label: "Код (a-z, 0-9, _)", type: "text", required: true },
    { key: "name", label: "Название", type: "text", required: true },
    { key: "faction", label: "Фракция", type: "faction" },
    { key: "max_hull", label: "Прочность корпуса", type: "number", min: 1, max: 100000 },
    { key: "fuel_capacity", label: "Вместимость топлива", type: "number", min: 0, max: 100000 },
    { key: "attack", label: "Атака", type: "number", min: 0, max: 10000 },
    { key: "defense", label: "Защита", type: "number", min: 0, max: 10000 },
    { key: "module_slots", label: "Слотов под модули", type: "number", min: 0, max: 20 },
    { key: "description", label: "Особенности (описание)", type: "text" },
    { key: "price_quant", label: "Цена, квантов (0 — не продаётся)", type: "number", min: 0, max: 100000000 },
    { key: "price_eon", label: "Цена, Эонов", type: "number", min: 0, max: 1000000 },
    { key: "min_reputation", label: "Мин. репутация с фракцией", type: "number", min: 0, max: 10000000 },
  ],
};
const CONTENT_DEFAULTS = {
  event: { kind: "automatic", fuel_cost: 1, danger_min: 1, danger_max: 1, can_refuse: true, is_unique_per_expedition: false, status: "published",
    script: { variants: [{ chance: 1, message: "..." }] }, conditions: {} },
  quest: { kind: "tutorial", chain_order: 0, objectives: [{ type: "expedition_start", count: 1 }], rewards: { quant: 100 }, status: "published" },
  recipe: { result_qty: 1, materials: [{ code: "scrap_metal", qty: 1 }], duration_sec: 60, cancel_return_pct: 50, requirements: {}, status: "published" },
  module: { kind: "skill", faction: "", params: {}, max_per_ship: 1, in_combat_restrictions: {}, status: "published" },
  story: { chapter: 1, step: 1, description: "", status: "published",
    script: { text: "Текст шага…", choices: [{ key: "1", text: "Продолжить", quant: 100 }] } },
  ship: { faction: "", max_hull: 100, fuel_capacity: 50, attack: 5, defense: 5, module_slots: 3,
    description: "", price_quant: 0, price_eon: 0, min_reputation: 0 },
  faction: { kind: "neutral", bonuses: {}, trader_offers: [] },
  enemy: { category: "normal", faction: "", hull: 40, damage: 8, xp: 15, reputation: {}, abilities: [], passives: {}, weaknesses: {} },
};
function fieldHtml(def, id, value, prefix) {
  if (def.type === "checkbox") {
    return '<label style="display:block;margin:6px 0"><input type="checkbox" id="' + id + '"' + (value ? " checked" : "") + "> " + esc(def.label) + "</label>";
  }
  if (def.type === "json") {
    return jsonField(id, def.label, value, { shape: def.shape, templateKey: def.templateKey, refine: def.refine, hint: def.hint, rows: 5, prefix });
  }
  if (def.type === "list") {
    return listField(id, def.list, value);
  }
  if (def.type === "select") {
    const opts = def.options.map(o => '<option value="' + esc(o) + '"' + (o === value ? " selected" : "") + ">" + esc(o) + "</option>").join("");
    return '<div class="formrow"><span class="lbl">' + esc(def.label) + "</span><select id=\"" + id + '" style="flex:2">' + opts + "</select></div>";
  }
  if (def.type === "faction") {
    const factions = (CONTENT && CONTENT.faction_options) || [];
    const opts = '<option value="">— без фракции —</option>' + factions.map(f =>
      '<option value="' + esc(f.code) + '"' + (f.code === value ? " selected" : "") + ">" + esc(f.name) + " (" + esc(f.code) + ")</option>"
    ).join("");
    return '<div class="formrow"><span class="lbl">' + esc(def.label) + "</span><select id=\"" + id + '" style="flex:2">' + opts + "</select></div>";
  }
  if (def.type === "textarea") {
    return '<div class="formrow" style="display:block"><span class="lbl">' + esc(def.label) + "</span>" +
      '<textarea id="' + id + '" rows="3" placeholder="' + esc(def.label) + '">' + esc(value || "") + "</textarea></div>";
  }
  if (def.type === "number") {
    const min = def.min === undefined ? "" : ' min="' + def.min + '"';
    const max = def.max === undefined ? "" : ' max="' + def.max + '"';
    const val = value === undefined || value === null ? "" : value;
    return '<div class="formrow"><span class="lbl">' + esc(def.label) + "</span>" +
      '<input id="' + id + '" type="number"' + min + max + ' value="' + esc(val) + '" style="flex:2"></div>';
  }
  const listAttr = def.type === "item" ? ' list="dl-items"'
    : def.type === "module" ? ' list="dl-modules"' : "";
  const disabled = def.key === "code" && prefix === "ce" ? " disabled" : "";
  return '<div class="formrow"><span class="lbl">' + esc(def.label) + "</span>" +
    '<input id="' + id + '" type="text"' + listAttr + disabled + ' value="' + esc(value) + '" style="flex:2"' +
    ' placeholder="' + esc(def.placeholder || def.label) + '"></div>';
}
function renderContentForm(containerId, prefix, kind, item) {
  const defs = CONTENT_FIELDS[kind] || [];
  $(containerId).innerHTML = defs.map(def => fieldHtml(def, prefix + "-" + def.key, item[def.key], prefix)).join("");
  // live-валидация уже отрисованных JSON-полей
  $(containerId).querySelectorAll(".json-input").forEach(el => setJsonState(el));
}
function readContentField(def, id) {
  const el = $(id);
  if (def.type === "checkbox") return el.checked;
  if (def.type === "json") return readJson(id);
  if (def.type === "list") return readList(id, def.list);
  const raw = el.value.trim();
  if (!raw) {
    if (def.required) throw new Error("поле «" + def.label + "» не заполнено");
    return "";
  }
  if (def.type === "number") {
    const n = Number(raw);
    if (!Number.isFinite(n)) throw new Error("поле «" + def.label + "»: число");
    if (def.min !== undefined && n < def.min) throw new Error("поле «" + def.label + "»: не меньше " + def.min);
    if (def.max !== undefined && n > def.max) throw new Error("поле «" + def.label + "»: не больше " + def.max);
    return n;
  }
  return raw;
}
function collectContentForm(prefix, kind) {
  const data = {};
  for (const def of CONTENT_FIELDS[kind]) data[def.key] = readContentField(def, prefix + "-" + def.key);
  return data;
}
async function loadContentList() {
  try {
    CONTENT = await api("GET", "/admin/content", undefined, true);
    fillDatalist("dl-items", CONTENT.item_options || [], "code", "name");
    fillDatalist("dl-modules", CONTENT.module_options || [], "code", "name");
    fillDatalist("dl-factions", CONTENT.faction_options || [], "code", "name");
    fillDatalist("dl-abilities", (CONTENT.ability_options || []).map(c => ({ code: c, name: c })), "code", "name");
    fillDatalist("dl-bonuses", CONTENT.bonus_options || [], "key", "label");
    contentEditSelect();
    if ($("ca-form").innerHTML) contentAddForm();
  } catch (e) {}
}
function restrictContentKinds() {
  const all = { event: "Событие", quest: "Задание", recipe: "Рецепт", module: "Модуль", story: "Сюжет", ship: "Корабль", faction: "Фракция", enemy: "Враг" };
  const allowed = ROLE === "admin" ? Object.keys(all) : ["event", "quest", "recipe"];
  ["ce-type", "ca-type"].forEach(id => {
    const sel = $(id);
    if (!sel) return;
    const current = sel.value;
    sel.innerHTML = allowed.map(k => '<option value="' + k + '">' + all[k] + "</option>").join("");
    sel.value = allowed.includes(current) ? current : allowed[0];
  });
}
function contentList(kind) {
  if (!CONTENT) return [];
  return CONTENT[CONTENT_LIST_KEYS[kind]] || CONTENT[kind + "s"] || (kind === "enemy" ? CONTENT.enemys : []) || [];
}
function contentEditSelect() {
  const kind = $("ce-type").value;
  const list = contentList(kind);
  $("ce-code").innerHTML = list.map(i => '<option value="' + esc(i.code) + '">' + esc(i.name) + " (" + esc(i.code) + ")</option>").join("");
  contentEditFill();
}
function contentEditFill() {
  const kind = $("ce-type").value;
  const item = contentList(kind).find(x => x.code === $("ce-code").value);
  if (!item) {
    $("ce-form").innerHTML = '<div class="note">Контента этого типа нет. Добавьте новый во вкладке ниже.</div>';
    $("ce-buttons").style.display = "none";
    return;
  }
  renderContentForm("ce-form", "ce", kind, item);
  $("ce-buttons").style.display = "flex";
}
function contentAddStart() {
  $("ca-kind-row").style.display = "flex";
  contentAddForm();
}
function contentAddForm() {
  const kind = $("ca-type").value;
  renderContentForm("ca-form", "ca", kind, CONTENT_DEFAULTS[kind] || {});
  $("ca-buttons").style.display = "flex";
}
async function contentSave(mode) {
  const kind = $(mode === "edit" ? "ce-type" : "ca-type").value;
  let body;
  try { body = collectContentForm(mode === "edit" ? "ce" : "ca", kind); }
  catch (e) { out("Ошибка при сохранении. Некорректные значения полей. " + e.message, false); return; }
  try {
    if (mode === "edit") await api("PUT", "/admin/content/" + kind + "/" + encodeURIComponent(body.code), body, true);
    else await api("POST", "/admin/content/" + kind, body, true);
    out("Контент сохранён", true);
    await loadContentList();
    $("ce-type").value = kind;
    contentEditSelect();
    $("ce-code").value = body.code;
    contentEditFill();
    if (mode === "add") contentCancel("add", true);
  } catch (e) { out("Ошибка при сохранении. Некорректные значения полей. " + e.message, false); }
}
async function contentDelete() {
  const kind = $("ce-type").value, code = $("ce-code").value;
  if (!code) { out("Контент не выбран", false); return; }
  if (!confirm("Удалить «" + code + "»? Если контент используется, он будет отправлен в архив.")) return;
  try {
    const res = await api("DELETE", "/admin/content/" + kind + "/" + encodeURIComponent(code), undefined, true);
    out(res.mode === "archived" ? "Контент отправлен в архив" : "Контент удалён", true);
    await loadContentList();
    $("ce-form").innerHTML = "";
    $("ce-buttons").style.display = "none";
  } catch (e) { out("Ошибка: " + e.message, false); }
}
function contentCancel(mode, silent) {
  if (mode === "edit") {
    $("ce-form").innerHTML = "";
    $("ce-buttons").style.display = "none";
  } else {
    $("ca-form").innerHTML = "";
    $("ca-buttons").style.display = "none";
    $("ca-kind-row").style.display = "none";
  }
  if (!silent) out("Изменения отменены", true);
}

/* --- предметы ----------------------------------------------------------------- */
async function loadItems() {
  try {
    const d = await api("GET", "/admin/items", undefined, true);
    ITEMS = d.items;
    $("item-select").innerHTML = ITEMS.map(i => '<option value="' + esc(i.code) + '">' + esc(i.name) + " (" + esc(i.code) + ")</option>").join("");
    $("it-category").innerHTML = d.categories.map(c => '<option value="' + esc(c) + '">' + esc(c) + "</option>").join("");
    $("it-rarity").innerHTML = d.rarities.map(r => '<option value="' + esc(r) + '">' + esc(r) + "</option>").join("");
    fillDatalist("dl-items", ITEMS, "code", "name");
  } catch (e) {}
}
let ITEM_PARAMS = {};
function renderItemParams() {
  $("it-params-wrap").innerHTML = jsonField("it-params", "Параметры предмета (JSON)", ITEM_PARAMS, {
    shape: "object", templateKey: "item_params", rows: 4,
    hint: "Свободные параметры предмета: для расходников — heal, для модулей — power. Пусто = {}. Кнопка «Шаблон» учитывает выбранный тип.",
  });
}
function itemsMode(mode) {
  ITEM_MODE = mode;
  $("item-select-row").style.display = mode === "edit" ? "flex" : "none";
  $("item-form").style.display = "block";
  $("item-form-title").textContent = mode === "edit" ? "Изменить параметры предмета" : "Новый предмет";
  $("it-code").disabled = mode === "edit";
  if (mode === "edit") fillItemForm(); else clearItemForm();
}
function clearItemForm() {
  ["it-code", "it-name", "it-desc"].forEach(id => { $(id).value = ""; });
  $("it-category").selectedIndex = 0;
  $("it-rarity").selectedIndex = 0;
  $("it-stack").value = 1;
  $("it-unique").checked = false;
  $("it-sellable").checked = true;
  $("it-tradable").checked = true;
  $("it-losable").checked = false;
  $("it-drop-weight").value = 0;
  $("it-battle-drop").value = 0;
  $("it-qty-min").value = 1;
  $("it-qty-max").value = 1;
  ITEM_PARAMS = {};
  renderItemParams();
}
function fillItemForm() {
  const it = ITEMS.find(x => x.code === $("item-select").value);
  if (!it) return;
  $("it-code").value = it.code;
  $("it-name").value = it.name;
  $("it-desc").value = it.description;
  $("it-category").value = it.category;
  $("it-rarity").value = it.rarity;
  $("it-stack").value = it.stack_limit;
  $("it-unique").checked = it.is_unique;
  $("it-sellable").checked = it.sellable;
  $("it-tradable").checked = it.tradable;
  $("it-losable").checked = it.losable_on_defeat;
  $("it-drop-weight").value = it.drop_weight;
  $("it-battle-drop").value = it.battle_drop_weight;
  $("it-qty-min").value = it.drop_qty_min;
  $("it-qty-max").value = it.drop_qty_max;
  ITEM_PARAMS = it.params || {};
  renderItemParams();
}
function collectItemForm() {
  const num = (id, label, min, max) => {
    const raw = $(id).value.trim();
    if (!raw) throw new Error("поле «" + label + "» не заполнено");
    const n = Number(raw);
    if (!Number.isFinite(n)) throw new Error("поле «" + label + "»: число");
    if (min !== undefined && n < min) throw new Error("поле «" + label + "»: не меньше " + min);
    if (max !== undefined && n > max) throw new Error("поле «" + label + "»: не больше " + max);
    return n;
  };
  return {
    code: $("it-code").value.trim(),
    name: $("it-name").value.trim(),
    description: $("it-desc").value.trim(),
    category: $("it-category").value,
    rarity: $("it-rarity").value,
    stack_limit: num("it-stack", "Лимит стека", 1),
    is_unique: $("it-unique").checked,
    sellable: $("it-sellable").checked,
    tradable: $("it-tradable").checked,
    losable_on_defeat: $("it-losable").checked,
    drop_weight: num("it-drop-weight", "Дроп в экспедиции, %", 0, 100),
    battle_drop_weight: num("it-battle-drop", "Дроп в бою, %", 0, 100),
    drop_qty_min: num("it-qty-min", "Количество: от", 1),
    drop_qty_max: num("it-qty-max", "Количество: до", 1),
    params: readJson("it-params"),
  };
}
async function saveItem() {
  let body;
  try { body = collectItemForm(); }
  catch (e) { out("Ошибка: " + e.message, false); return; }
  if (body.drop_qty_max < body.drop_qty_min) { out("Ошибка: количество «до» меньше «от»", false); return; }
  try {
    if (ITEM_MODE === "create") await api("POST", "/admin/items", body, true);
    else await api("PUT", "/admin/items/" + encodeURIComponent(body.code), body, true);
    out("Предмет сохранён", true);
    await loadItems();
    ITEM_MODE = "edit";
    $("item-select-row").style.display = "flex";
    $("item-form-title").textContent = "Изменить параметры предмета";
    $("it-code").disabled = true;
    $("item-select").value = body.code;
    fillItemForm();
  } catch (e) { out("Ошибка: " + e.message, false); }
}
function cancelItem() {
  $("item-form").style.display = "none";
  $("item-select-row").style.display = "none";
  ITEM_MODE = null;
  out("Изменения отменены", true);
}

/* --- аналитика и инструменты -------------------------------------------------- */
async function toggleSection(id, loader, btn) {
  const el = $(id);
  if (el.style.display === "none") {
    try {
      await loader();
      el.style.display = "block";
      btn.textContent = "Скрыть";
    } catch (e) { out("Ошибка: " + e.message, false); }
  } else {
    el.style.display = "none";
    btn.textContent = "Показать";
  }
}
function fmtUptime(sec) {
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  return (h ? h + " ч " : "") + (m ? m + " мин " : "") + s + " с";
}
async function loadServerLoad() {
  const d = await api("GET", "/admin/server-load", undefined, true);
  $("srvload").textContent = [
    "Загрузка CPU процессом API: " + d.cpu_percent + "% (ядер на машине: " + d.cpu_cores + ")",
    "Память процесса API: " + (d.memory_mb === null ? "н/д" : d.memory_mb + " МБ"),
    "Аптайм API: " + fmtUptime(d.uptime_sec),
    "Размер базы данных: " + d.db_size_mb + " МБ",
    "Подключений к БД: " + d.db_connections,
    "Таймеров в очереди: " + d.timers_pending,
    "Сообщений outbox: ожидают " + d.outbox_pending + ", с ошибкой " + d.outbox_failed,
  ].join("\n");
}
async function loadWorldAnalytics() {
  const d = await api("GET", "/admin/analytics", undefined, true);
  const lines = [
    "Всего персонажей: " + d.total_characters,
    "Экспедиций за сутки: " + d.expeditions_today,
    "Боёв за сутки: " + d.battles_today,
    "Оборот рынка за сутки: " + d.market_volume_quant_today + " квантов",
    "Воронка обучения (завершили задание):",
  ];
  (d.tutorial_funnel || []).forEach(f => lines.push("  — «" + f.name + "»: " + f.completed));
  if (!(d.tutorial_funnel || []).length) lines.push("  — пока никто не завершил ни одного задания");
  $("world").textContent = lines.join("\n");
}
async function loadAuditLog() {
  const d = await api("GET", "/admin/audit-log", undefined, true);
  $("auditlog").textContent = (d.entries || [])
    .map(e => e.time_msk + " · " + e.actor + " · " + e.summary)
    .join("\n") || "Журнал пуст.";
}
const HEALTH_LABELS = { vk: "ВК", tg: "Telegram", server: "Сервер" };
function renderHealth(d) {
  const lines = [];
  lines.push("Расписание: " + (d.interval_sec > 0 ? "каждые " + d.interval_sec + " с" : "выключено"));
  if (d.last) {
    lines.push("Последняя проверка (МСК): " + d.last.checked_at_msk);
    (d.targets || ["vk", "tg", "server"]).forEach(t => {
      const r = (d.last.results || {})[t];
      if (!r) { lines.push(HEALTH_LABELS[t] + ": нет данных"); return; }
      lines.push(
        HEALTH_LABELS[t] + ": " + (r.ok ? "✓ работает" : "✗ НЕ работает") +
        (r.latency_ms !== null && r.latency_ms !== undefined ? " (" + r.latency_ms + " мс)" : "") +
        (r.detail ? " — " + r.detail : "")
      );
    });
  } else {
    lines.push("Проверок ещё не было.");
  }
  $("health-status").textContent = lines.join("\n");
  $("health-interval").value = d.interval_sec || 0;
}
async function loadHealth() {
  try { renderHealth(await api("GET", "/admin/health", undefined, true)); } catch (e) {}
}
async function downloadSegment() {
  const days = Number($("ads-days").value || 30);
  try {
    const r = await fetch("/admin/ads-segment?days=" + days, { headers: H() });
    if (!r.ok) { out("Ошибка: " + r.status, false); return; }
    const blob = await r.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "segment_" + days + "d.txt";
    a.click();
    URL.revokeObjectURL(a.href);
    out("Сегмент скачан: " + (blob.size ? Math.round(blob.size / 22) : 0) + " пользователей (оценка)", true);
  } catch (e) { out("Ошибка: " + e.message, false); }
}
async function loadPulse() {
  const box = $("system-pulse");
  box.textContent = "Загрузка…";
  try {
    const p = await api("GET", "/admin/system-pulse", undefined, true);
    const warn = p.outbox.failed > 0 || p.outbox.lag_sec > 60 || p.timers.overdue > 50;
    box.innerHTML =
      "<div><b>" + esc(p.now_msk) + " МСК</b>" + (warn ? ' · <span style="color:#ff6b6b">ВНИМАНИЕ</span>' : " · ок") + "</div>" +
      "<div>Outbox: pending " + p.outbox.pending + ", failed " + p.outbox.failed + ", лаг " + p.outbox.lag_sec + "с</div>" +
      "<div>Таймеры: pending " + p.timers.pending + ", просрочено " + p.timers.overdue + "</div>" +
      "<div>Игроки: всего " + p.players.total + ", онлайн 15м " + p.players.online_15m + "</div>" +
      "<div>Война: " + (p.war ? "цикл " + p.war.cycle + ", стадия " + esc(p.war.stage) : "нет активного цикла") + "</div>" +
      "<div>Мутатор недели: " + esc(p.mutator || "выключены") + "</div>" +
      "<div>База: " + p.db_size_mb + " МБ</div>";
  } catch (e) { box.textContent = "Ошибка: " + e.message; }
}
async function healthCheck(target) {
  $("health-status").textContent = "Проверка…";
  try { renderHealth(await api("POST", "/admin/health/check", { target }, true)); }
  catch (e) { out("Ошибка: " + e.message, false); loadHealth(); }
}
async function healthSchedule() {
  const raw = $("health-interval").value.trim();
  const interval = raw ? Number(raw) : 0;
  if (!Number.isInteger(interval) || interval < 0) { out("Интервал: целое число секунд (0 — выкл)", false); return; }
  try {
    renderHealth(await api("PUT", "/admin/health/schedule", { interval_sec: interval }, true));
    out("Расписание сохранено", true);
  } catch (e) { out("Ошибка: " + e.message, false); }
}

/* --- глобальные обработчики (без inline-данных в onclick) ---------------------- */
document.addEventListener("input", e => {
  if (e.target && e.target.classList && e.target.classList.contains("json-input")) setJsonState(e.target);
});
document.addEventListener("change", e => {
  if (e.target && e.target.id && e.target.id.endsWith("-kind")) {
    const card = e.target.closest(".card, section");
    if (card) card.querySelectorAll(".json-input").forEach(el => setJsonState(el));
  }
});
document.addEventListener("click", e => {
  const fmt = e.target.closest("[data-json-format]");
  if (fmt) { formatJson(fmt.dataset.jsonFormat); return; }
  const tpl = e.target.closest("[data-json-template]");
  if (tpl) { useJsonTemplate(tpl.dataset.jsonTemplate); return; }
  const add = e.target.closest("[data-list-add]");
  if (add) { addListRow(add); return; }
  const del = e.target.closest("[data-list-del]");
  if (del) { const row = del.closest("[data-list-row]"); if (row) row.remove(); return; }
  const chooseBtn = e.target.closest("[data-choose]");
  if (chooseBtn) { choose(chooseBtn.dataset.cid, chooseBtn.dataset.aid, chooseBtn.dataset.name); }
});

$("key").value = localStorage.getItem("admin-key") || "";
if ($("key").value) saveKey(); else { renderTabs(); renderItemParams(); }
</script>
</body>
</html>"""


@router.get("/admin-panel", response_class=HTMLResponse)
async def admin_panel_page() -> HTMLResponse:
    return HTMLResponse(PAGE, headers={"Cache-Control": "no-store, must-revalidate"})
