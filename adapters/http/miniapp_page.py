"""Статичный фронтенд VK Mini App: одностраничное приложение без сборки.

Раздаётся с того же сервера, что и API — launch params из URL iframe
пересылаются в заголовке X-VK-Launch-Params (верификация подписи на сервере).
Шапка-разделы: Корабль (инфо/инвентарь/оснащение), Магазин, Журнал, Статистика.
"""

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse

router = APIRouter(tags=["miniapp-frontend"])


@router.get("/vendor/vkbridge.js")
def vkbridge_js() -> FileResponse:
    """Локальная копия vk-bridge: никакого блокирующего CDN в <head> мини-аппа."""
    from pathlib import Path

    path = Path("assets/js/vkbridge.js")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(
        path,
        media_type="application/javascript",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@router.get("/fonts/{filename}")
async def font_file(filename: str) -> FileResponse:
    """Шрифты мини-аппа (assets/fonts/Arounder.woff2|.ttf)."""
    import re
    from pathlib import Path

    if not re.fullmatch(r"[A-Za-z0-9_-]+\.(woff2|ttf|otf)", filename):
        raise HTTPException(status_code=404, detail="not found")
    path = Path("assets/fonts") / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(path, headers={"Cache-Control": "public, max-age=604800"})


@router.get("/icons/{group}/{filename}")
async def icon_file(group: str, filename: str) -> FileResponse:
    """Раздача иконок предметов/товаров (assets/icons/<группа>/<код>.png)."""
    import re

    from app.images import ICONS_DIR

    if not re.fullmatch(r"[a-z0-9_]+", group) or not re.fullmatch(
        r"[a-z0-9_]+\.(png|jpg|webp)", filename
    ):
        raise HTTPException(status_code=404, detail="not found")
    path = ICONS_DIR / group / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


@router.get("/images/ships/{class_code}/{filename}")
async def ship_image(class_code: str, filename: str) -> FileResponse:
    """Obliques korablya: assets/images/ships/<class>/<tir>.jpg."""
    import re

    from app.images import BASE_DIR

    if not re.fullmatch(r"[a-z_]+", class_code) or not re.fullmatch(
        r"[1-4]\.jpg", filename
    ):
        raise HTTPException(status_code=404, detail="not found")
    path = BASE_DIR / "ships" / class_code / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="not found")
    return FileResponse(path, headers={"Cache-Control": "public, max-age=86400"})


PAGE = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Battle for the Galaxy</title>
<script src="/vendor/vkbridge.js" defer></script>
<style>
@font-face {
  font-family: "Exo 2";
  src: url("/fonts/Exo2.ttf") format("truetype-variations");
  font-weight: 100 900; font-display: swap;
}
:root { color-scheme: dark; }
* { box-sizing: border-box; margin: 0; padding: 0; }
button, input, select, textarea { font-family: inherit; }
body { font-family: "Exo 2", -apple-system, "Segoe UI", Roboto, sans-serif;
  background: #0b1020; color: #e7ecf5; min-height: 100vh; }
header { position: sticky; top: 0; z-index: 5;
  background: rgba(16, 23, 54, 0.72);
  backdrop-filter: blur(16px) saturate(150%); -webkit-backdrop-filter: blur(16px) saturate(150%);
  border-bottom: 1px solid rgba(255, 255, 255, 0.08); padding: 10px 12px 0; }
nav { display: flex; gap: 4px; }
nav button { flex: 1; background: none; border: none; color: #8b96ad; font-size: 12px;
  padding: 8px 2px 10px; cursor: pointer; border-bottom: 2px solid transparent; }
nav button.active { color: #9fb4ff; border-bottom-color: #4d7cff; }
nav button .ico { display: block; font-size: 18px; margin-bottom: 2px; }
main { padding: 14px; max-width: 640px; margin: 0 auto; }
.subtabs { display: flex; gap: 6px; margin-bottom: 12px; }
.subtabs button { flex: 1;
  background: rgba(20, 27, 49, 0.38);
  backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px);
  border: 1px solid rgba(255, 255, 255, 0.10); color: #8b96ad;
  border-radius: 10px; padding: 8px 4px; font-size: 12px; cursor: pointer; }
.subtabs button.active { background: #182142; color: #9fb4ff; border-color: #4d7cff; }
.card {
  background: rgba(20, 27, 49, 0.42);
  backdrop-filter: blur(14px) saturate(150%);
  -webkit-backdrop-filter: blur(14px) saturate(150%);
  border: 1px solid rgba(255, 255, 255, 0.10);
  border-radius: 16px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.28), inset 0 1px 0 rgba(255, 255, 255, 0.07);
  padding: 14px; margin-bottom: 12px;
}
.card h2 { font-size: 13px; color: #9fb4ff; margin-bottom: 10px; text-transform: uppercase; letter-spacing: .5px; }
.row { display: flex; justify-content: space-between; padding: 4px 0; font-size: 14px; }
.row span:last-child { color: #cdd7ee; }
.grid { display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; }
.slot { aspect-ratio: 1;
  background: rgba(13, 19, 48, 0.38);
  backdrop-filter: blur(10px) saturate(140%);
  -webkit-backdrop-filter: blur(10px) saturate(140%);
  border: 1px solid rgba(255, 255, 255, 0.12);
  border-radius: 12px;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.08);
  display: flex; align-items: center; justify-content: center; position: relative;
  font-size: 26px; cursor: pointer; }
.slot:active { border-color: #4d7cff; }
.slot .qty { position: absolute; right: 4px; bottom: 2px; font-size: 11px; color: #fff;
  background: #4d7cff; border-radius: 8px; padding: 0 5px; font-weight: 700; }
.slot.empty { cursor: default; opacity: .35; font-size: 18px; }
.slot.free { border-style: dashed; color: #5b6a8f; font-size: 22px; }
.slot.free:active { border-color: #4d7cff; color: #9fb4ff; }
.slot img { width: 78%; height: 78%; object-fit: contain; }
.bigicon img { width: 96px; height: 96px; object-fit: contain; }
.slot .lvl { position: absolute; left: 4px; top: 2px; font-size: 10px; color: #ffd479; }
.bigicon { font-size: 56px; text-align: center; padding: 10px 0 4px; }
.iname { text-align: center; font-size: 18px; font-weight: 700; }
.rarity { text-align: center; font-size: 12px; margin-bottom: 8px; }
.rar-common { color: #8b96ad; } .rar-rare { color: #6db3ff; }
.rar-epic { color: #c07aff; } .rar-legendary { color: #ff9d5c; } .rar-unique { color: #ffd479; }
.desc { color: #aeb8d0; font-size: 13px; text-align: center; margin-bottom: 8px; }
.chip { display: inline-block; background: #223; border: 1px solid #35406e; border-radius: 12px;
  font-size: 11px; padding: 2px 8px; margin: 2px; color: #cdd7ee; }
.chips { text-align: center; margin-bottom: 6px; }
.btn { display: block; width: 100%; padding: 12px; margin-top: 8px; border: none; border-radius: 10px;
  background: linear-gradient(90deg,#4d7cff,#9b5bff); color: #fff; font-size: 14px; font-weight: 600; cursor: pointer; }
.btn.ghost { background: rgba(27, 36, 68, 0.5); border: 1px solid rgba(255,255,255,0.12);
  backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px); }
.back { background: none; border: none; color: #9fb4ff; font-size: 14px; cursor: pointer; padding: 4px 0 10px; }
.note { color: #8b96ad; font-size: 12px; margin-top: 6px; }
.err { color: #ff7a7a; font-size: 14px; }
.toast { background: #0d1330; border: 1px solid #2f6f4f; border-radius: 8px; padding: 10px;
  font-size: 13px; white-space: pre-wrap; margin-bottom: 12px; }
.quest { border-bottom: 1px dashed #1d2745; padding: 8px 0; }
  .lore p { margin: 8px 0; font-size: 13px; line-height: 1.55; color: #c6cddd; }
  .lore h3 { margin: 14px 0 4px; font-size: 13px; color: #9fb4ff; }
.quest:last-child { border-bottom: none; }
.quest .qn { font-size: 14px; font-weight: 600; }
.quest .qd { font-size: 12px; color: #8b96ad; margin: 2px 0; }
.quest .qp { font-size: 12px; color: #9fb4ff; }
.badge { font-size: 10px; padding: 1px 7px; border-radius: 10px; margin-left: 6px; }
.badge.avail { background: #2f6f4f; color: #d7ffe7; }
.walletbar { display: flex; gap: 14px; justify-content: center; padding: 8px 12px;
  margin-bottom: 12px; border-radius: 12px;
  background: rgba(20, 27, 49, 0.42); border: 1px solid rgba(255,255,255,0.10);
  backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px);
  font-size: 14px; font-weight: 600; }
.mat { display: inline-flex; align-items: center; gap: 3px; margin: 1px 4px 1px 0;
  font-size: 11px; color: #cdd7ee; }
.mat.lack { color: #ff9d9d; }
.mat img { width: 18px; height: 18px; object-fit: contain; }
.craftgrid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.craftcard { display: flex; flex-direction: column; gap: 5px; padding: 10px 8px;
  border-radius: 14px; background: rgba(20, 27, 49, 0.42);
  border: 1px solid rgba(255,255,255,0.10);
  backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px); }
.craftcard .ci { font-size: 34px; text-align: center; }
.craftcard .ci img { width: 44px; height: 44px; object-fit: contain; }
.craftcard .cn { font-size: 12px; font-weight: 700; text-align: center; }
.craftcard .cd { font-size: 11px; color: #8b96ad; text-align: center; }
.craftcard .btn { padding: 9px; font-size: 13px; margin-top: 4px; }
.refinput { width: 100%; padding: 8px 10px; border-radius: 8px; background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.14); color: #e7ecf5; font-size: 12px; margin-top: 6px; }
.btn.sm { display: inline-block; width: auto; padding: 6px 11px; font-size: 13px; margin: 6px 6px 0 0; }
.box { background: rgba(255,255,255,0.03); border: 1px solid rgba(255,255,255,0.08); border-radius: 10px; padding: 10px 11px; margin-top: 8px; }
.boxhead { display: flex; justify-content: space-between; align-items: center; font-weight: 600; font-size: 14px; }
.pbar { height: 7px; background: rgba(255,255,255,0.08); border-radius: 6px; overflow: hidden; margin-top: 6px; }
.pfill { height: 100%; background: linear-gradient(90deg, #5b7cfa, #8b5cf6); border-radius: 6px; }
.pfill.hp { background: linear-gradient(90deg, #ef4444, #f59e0b); }
.catch { font-size: 13px; color: #9fb4ff; text-transform: uppercase;
  letter-spacing: .5px; margin: 14px 0 8px; }
</style>
</head>
<body>
<header>
  <nav id="nav"></nav>
</header>
<main id="content"><div class="card">Загрузка…</div></main>

<script>
window.addEventListener("error", function (e) {
  var c = document.getElementById("content");
  if (c && c.textContent.indexOf("Загрузка") !== -1) {
    c.innerHTML = '<div class="card"><h2>Не удалось открыть приложение</h2><div class="err">'
      + String((e && e.message) || "ошибка скрипта")
      + '</div><button class="btn ghost" onclick="location.reload()">Обновить</button></div>';
  }
});
</script>
<script>
const LP = location.search.replace(/^[?]/, "");
const H = { "X-VK-Launch-Params": LP, "Content-Type": "application/json" };
if (typeof vkBridge !== "undefined") { vkBridge.send("VKWebAppInit"); }

const SECTIONS = [
  ["ship", "🚀", "Корабль"],
  ["craft", "🧪", "Крафт"],
  ["shop", "🛒", "Магазин"],
  ["events", "🗓️", "События"],
  ["journal", "📜", "Журнал"],
  ["help", "❓", "Справка"],
];
const HELP_TABS = [["help", "Справка"], ["lore", "История"]];
const EVENT_TABS = [["war", "Война"], ["boss", "Босс"], ["threat", "Космоугроза"]];
const SHIP_TABS = [["info", "Общая информация"], ["inv", "Инвентарь"], ["waiting", "Ожидание"], ["equip", "Оснащение"]];
const ICONS = { resource: "⛏️", consumable: "💊", supply: "🛰", module: "🔩", repair_kit: "🧰", special: "💎", component: "🧩", trade: "📦" };
const RAR = { common: "обычный", rare: "редкий", epic: "эпический", legendary: "легендарный", unique: "уникальный" };
const VK_HASH = (location.hash || "").replace(/^#/, "") || new URLSearchParams(LP).get("vk_hash") || "";
let SECTION = "ship", SHIP_TAB = "info", HELP_TAB = "help", CRAFT_TAB = 0, SHOP_TAB = "offers", EVENT_TAB = "war", TOAST = "", ME = null;
if (["craft", "shop", "journal", "events"].includes(VK_HASH)) SECTION = VK_HASH;
else if (["war", "boss", "threat"].includes(VK_HASH)) { SECTION = "events"; EVENT_TAB = VK_HASH; }
else if (["inv", "equip", "info"].includes(VK_HASH)) { SECTION = "ship"; SHIP_TAB = VK_HASH; }

const $c = () => document.getElementById("content");
const icon = (cat) => ICONS[cat] || "📦";
const pic = (url, cat) => url ? `<img src="${url}" alt="">` : icon(cat);

async function loadMe() {
  if (!ME) {
    ME = await api("/api/me");
    if (ME.app_bg) {
      document.body.style.background =
        "linear-gradient(rgba(11,16,32,0.55), rgba(11,16,32,0.78)), url('" + ME.app_bg + "') center/cover fixed no-repeat #0b1020";
    }
    await claimRefFromHash();
  }
  return ME;
}
// рефералка: ссылка-приглашение vk.com/appXXX#ref=КОД — VK кладёт hash в параметр vk_hash
async function claimRefFromHash() {
  const vkHash = new URLSearchParams(LP).get("vk_hash") || "";
  const m = ((location.hash || "") + " " + vkHash).match(/ref=([A-Za-z0-9]+)/);
  if (!m) return;
  try {
    const r = await api("/api/ref/claim", { method: "POST", body: JSON.stringify({ code: m[1] }) });
    TOAST = "🎁 Приглашение капитана " + r.inviter + " принято: 7 дней подписки!";
  } catch (e) {
    const msg = String(e.message || "");
    TOAST = msg.indexOf("уже участвовал") !== -1
      ? "🎁 Этот аккаунт уже принимал приглашение — повторная награда не положена."
      : "Рефералка: " + msg;
  }
  history.replaceState(null, "", location.pathname + location.search);
}

async function api(path, opts) {
  const r = await fetch(path, { headers: H, ...opts });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || ("HTTP " + r.status));
  return data;
}
async function act(cmd) {
  try {
    const r = await api("/api/action", { method: "POST", body: JSON.stringify({ cmd }) });
    TOAST = r.message;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;  // состояние могло измениться
  render();
}

function renderNav() {
  document.getElementById("nav").innerHTML = SECTIONS.map(([id, ico, label]) =>
    `<button class="${SECTION === id ? "active" : ""}" onclick="go('${id}')">
       <span class="ico">${ico}</span>${label}</button>`).join("");
}
function go(section) { SECTION = section; SHIP_TAB = "info"; HELP_TAB = "help"; TOAST = ""; render(); }
function goShipTab(tab) { SHIP_TAB = tab; TOAST = ""; render(); }
function goHelpTab(tab) { HELP_TAB = tab; TOAST = ""; render(); }
function goCraftTab(idx) { CRAFT_TAB = idx; TOAST = ""; render(); }
function goShopTab(tab) { SHOP_TAB = tab; TOAST = ""; render(); }
function toast() { return TOAST ? `<div class="toast">${TOAST}</div>` : ""; }
async function walletBar() {
  const me = await loadMe();
  return `<div class="walletbar">
    <span>Эоны: ${me.eon} 💎</span><span>Кванты: ${me.quant} 🪙</span>
    <button class="btn ghost" style="padding:4px 10px;margin:0;width:auto;font-size:12px" onclick="openExchange()">⇄ Обмен</button>
  </div>`;
}
function row(k, v) { return `<div class="row"><span>${k}</span><span>${v}</span></div>`; }
function card(title, html) { return `<div class="card"><h2>${title}</h2>${html}</div>`; }

// --- Обмен Эонов/Квантов (аукцион/обмен) -----------------------------------------
let EXCHANGE_SIDE = "buy";
function sparkline(history) {
  if (!history || history.length < 2) return `<div class="note">Сделок за 24ч пока не было 2 и более — движение курса появится здесь со второй сделкой.</div>`;
  const rates = history.map(h => h.rate_quant);
  const min = Math.min(...rates), max = Math.max(...rates);
  const span = Math.max(1, max - min);
  const w = 300, h = 60, step = w / (rates.length - 1);
  const pts = rates.map((r, i) => `${(i * step).toFixed(1)},${(h - ((r - min) / span) * h).toFixed(1)}`).join(" ");
  return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="60" preserveAspectRatio="none">
    <polyline points="${pts}" fill="none" stroke="#4d7cff" stroke-width="2"/>
  </svg>
  <div class="row"><span>мин. ${min}</span><span>макс. ${max}</span></div>`;
}
async function openExchange() {
  SECTION = "exchange";
  TOAST = "";
  render();
}
async function viewExchange() {
  const ex = await api("/api/exchange");
  const price = EXCHANGE_SIDE === "buy" ? ex.buy_price_quant : ex.sell_price_quant;
  let html = `<button class="back" onclick="go('ship')">← Назад</button>` + toast();
  html += card("⇄ Обмен Эонов / Квантов",
    row("Доступно", `💎 ${ex.eon} · 🪙 ${ex.quant}`) +
    row("Ориентир курса", `${ex.reference_price_quant} 🪙 за 1 💎`) +
    row("Покупка Эона (+5%)", `${ex.buy_price_quant} 🪙`) +
    row("Продажа Эона (−5%)", `${ex.sell_price_quant} 🪙`));
  html += card("📊 Движение курса за 24 часа", sparkline(ex.history_24h));
  html += `<div class="card">
    <div class="subtabs">
      <button class="${EXCHANGE_SIDE === 'buy' ? 'active' : ''}" onclick="setExchangeSide('buy')">Купить Эоны</button>
      <button class="${EXCHANGE_SIDE === 'sell' ? 'active' : ''}" onclick="setExchangeSide('sell')">Продать Эоны</button>
    </div>
    <input id="exAmount" type="number" min="1" step="1" placeholder="Кол-во Эонов"
      style="width:100%;padding:10px;border-radius:8px;border:1px solid #35406e;background:#131a38;color:#e7ecf5;margin-top:8px">
    <div class="note">Цена за 1 Эон: ${price} Квантов.</div>
    <button class="btn" onclick="doExchange()">${EXCHANGE_SIDE === 'buy' ? 'Купить' : 'Продать'}</button>
  </div>`;
  return html;
}
function setExchangeSide(side) { EXCHANGE_SIDE = side; TOAST = ""; render(); }
async function doExchange() {
  const amount = parseInt(document.getElementById("exAmount").value, 10);
  if (!amount || amount <= 0) { TOAST = "Укажите количество Эонов."; render(); return; }
  try {
    const r = await api("/api/exchange/swap", { method: "POST", body: JSON.stringify({ side: EXCHANGE_SIDE, amount }) });
    TOAST = `Успешно: ${r.side === 'buy' ? 'куплено' : 'продано'} ${r.amount_eon} Эонов по ${r.price_quant} за штуку (всего ${r.total_quant} Квантов).`;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;
  render();
}

// --- Корабль: общая информация -------------------------------------------------
async function titlePicker() {
  const t = await api("/api/titles");
  if (!t.owned.length) {
    return card("🎖 Титул", `<div class="note">Титулов нет. Эпические титулы — в магазине,
      за достижения — в игре (война, первые победы).</div>`);
  }
  const opts = [`<option value="">Без титула</option>`]
    .concat(t.owned.map(o => `<option value="${o.code}" ${o.code === t.active ? "selected" : ""}>${o.name}</option>`));
  return card("🎖 Титул (виден в PvP и событиях)",
    row("Сейчас", t.display) +
    `<div class="formrow"><select id="titleSelect">${opts.join("")}</select>
      <button class="btn" onclick="saveTitle()">Сохранить</button></div>`);
}
async function saveTitle() {
  const code = document.getElementById("titleSelect").value || null;
  try {
    const r = await api("/api/titles/equip", { method: "POST", body: JSON.stringify({ code }) });
    TOAST = r.message;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  render();
}

async function viewShipInfo() {
  const me = await loadMe();
  const s = await api("/api/stats");
  const winrate = s.battles_total ? Math.round(100 * s.battles_won / s.battles_total) + "%" : "—";
  let html = await walletBar();
  html += card("👤 Капитан",
    row("Ник", me.name) + row("Фракция", me.faction || "—") + row("В игре с", me.created_at || "—"));
  html += await titlePicker();  // выбор титула — под блоком «Капитан»
  try {
    const r = await api("/api/ref");
    let rb = `<div class="note">Позовите друга: <b>оба получите по 7 дней подписки</b>. Друг открывает вашу ссылку до создания персонажа (или вводит ваш код) — награда приходит автоматически. Лимит: ${r.max_invites} друзей.</div>`;
    rb += row("Приглашено друзей", `${r.invites} / ${r.max_invites}`)
      + row("Подписка за друзей", `${r.invites * 7} дн.`)
      + row("Ваш код приглашения", `<b>${r.short_code || r.code.slice(0, 8)}</b>`);
    if (r.link) {
      rb += `<input class="refinput" value="${r.link}" readonly>`
        + `<div><button class="btn sm" onclick="copyRefLink('${r.link}')">📋 Копировать ссылку</button>`
        + `<button class="btn sm" onclick="shareRefVk('${r.link}')">📨 Поделиться в VK</button></div>`;
    }
    rb += r.invited
      ? `<div class="note" style="margin-top:6px">✅ Вы уже принимали приглашение — бонусная подписка получена.</div>`
      : `<div class="note" style="margin-top:6px">Вас пригласил друг? Введите его код:</div><input id="refCodeInput" class="refinput" placeholder="Код друга (8 знаков)"><button class="btn sm" onclick="refClaimManual()">Применить код</button>`;
    html += card("🎁 Друзья: +7 дней подписки обоим", rb);
  } catch (e) {}
  if (me.ship) {
    const s = me.ship;
    const status = { dock: "космопорт", expedition: "экспедиция", returning: "возвращение", battle: "бой" }[s.status] || s.status;
    const shipImg = s.class_code
      ? `<img src="/images/ships/${s.class_code}/${(s.visual_tier || 0) + 1}.jpg" onerror="this.remove()" style="width:100%;border-radius:10px;margin-bottom:8px">`
      : "";
    html += card("🚀 Корабль", shipImg +
      row("Прочность", s.hull) + row("Поломки", s.malfunctions) +
      row("Топливо", s.fuel) + row("Статус", status));
  }
  if (me.combat) {
    const c = me.combat;
    let buffsHtml = "";
    if (me.buffs && me.buffs.length) {
      buffsHtml = me.buffs.map(b => {
        const left = b.expires_at ? Math.max(0, Math.round((new Date(b.expires_at) - Date.now()) / 60000)) : "?";
        return row((b.group === "attack" ? "⚔️" : "🛡") + " " + b.label, "+" + b.value + " · ещё " + left + " мин");
      }).join("");
    }
    html += card("⚔️ Боевые характеристики",
      row("Мощь", c.might) + row("Крит", c.crit_chance_pct + "% (+" + c.crit_damage_pct + "%)") +
      row("Точность", c.accuracy) + row("Уклонение", c.evasion) +
      row("🏅 Боевой потенциал", c.potential) + buffsHtml);
  }
  html += card("✨ Прогресс", row("🍀 Удача", me.luck) + row("Инвентарь (слотов)", me.inventory_size));
  html += card("📊 Показатели",
    row("Боёв", s.battles_total) + row("Побед", s.battles_won + " (" + winrate + ")") +
    row("Экспедиций", s.expeditions_total) + row("Заданий выполнено", s.quests_completed));
  return html;
}

async function copyRefLink(link) {
  let ok = false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(link);
      ok = true;
    }
  } catch (e) {}
  if (!ok) {
    const inp = document.createElement("input");
    inp.value = link;
    document.body.appendChild(inp);
    inp.select();
    try { document.execCommand("copy"); ok = true; } catch (e) {}
    document.body.removeChild(inp);
  }
  TOAST = ok ? "✅ Ссылка скопирована — отправьте её другу!" : ("Ваша ссылка: " + link);
  render();
}
async function shareRefVk(link) {
  try {
    if (typeof vkBridge !== "undefined" && vkBridge.send) {
      await vkBridge.send("VKWebAppShare", { link });
      return;
    }
  } catch (e) {}
  await copyRefLink(link);
}
async function refClaimManual() {
  const el = document.getElementById("refCodeInput");
  const code = el ? el.value.trim() : "";
  if (!code) { TOAST = "Введите код приглашения друга."; render(); return; }
  try {
    const r = await api("/api/ref/claim", { method: "POST", body: JSON.stringify({ code }) });
    TOAST = "🎁 Приглашение капитана «" + r.inviter + "» принято! Вам начислено 7 дней подписки.";
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;
  render();
}

// --- Корабль: инвентарь (слоты) -------------------------------------------------
async function viewInventory() {
  // склад — блок ниже инвентаря, только в космопорте (в рейде недоступен)
  const me = await loadMe();
  let html = await renderInventory("ship", "📦 Инвентарь");
  if (me.ship && me.ship.status === "dock" && !me.expedition) {
    html += await renderInventory("warehouse", "🏗 Склад космопорта");
  }
  return html;
}
async function viewWarehouse() {
  return await renderInventory("warehouse", "🏗 Склад космопорта");
}
async function viewWaiting() {
  return (await renderInventory("waiting", "📥 Ожидает получения"))
    + `<div class="note">Предметы переместятся в инвентарь автоматически,
       как только там появится место (или продайте лишнее).</div>`;
}
async function renderInventory(kind, title) {
  const inv = await api("/api/inventory?kind=" + kind);
  const total = inv.size_limit || inv.items.length;
  let cells = inv.items.map(i =>
    `<div class="slot" onclick="openItem('${i.code}')" title="${i.name}">
       ${pic(i.icon, i.category)}<span class="qty">${i.qty}</span></div>`).join("");
  for (let k = inv.items.length; k < Math.min(total, Math.max(10, inv.items.length)); k++) {
    cells += `<div class="slot empty">·</div>`;
  }
  const bgStyle = inv.bg
    ? ` style="background: linear-gradient(rgba(11,16,32,0.35), rgba(11,16,32,0.55)), url('${inv.bg}') center/cover no-repeat"`
    : "";
  return await walletBar()
    + `<div class="card"${bgStyle}><h2>${title} (${inv.items.length}/${inv.size_limit || "∞"})</h2><div class="grid">${cells}</div></div>`
    + `<div class="note">Нажмите на предмет, чтобы открыть его карточку.</div>`;
}

// --- Корабль: оснащение ---------------------------------------------------------
async function viewEquipment() {
  const eq = await api("/api/equipment");
  const cell = (m, kind) =>
    `<div class="slot" onclick="${kind ? `openSlotPicker('${kind}','${m.code}')` : `openItem('${m.code}')`}" title="${m.name}">
       ${m.icon ? pic(m.icon, m.kind) : (m.kind === "ability" ? "⚡" : "🔩")}<span class="lvl">ур.${m.level}</span></div>`;
  const free = (kind, count) => Array.from({ length: count }, () =>
    `<div class="slot free" onclick="openSlotPicker('${kind}')" title="Установить модуль">＋</div>`).join("");
  const passiveFree = Math.max(0, (eq.passive_slots_total || 0) - eq.passive_modules.length);
  const activeFree = Math.max(0, (eq.active_slots_total || 0) - eq.active_modules.length);
  const su = eq.ship_upgrades || {};
  const sysRow = (track, s) => {
    if (!s) return "";
    if (s.level >= s.max_level) {
      return `<div class="quest"><div class="qn">${s.name} <span class="qp">ур. ${s.level} (макс.)</span></div></div>`;
    }
    const n = s.next;
    const repLine = n.rep_ok
      ? `реп. ${n.rep_current}/${n.rep_required} «${n.faction_name}»`
      : `<span style="color:#e05c5c">нужна реп. ${n.rep_required} «${n.faction_name}» (у вас ${n.rep_current})</span>`;
    return `<div class="quest"><div class="qn">${s.name} <span class="qp">ур. ${s.level}/${s.max_level}</span></div>
      <div class="qp">${s.effect}</div>
      <div class="qp">Следующий: ${n.cores} 🔧 + ${n.mat_qty}× ${n.mat_name || n.mat_code} · ${repLine} · ${n.minutes} мин</div>
      <button class="btn ghost" onclick="upgradeShip('${track}')" ${n.rep_ok ? "" : "disabled"}>Улучшить</button></div>`;
  };
  const rushBtn = su.pending
    ? `<button class="btn" onclick="rushShip()">⚡ Ускорить текущее улучшение</button>` : "";
  const shipCard = card("🚀 Корпус: " + (su.class_name || "Разведчик"),
    `<div class="note">Системы корабля прокачиваются крафтом: ядра + ресурсы.
      Уровни открывает репутация с ВАШЕЙ фракцией (1-й уровень — сразу).
      Смена облика — по мере прокачки.</div>`
    + (su.systems ? Object.keys(su.systems).map(t => sysRow(t, su.systems[t])).join("") : "")
    + rushBtn);
  return await walletBar()
    + card("🔧 Модульные ядра", `<div class="note">В наличии: <b>${eq.cores}</b> 🔧 — падают с PvE-противников и в наградах за задания. Тапните модуль, чтобы улучшить его.</div>`)
    + shipCard
    + card("🔩 Пассивные модули",
      `<div class="grid">${eq.passive_modules.map(m => cell(m, "passive")).join("")}${free("passive", passiveFree)}</div>`)
    + card("⚡ Активные модули",
      `<div class="grid">${eq.active_modules.map(m => cell(m, "active")).join("")}${free("active", activeFree)}</div>`)
    + (eq.storage.length ? card("🎒 Модули в инвентаре", `<div class="grid">${eq.storage.map(m => cell(m)).join("")}</div>`) : "")
    + `<div class="note">Тап по слоту (пустому или занятому) — подбор модуля из инвентаря: установка и замена.</div>`;
}

// Подбор модуля в слот: инвентарь, отфильтрованный под этот слот.
// Пустой слот — установка; занятый (currentCode) — замена (снять старый + поставить новый).
async function openSlotPicker(kind, currentCode) {
  const eq = await api("/api/equipment");
  const all = [...eq.passive_modules, ...eq.active_modules, ...eq.storage];
  const current = currentCode ? all.find(m => m.code === currentCode) : null;
  const fit = eq.storage.filter(m => kind === "active" ? m.kind === "ability" : m.kind !== "ability");
  const cellPick = (m) =>
    `<div class="slot" onclick="pickModule('${m.code}', ${currentCode ? `'${currentCode}'` : "null"})" title="${m.name}">
       ${m.icon ? pic(m.icon, m.kind) : (m.kind === "ability" ? "⚡" : "🔩")}
       <span class="lvl">ур.${m.level}</span></div>`;
  let html = `<button class="back" onclick="render()">← Назад</button>` + toast();
  if (current) {
    html += card("Сейчас в слоте",
      `<div class="quest"><div class="qn">${current.name} <span class="qp">ур. ${current.level}</span></div></div>
       <button class="btn ghost" onclick="openItem('${current.code}')">Карточка модуля</button>
       <button class="btn ghost" onclick="act('uninstall ${current.code}')">Снять без замены</button>
       <div class="note">Выбор модуля ниже заменит текущий.</div>`);
  }
  html += card(kind === "active" ? "⚡ Инвентарь: активные модули" : "🔩 Инвентарь: пассивные модули",
    fit.length
      ? `<div class="grid">${fit.map(cellPick).join("")}</div>`
      : `<div class="note">В инвентаре нет подходящих модулей${kind === "active" ? " со способностями" : ""}.
         Модули добываются в экспедициях и покупаются.</div>`);
  $c().innerHTML = html;
}

// установка с заменой: сначала снять текущий (если есть), затем поставить выбранный
async function pickModule(code, replaceCode) {
  try {
    if (replaceCode) {
      await api("/api/action", { method: "POST", body: JSON.stringify({ cmd: "uninstall " + replaceCode }) });
    }
    const r = await api("/api/action", { method: "POST", body: JSON.stringify({ cmd: "install " + code }) });
    TOAST = r.message;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;
  render();
}

// --- Карточка предмета / товара (универсальная) ---------------------------------
async function openItem(code) {
  const it = await api("/api/items/" + encodeURIComponent(code));
  let chips = `<span class="chip">${RAR[it.rarity] || it.rarity}</span>`;
  if (it.is_unique) chips += `<span class="chip">уникальный</span>`;
  if (!it.tradable) chips += `<span class="chip">персональный</span>`;
  if (!it.sellable) chips += `<span class="chip">не продаётся</span>`;
  chips += `<span class="chip">стек до ${it.stack_limit}</span>`;
  let html = `<button class="back" onclick="render()">← Назад</button>` + toast();
  html += `<div class="card"><div class="bigicon">${pic(it.icon, it.category)}</div>
    <div class="iname">${it.name}</div>
    <div class="rarity rar-${it.rarity}">${RAR[it.rarity] || it.rarity}</div>
    <div class="desc">${it.description || ""}</div>
    <div class="chips">${chips}</div>
    ${row("У вас", it.owned + " шт.")}
    ${it.module ? row("Состояние", it.module.installed ? "установлен" : "в инвентаре") : ""}
    ${it.module && it.module.effect ? row("Эффект сейчас", it.module.effect) : ""}
  </div>`;
  if (it.module) html += trainCard(it.code, it.module);
  html += marketCard(it);
  if (it.actions.length) {
    html += card("Действия", it.actions.map(a =>
      `<button class="btn" onclick="act('${a.cmd.replace(/'/g, "")}')">${a.label}</button>`).join(""));
  }
  $c().innerHTML = html;
}

// --- Аукцион в карточке предмета (маркет с фикс-ценой) ----------------------------
function marketCard(it) {
  if (!it.market) return "";
  const m = it.market, st = m.stats;
  let html = card("📊 Аукцион: статистика за 24 часа", st.deals
    ? row("Сделок", st.deals) + row("Объём, шт.", st.volume) +
      row("Мин / сред / макс за 1 шт.", st.min_unit + " / " + st.avg_unit + " / " + st.max_unit)
    : `<div class="note">За последние 24 часа сделок не было.</div>`);
  let btns = `<div class="formrow">
    <button class="btn" onclick="toggleBlock('mBook')">Купить лот</button>
    <button class="btn" onclick="toggleBlock('mBuy')">Купить по рынку</button>`;
  if (m.can_sell) btns += `<button class="btn" onclick="toggleBlock('mSell')">Продать</button>`;
  btns += `</div>`;
  const book = `<div id="mBook" style="display:none">` + (m.lots.length
    ? m.lots.map(l => `<div class="quest"><div class="qn">${l.qty} шт. × ${l.unit_price} 🪙 = <b>${l.total} 🪙</b></div>
        ${l.own ? `<span class="note">ваш лот</span>`
                : `<button class="btn" onclick="marketBuyLot('${l.lot_id}', '${it.code}')">Купить лот</button>`}</div>`).join("")
    : `<div class="note">Сейчас лотов нет.</div>`) + `</div>`;
  const buy = `<div id="mBuy" style="display:none"><div class="formrow">
      <span class="lbl">Количество</span>
      <input id="mbQty" type="number" min="1" step="1" value="1" style="flex:1"></div>
    <button class="btn" onclick="marketBuy('${it.code}')">Подтвердить покупку</button>
    <div class="note">Выкуп идёт от самого дешёвого лота; неполный лот — можно.</div></div>`;
  const sell = m.can_sell ? `<div id="mSell" style="display:none">
      <div class="formrow"><span class="lbl">Цена за 1 шт., 🪙</span>
        <input id="msPrice" type="number" min="1" step="1" value="${m.default_sell_price ?? ""}" style="flex:1"></div>
      <div class="formrow"><span class="lbl">Количество в лоте</span>
        <input id="msQty" type="number" min="1" step="1" value="1" style="flex:1"></div>
      <button class="btn" onclick="marketSell('${it.code}')">Выставить на аукцион</button></div>` : "";
  html += card("⚖️ Аукцион", btns + book + buy + sell);
  return html;
}
function toggleBlock(id) {
  const el = document.getElementById(id);
  el.style.display = el.style.display === "none" ? "block" : "none";
}
async function marketBuyLot(lotId, code) {
  try {
    const r = await api("/api/market/buy-lot", { method: "POST", body: JSON.stringify({ lot_id: lotId }) });
    TOAST = `Куплен лот: ${r.bought} шт. за ${r.spent} 🪙`;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;
  await openItem(code);
}
async function marketBuy(code) {
  const qty = Number(document.getElementById("mbQty").value) || 1;
  try {
    const r = await api("/api/market/buy", { method: "POST", body: JSON.stringify({ item_code: code, qty }) });
    TOAST = `Куплено ${r.bought} шт. за ${r.spent} 🪙` +
      (r.bought < r.requested ? ` (запрошено ${r.requested} — лотов не хватило)` : "");
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;
  await openItem(code);
}
async function marketSell(code) {
  const unit_price = Number(document.getElementById("msPrice").value) || 0;
  const qty = Number(document.getElementById("msQty").value) || 1;
  try {
    await api("/api/market/sell", { method: "POST", body: JSON.stringify({ item_code: code, qty, unit_price }) });
    TOAST = `Лот выставлен: ${qty} шт. × ${unit_price} 🪙`;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;
  await openItem(code);
}

// --- Прокачка модулей ядрами (ТЗ) -------------------------------------------------
function trainCard(code, m) {
  if (!m) return "";
  const resLine = (m.next_level_resources || []).map(r => `${r.name || r.code} ×${r.qty}`).join(", ");
  const costLine = `Следующий уровень: ${m.next_level_cores} 🔧 ядер` + (resLine ? ` + ${resLine}` : "");
  const btn = m.can_upgrade
    ? `<button class="btn" onclick="upgradeMod('${code}')">Улучшить до ур. ${m.level + 1}</button>`
    : `<button class="btn" disabled style="opacity:.4">Не хватает материалов</button>`;
  return card("🔧 Улучшение модуля",
    `<div class="note">Уровень ${m.level} (бесконечная прокачка, прибавка за уровень маленькая).</div>
     <div class="note">${costLine}. В наличии ядер: <b>${m.owned_cores}</b>.</div>
     <div class="formrow">${btn}</div>`);
}
async function upgradeMod(code) {
  try {
    const r = await api("/api/action", { method: "POST", body: JSON.stringify({ cmd: `upgrade ${code}` }) });
    TOAST = r.message;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;
  await openItem(code);
}

// --- Крафт -----------------------------------------------------------------------
async function viewCraft() {
  const d = await api("/api/recipes");
  let html = await walletBar();
  if (d.jobs.length) {
    html += card("🛠 Производство (" + d.jobs.length + "/" + d.slots_total + ")",
      d.jobs.map(j => `<div class="quest"><div class="qn">${j.name} <span class="qp">до ${j.finishes_at}</span></div>
        <button class="btn ghost" onclick="act('craftcancel ${j.idx}')">Отменить</button></div>`).join(""));
  }
  const CATS = [
    ["consumable", "💊 Расходуемое, ремонт и усиления"],
    ["repair_kit", null],  // входят в первый раздел
    ["buff", null],
    ["supply", "🛰 Припасы фронта"],
    ["module_active", "⚡ Активные и пассивные модули"],
    ["module_passive", null],
    ["component", "🧩 Компоненты"],
    ["resource", null],
    ["special", null],
  ];
  // категории, сгруппированные по разделам (порядок как в CATS)
  const GROUPS = [];
  {
    let current = null;
    for (const [cat, title] of CATS) {
      if (title) { current = { title, cats: [cat] }; GROUPS.push(current); }
      else if (current) current.cats.push(cat);
    }
  }
  const INSTANT = new Set(["consumable", "buff"]);
  const craftCard = (r) => {
    const mats = r.materials.map(m =>
      `<span class="mat ${m.have < m.need ? "lack" : ""}">${m.icon ? `<img src="${m.icon}">` : ""}${m.name} ${m.have}/${m.need}</span>`
    ).join("");
    const maxN = r.materials.length
      ? Math.min(...r.materials.map(m => Math.floor(m.have / Math.max(1, m.need))))
      : 0;
    const instant = INSTANT.has(r.result.category || "");
    const timeLabel = instant ? "⚡ мгновенно" : `${r.duration_sec} с`;
    const buttons = r.can_craft
      ? `<button class="btn" onclick="act('craft ${r.code} 1')">Создать 1</button>
         <button class="btn ghost" onclick="act('craft ${r.code} all')">Создать всё (${maxN})</button>`
      : `<button class="btn" disabled style="opacity:.4">Не хватает</button>`;
    return `<div class="craftcard">
      <div class="ci">${r.result.icon ? `<img src="${r.result.icon}">` : "🧪"}</div>
      <div class="cn">«${r.name}»</div>
      <div class="cd">${r.result.qty}× ${r.result.name} · ${timeLabel}</div>
      ${r.result.effect ? `<div class="cd" style="color:#9fb4ff">⚡ ${r.result.effect}</div>` : ""}
      <div>${mats}</div>
      ${buttons}
    </div>`;
  };
  // разделы рецептов — вкладками (CRAFT_TAB)
  const tabs = GROUPS
    .map(g => ({ short: (g.title.split(" ")[1] || g.title).replace(/,$/, ""),
                 list: d.recipes.filter(r => g.cats.includes(r.result.category || "special")) }))
    .filter(g => g.list.length);
  const activeIdx = Math.min(CRAFT_TAB, Math.max(0, tabs.length - 1));
  const active = tabs[activeIdx] || { short: "", list: [] };
  html += `<div class="subtabs">` + tabs.map((g, i) =>
    `<button class="${i === activeIdx ? "active" : ""}" onclick="goCraftTab(${i})">${g.short}</button>`).join("") + `</div>`;
  html += `<div class="craftgrid">${active.list.map(craftCard).join("")}</div>`;
  return html;
}

// --- Перки (постоянные улучшения за Эоны) ----------------------------------------
async function viewShopPerks() {
  const d = await api("/api/perks");
  const rows = d.perks.map(p => {
    const lvl = `<div class="qp">${p.level}/${p.max_level}</div>`;
    const btn = p.price_eon === null
      ? `<button class="btn ghost" disabled style="opacity:.4">МАКС</button>`
      : `<button class="btn" onclick="buyPerk('${p.code}')">${p.price_eon} 💎</button>`;
    return `<div class="quest"><div class="qn">${p.name}</div>
      <div class="qd">${p.description}</div>${lvl}${btn}</div>`;
  }).join("");
  return card("⚙️ Постоянные перки",
    `<div class="note">Действуют навсегда. Цена растёт с каждым уровнем. ` +
    `Эоны — покупка или обмен квантов на рынке.</div>` + rows);
}
async function buyPerk(code) {
  try {
    const r = await api("/api/perks/buy", { method: "POST", body: JSON.stringify({ code }) });
    TOAST = `⚙️ «${r.perk}» — уровень ${r.level} за ${r.cost} Эонов`;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  render();
}

// --- Магазин --------------------------------------------------------------------
async function viewShop() {
  const shop = await api("/api/shop");
  const cell = (o) => {
    const price = o.price_eon + " 💎" + (o.discount_pct ? ` <span style="color:#7ee08a">−${o.discount_pct}%</span>` : "");
    return `<div class="slot" style="aspect-ratio:auto;padding:10px 4px;flex-direction:column;gap:4px"
      onclick="openOffer('${o.code}')">
      <div style="font-size:26px">${o.icon ? `<img src="${o.icon}" style="width:40px;height:40px;object-fit:contain">` : "🎁"}</div>
      <div style="font-size:11px;text-align:center">${o.title}</div>
      <div style="font-size:11px;color:#9fb4ff">${price}</div></div>`;
  };
  const section = (id, title) => {
    const list = shop.offers.filter(o => o.section === id);
    return list.length ? card(title, `<div class="grid" style="grid-template-columns:repeat(3,1fr)">${list.map(cell).join("")}</div>`) : "";
  };
  const eonCell = `<div class="slot" style="aspect-ratio:auto;padding:10px 4px;flex-direction:column;gap:4px"
      onclick="openEonPurchase()">
      <div style="font-size:26px">💎</div>
      <div style="font-size:11px;text-align:center">Эоны (1 Эон = ${shop.eon_rate} ₽)</div>
      <div style="font-size:11px;color:#9fb4ff">любое количество</div></div>`;
  window._shop = shop;
  return card("💎 Эоны и подписка",
      `<div class="grid" style="grid-template-columns:repeat(3,1fr)">${eonCell}${shop.offers.filter(o => o.section === "subs").map(cell).join("")}</div>
       <div class="note">Баланс: ${shop.eon_balance} 💎</div>`)
    + section("packs", "📦 Наборы предметов")
    + section("upgrades", "⬆️ Улучшения")
    + section("titles", "🎖 Титулы")
    + shipsSection(shop)
    + `<div class="note">Эоны ↔ Кванты также обмениваются на внутреннем аукционе.</div>`;
}
function openOffer(code) {
  const o = (window._shop.offers || []).find(x => x.code === code);
  if (!o) return;
  const balance = window._shop.eon_balance || 0;
  const missing = Math.max(0, o.price_eon - balance);
  let actions;
  if (missing > 0) {
    // не хватает Эонов — предлагаем докупить за рубли (ТЗ)
    actions = `<div class="note">Не хватает ${missing} 💎 (у вас ${balance}).</div>
      <button class="btn" onclick="openEonPurchase(${missing})">Докупить ${missing} Эонов за ${missing * window._shop.eon_rate} ₽</button>`;
  } else {
    actions = `<button class="btn" onclick="act('buy ${o.code}')">Купить за ${o.price_eon} 💎</button>`;
  }
  const desc = o.kind === "subscription"
    ? "Подписка: расширенный инвентарь и дополнительный слот крафта." + (o.discount_pct ? ` Выгода при покупке на месяц: −${o.discount_pct}%.` : "")
    : o.kind === "upgrade" ? "Постоянное улучшение корабля. Действует сразу и навсегда."
    : o.kind === "title" ? "Эпический титул: навсегда ваш, без бонусов — чистый статус. Надевается в «Статистике → Титул» и виден в PvP."
    : (o.contents && o.contents.length
        ? "Состав набора:<br>" + o.contents.map(c => "• " + c.name + " ×" + c.qty).join("<br>") + "<br>Выдаётся сразу после покупки."
        : "Набор предметов: выдаётся сразу после покупки.");
  $c().innerHTML = `<button class="back" onclick="render()">← Назад</button>` + toast()
    + `<div class="card"><div class="bigicon">${o.icon ? `<img src="${o.icon}" style="width:96px;height:96px;object-fit:contain">` : "🎁"}</div>
       <div class="iname">${o.title}</div>
       <div class="rarity" style="color:#9fb4ff">${o.price_eon} 💎</div>
       <div class="desc">${desc}</div></div>`
    + card("Действия", actions);
}
function shipsSection(shop) {
  if (!shop.ships || !shop.ships.length) return "";
  const cells = shop.ships.map(sh => {
    const price = sh.price_quant ? sh.price_quant + " 🪙" : sh.price_eon + " 💎";
    const lock = sh.owned ? " · ваш" : (sh.locked ? " 🔒" : "");
    return `<div class="slot" style="aspect-ratio:auto;padding:10px 4px;flex-direction:column;gap:4px"
      onclick="openShip('${sh.code}')">
      <div style="font-size:26px">${sh.icon ? `<img src="${sh.icon}" style="width:40px;height:40px;object-fit:contain">` : "🚀"}</div>
      <div style="font-size:11px;text-align:center">${sh.name}${lock}</div>
      <div style="font-size:11px;color:#9fb4ff">${price}</div></div>`;
  }).join("");
  return card("🚀 Корабли фракций",
    `<div class="grid" style="grid-template-columns:repeat(3,1fr)">${cells}</div>
     <div class="note">Классы корпуса покупаются за кванты без гейта репутации. Прокачка систем — в разделе «Оснащение».</div>`);
}
function openShip(code) {
  const sh = (window._shop.ships || []).find(x => x.code === code);
  if (!sh) return;
  const st = sh.stats;
  const stat = (label, v) => v ? row(label, v) : "";
  const statsHtml = row("Прочность", st.max_hull) + row("Топливо", st.fuel_capacity) +
    row("Мощь", st.attack) + stat("Точность", st.accuracy) + stat("Уклонение", st.evasion) +
    stat("Крит", st.crit_chance ? st.crit_chance + "%" : 0) + row("Слотов модулей", st.module_slots);
  const price = sh.price_quant ? sh.price_quant + " 🪙" : sh.price_eon + " 💎";
  let actions;
  if (sh.owned) {
    actions = `<div class="note">Этот корабль у вас.</div>`;
  } else if (sh.locked) {
    actions = `<div class="note">🔒 Нужна репутация «${sh.min_reputation_stage}» с фракцией «${sh.faction}»
      (${sh.min_reputation}), у вас: ${sh.my_reputation}.</div>`;
  } else {
    actions = `<button class="btn" onclick="buyShip('${sh.code}')">Купить за ${price}</button>
      <div class="note">Текущий корабль будет заменён. Модули и их прокачка сохранятся.</div>`;
  }
  $c().innerHTML = `<button class="back" onclick="render()">← Назад</button>` + toast()
    + `<div class="card"><div class="bigicon">${sh.icon ? `<img src="${sh.icon}" style="width:96px;height:96px;object-fit:contain">` : "🚀"}</div>
       <div class="iname">${sh.name}</div>
       <div class="rarity" style="color:#9fb4ff">${sh.faction}</div>
       <div class="desc">${sh.description || ""}</div></div>`
    + card("Характеристики", statsHtml)
    + card("Действия", actions);
}
async function buyShip(code) {
  try {
    const r = await api("/api/shop/buy-ship", { method: "POST", body: JSON.stringify({ code }) });
    TOAST = r.message;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;
  render();
}
function openEonPurchase(prefill) {
  const rate = (window._shop && window._shop.eon_rate) || 1;
  const amount = prefill || 100;
  $c().innerHTML = `<button class="back" onclick="render()">← Назад</button>` + toast()
    + card("💎 Покупка Эонов",
      `<div class="formrow"><span class="lbl">Количество Эонов</span>
         <input id="eonAmount" type="number" min="1" max="100000" step="1" value="${amount}" style="flex:1"
           oninput="document.getElementById('eonCost').textContent = (Number(this.value)||0) * ${rate}"></div>
       <div class="note">К оплате: <b><span id="eonCost">${amount * rate}</span> ₽</b> (1 Эон = ${rate} ₽).
         Эоны начисляются автоматически после оплаты.</div>
       <button class="btn" onclick="buyEons()">Перейти к оплате</button>`);
}
async function buyEons() {
  const eons = Number(document.getElementById("eonAmount").value) || 0;
  if (eons < 1) { TOAST = "Введите количество Эонов"; render(); return; }
  try {
    await api("/api/payments/eons", { method: "POST", body: JSON.stringify({ eons }) });
    // заказ создан; ссылка на оплату ушла в игровой чат — закрываем мини-апп (ТЗ)
    TOAST = "Ссылка на оплату отправлена в чат";
    if (typeof vkBridge !== "undefined") {
      try { await vkBridge.send("VKWebAppClose", { status: "success" }); } catch (e) {}
    }
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;
  render();
}

// --- Журнал ----------------------------------------------------------------------
async function questAccept(code) {
  try {
    const r = await api("/api/quests/accept", { method: "POST", body: JSON.stringify({ code }) });
    TOAST = `Задание принято: ${r.name}`;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;
  render();
}
async function viewJournal() {
  const j = await api("/api/journal");
  const quests = j.quests.length
    ? j.quests.map(q => `<div class="quest">
        <div class="qn">${q.name}${
          q.status === "available"
            ? (j.in_hq
              ? ` <button class="btn sm" onclick="questAccept('${q.code}')">Принять</button>`
              : '<div style="margin-top:4px"><button class="btn sm" onclick="act(\'hall hq\')">🏛 В Штаб, чтобы принять</button></div>')
            : ""}</div>
        <div class="qd">${q.description}</div>
        ${q.progress ? `<div class="qp">${q.progress}</div>` : ""}
        ${q.reward ? `<div class="qp" style="color:#c4b5fd">${q.reward}</div>` : ""}</div>`).join("")
    : `<div class="note">Заданий нет.</div>`;
  const dailies = (j.dailies && j.dailies.length)
    ? j.dailies.map(d => `<div class="quest">
        <div class="qn">${d.done ? "✅" : "📅"} ${d.name}</div>
        <div class="qp">${d.progress}/${d.count} · награда ${d.reward_quant} 🪙</div></div>`).join("")
    : `<div class="note">Ежедневных заданий нет.</div>`;
  const ach = j.achievements.length
    ? j.achievements.map(a => `<div class="quest"><div class="qn">🏅 ${a.name}</div>
        <div class="qd">${a.description || ""}</div></div>`).join("")
    : `<div class="note">Достижений пока нет — они появятся за подвиги в игре.</div>`;
  const rep = j.reputation.length
    ? j.reputation.map(r => row(r.faction, (r.value > 0 ? "+" : "") + r.value + " · " + r.stage)).join("")
    : `<div class="note">Репутация не заработана.</div>`;
  const rel = (j.faction_relations && j.faction_relations.length)
    ? j.faction_relations.map(r => row(r.faction, (r.value > 0 ? "+" : "") + r.value + " · " + r.stage)).join("")
    : `<div class="note">Нет данных.</div>`;
  const weekly = (j.weekly && j.weekly.goals && j.weekly.goals.length)
    ? card("🧭 Разведка недели", j.weekly.goals.map(g => `<div class="quest">
        <div class="qn">${g.done ? "✅" : "🧭"} ${g.text}</div>
        <div class="qp">${g.progress}/${g.count}</div></div>`).join("")
      + `<div class="note" style="margin-top:6px">Вехи наград (кванты / ядра / Эоны): ${[1, 2, 3].map(n => (j.weekly.claimed || []).includes(n) ? "✅" : "⬜").join(" ")}</div>`)
    : "";
  return card("📅 Ежедневные задания", dailies)
    + weekly
    + card("📜 Задания", quests)
    + card("🏅 Достижения", ach)
    + card("⭐ Репутация", rep)
    + card("🤝 Отношения «" + (j.own_faction || "?") + "» с фракциями", rel);
}

// --- Война: неделя фронта (0100) ----------------------------------------------------
async function viewWar() {
  const w = await api("/api/front_war");
  if (!w.active) {
    return card("⚔️ Война фракций", `<div class="note">${w.summary}</div>`);
  }
  const scoreA = w.scores && w.scores.length ? w.scores[0] : 0;
  const scoreB = w.scores && w.scores.length > 1 ? w.scores[1] : 0;
  let body = row("Неделя", w.week)
    + row("Стадия", w.stage_name)
    + row("Ваша пара", (w.my_side || []).join(" + "))
    + row("Противник", (w.enemy_side || []).join(" + "))
    + row("Счёт сторон", scoreA + " : " + scoreB)
    + row("Ваш вклад за неделю", w.my_week_points + " очков")
    + row("Сегодня (сырое/в зачёт)", w.today_raw + " / " + w.today_points)
    + row("До дневной планки", w.daily_left > 0 ? w.daily_left + " сырых очков" : "закрыта 🎖");
  const supplies = w.supplies && w.supplies.length
    ? w.supplies.map(s =>
        `<button class="btn" onclick="warDeliver('${s.code}')">Сдать: ${s.name} ×${s.qty}</button>`).join("")
        + `<button class="btn ghost" onclick="warDeliver('all')">Сдать всё</button>`
    : `<div class="note">Припасов фронта нет — скрафтите «Пищевой концентрат», «Кассету боезапаса» или «Топливную кассету» в разделе «Крафт» (заказ занимает время).</div>`;
  body += `<div class="note">Сдача припасов идёт в зачёт вашей пары (очки после дневного потолка), кванты — мгновенно:</div>` + supplies;
  return card("⚔️ Война фракций — фронт недели", body);
}
async function warDeliver(code) {
  try {
    const r = await api("/api/front_war/deliver", { method: "POST", body: JSON.stringify({ code }) });
    TOAST = "Сдано: +" + r.points + " очков фронта, +" + r.quants + " квантов.";
    ME = null;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  render();
}

// --- Босс ---------------------------------------------------------------------------
let BOSS_CHAT_URL = null;
async function viewBoss() {
  const b = await api("/api/boss");
  if (b.calm) {
    const c = b.calm;
    const top = (c.top || []).map(([n, d]) => row(n, d.toLocaleString())).join("");
    return card("🕊 Сейчас спокойно", `<div class="note">Битва с боссом сейчас не идёт. Новый босс — в среду.</div>`
      + (c.has_last ? row("Последняя битва", c.defeated ? "🏆 Победа фракции" : "💀 Босс ушёл") + top : ""));
  }
  const pct = Math.round(100 * b.hp_left / Math.max(1, b.hp_total));
  const hoursLeft = Math.max(0, Math.round((new Date(b.ends_at) - Date.now()) / 3600000));
  const lv = {};
  for (const s of (b.systems || [])) lv[s.code] = s.level;
  let html = card("👹 Босс недели",
    row("Флотилия", "«" + b.neutral + "»")
    + `<div class="pbar"><div class="pfill hp" style="width:${pct}%"></div></div>`
    + `<div class="qp" style="margin:4px 0 2px">Прочность: ${b.hp_left.toLocaleString()} / ${b.hp_total.toLocaleString()} (${pct}%) · ~${hoursLeft} ч</div>`
    + row("⚡ Энергия", `${b.energy} / ${b.energy_max}` + (b.energy < b.energy_max && b.next_energy_in ? ` · +1 через ~${Math.max(1, Math.round(b.next_energy_in / 60))} мин` : ""))
    + row("Ваш урон", b.my_damage.toLocaleString() + " (" + b.my_hits + " атак)")
    + row("Ваш вклад", b.my_contrib.toLocaleString() + " очков")
    + `<div class="note" style="margin-top:8px">Ослабление флота: HP −${lv.siege || 0}% · урон −${lv.dome || 0}% · наш урон +${lv.targeting || 0}% · ⚡ +${lv.reactors || 0}</div>`);
  html += b.energy > 0
    ? `<button class="btn" onclick="bossAttack()">⚔ В сражение (−1⚡)</button>`
    : `<div class="note" style="margin-top:8px">⚡ Энергия восстанавливается. Можно внести вклад ресурсами ниже.</div>`;
  if (b.chat_url) {
    html += `<a class="btn ghost" href="${b.chat_url}" target="_blank" style="display:block;text-align:center;text-decoration:none;margin-top:8px">💬 Перейти к бою в чат бота</a>`;
  }
  let contrib = `<div class="note">Вкладывайте ресурсы в объекты фракции: каждый уровень ослабляет флотилию для всех. Следующий уровень дороже.</div>`;
  const reqNames = { siege: "Металлолом", dome: "Компоненты", targeting: "Ресурсы (обычные, редкие)", reactors: "Ресурсы (обычные, редкие)" };
  const icons = { siege: "🏗", dome: "🛡", targeting: "🎯", reactors: "⚡" };
  for (const s of (b.systems || [])) {
    const avail = (b.systems_avail || {})[s.code] || 0;
    let btns = "";
    if (avail > 0) {
      if (avail >= 10) btns += `<button class="btn sm" onclick="bossContrib('${s.code}', 10)">10</button>`;
      if (avail >= 50) btns += `<button class="btn sm" onclick="bossContrib('${s.code}', 50)">50</button>`;
      btns += `<button class="btn sm" onclick="bossContrib('${s.code}', ${avail})">Всё (${avail})</button>`;
    }
    contrib += `<div class="box">
      <div class="boxhead"><span>${icons[s.code] || "🏗"} ${s.name}</span><span class="qp">ур. ${s.level}</span></div>
      <div class="note">${s.desc} · валюта: ${reqNames[s.code] || "ресурсы"}</div>
      <div class="pbar" style="height:5px"><div class="pfill" style="width:${s.pct || 0}%"></div></div>
      <div class="qp" style="margin-top:3px">до след. уровня: ${s.remaining} очк. · у вас подходит: ${avail}</div>
      ${btns || '<div class="note" style="margin-top:4px">Нет подходящих ресурсов в инвентаре</div>'}
    </div>`;
  }
  html += card("🏗 Ослабление флота — вклад", contrib);
  return html;
}

async function bossAttack() {
  try {
    const r = await api("/api/events/boss/attack", { method: "POST", body: "{}" });
    BOSS_CHAT_URL = r.chat_url || null;
    TOAST = r.message;
    ME = null;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  render();
}
async function bossContrib(code, qty) {
  try {
    const r = await api("/api/events/boss/contribute", { method: "POST", body: JSON.stringify({ system: code, qty }) });
    TOAST = r.message;
    ME = null;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  render();
}

async function viewThreat() {
  const t = await api("/api/threat");
  if (!t.active) {
    const c = t.calm || {};
    return card("☄️ Космоугроза", `<div class="note">🕊 Сейчас спокойно — угрозы нет. Приходит раз в неделю в случайный день четверга–субботы.</div>`
      + (c.has_last ? row("Последняя угроза", c.type_name + (c.defeated ? " — уничтожена" : " — не отбита")) : ""));
  }
  const pct = Math.round(100 * t.hp_left / Math.max(1, t.hp_total));
  const bar = "■".repeat(Math.floor(pct / 10)) + "□".repeat(10 - Math.floor(pct / 10));
  const names = t.action_names || {};
  const btn = (kind) => `<button class="btn ${t.current_kind === kind ? "" : "ghost"}" onclick="threatAct('${kind}')">${t.current_kind === kind ? "✅ " : ""}${names[kind] || kind}</button>`;
  let body = row(t.type.name, t.type.desc)
    + row("Прочность", t.hp_left.toLocaleString() + " / " + t.hp_total.toLocaleString())
    + `<div class="qp">${bar} ${pct}%</div>`
    + row("Корпус флотилии", t.hull_left.toLocaleString() + " / " + t.hull_total.toLocaleString())
    + row("До конца сессии", Math.round(t.session_left / 60) + " мин")
    + row("Ваш вклад", t.my_points.toLocaleString());
  body += `<div class="note">Действие на эту сессию (повтор меняет выбор):</div>`
    + btn("attack") + btn("power") + btn("heal") + btn("item");
  return card("☄️ Космоугроза", body);
}
async function threatAct(kind) {
  try {
    const r = await api("/api/events/threat/action", { method: "POST", body: JSON.stringify({ kind }) });
    TOAST = r.message;
    ME = null;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  render();
}

function goEventTab(id) { EVENT_TAB = id; render(); }


// --- Лор ---------------------------------------------------------------------------
const LORE_HTML = `
<div class="lore">
<h3>Галактика сегодня</h3>
<p>742-й год Новой эры. Четыре великие фракции контролируют большую часть известных
звёздных систем. Мир держится на хрупком равновесии: временные союзы, торговые
соглашения и дипломатия — и постоянная гонка за ресурсами и древними технологиями.
Между державами тянутся независимые колонии и нейтральные силы: пиратские кланы,
жаждущие наживы торговые дома Тёмного картеля, фанатики Красного синдиката,
отшельники Гелиоса и загадочные Хранители Завесы — с ними зависят ваша репутация
и торговля.</p>

<h3>Четыре державы</h3>
<p><b>Астрийский Конкордат</b> — порядок и экспансия. Наследник Первой Империи:
единая власть, мощнейший флот, дисциплина. Считает, что только объединение под
одним законом спасёт галактику от хаоса.</p>
<p><b>Вольная Лига</b> — свобода и торговля. Союз независимых миров и корпораций.
Не признаёт никакой центральной власти и контролирует главные торговые маршруты.</p>
<p><b>Пепельный Предел</b> — выживание и сила. Пиратские кланы, изгнанники и брошенные
колонии. Непредсказуемая тактика, абордажи и корабли, переделанные из гражданских судов.</p>
<p><b>Синод Эонов</b> — знания и эволюция. Древняя научная цивилизация с технологиями,
недоступными остальным. Знает о галактике больше, чем говорит.</p>

<h3>История в кратком изложении</h3>
<p><b>I. Эпоха первых звёзд.</b> Цивилизации жили изолированно — пока не была открыта
технология межзвёздных переходов. Началось Великое Расширение: первые контакты,
торговые маршруты, колонии — и первые войны за богатые миры.</p>
<p><b>II. Эпоха Единства.</b> Постоянные войны породили Первую Галактическую Империю:
сотни планет под одним знаменем, единые законы, общая валюта. Торговля цвела — но
цена была подчинение.</p>
<p><b>III. Великий раскол.</b> Восстание колоний, поддержанное корпорациями и наёмными
армиями, переросло в десятилетия гражданской войны. Империя пала. На её руинах
встали Конкордат, Лига, Предел и Синод — и ни одна сила не смогла победить окончательно.</p>
<p><b>IV. Тайна древних.</b> Исследователи Синода нашли следы цивилизации, предшествовавшей
всем известным видам. Среди руин — энергетические кристаллы, названные <b>Эонами</b>:
до сих пор самая ценная валюта галактики. А в глубинах звёзд — древняя система,
<b>Сердце Галактики</b>, способная управлять энергией целых систем. Последнее
послание её создателей было предупреждением: «Не пробуждайте Сердце, пока не поймёте,
почему оно было остановлено».</p>
<p><b>V. Новая эра конфликтов.</b> Тайна просочилась. Каждая держава увидела в Сердце
своё будущее — и никто не отступил. Началась гонка за территориями, ресурсами и
артефактами. Торговые маршруты стали линиями фронта. Именно в этой галактике
и начинается ваш путь капитана: от одинокого разведчика — до легенды, о которой
будут спорить все четыре фракции.</p>
</div>`;
function viewLore() {
  return card("🌌 История галактики", LORE_HTML);
}

// --- Справка -----------------------------------------------------------------------
const HELP_HTML = `
<div class="lore">
<h3>Как играть (ритуал дня)</h3>
<p><b>Основной ритм.</b> Заходить часто, но недолго: босс (энергия восстанавливается),
припасы и крафт корабля, сюжет, подработки — и фоновая экспедиция, если есть время.
Экспедиция больше не обязательна весь день — это режим фарма и хорошего времяпрепровождения.</p>

<h3>Валюты</h3>
<p><b>Кванты 🪙</b> — основная валюта (бои, события, босс, торговцы): на них заправка,
корпуса кораблей в магазине, покупки на аукционе и обмен на Эоны.</p>
<p><b>Эоны 💎</b> — премиум-валюта (1 Эон = 1 рубль при покупке; на рынке курс свободный):
подписка, перки, эпические титулы, ускорения. Покупаются и на рынке Эонов за кванты.</p>
<p><b>Модульные ядра 🔧</b> — валюта прокачки: улучшение модулей, прокачка систем
корабля. Падают с врагов, даются за босса, стройку и угрозу.</p>

<h3>Корабль и модули</h3>
<p><b>Классы корпуса.</b> Разведчик (стартовый) → Корвет → Фрегат → Линейный крейсер.
Покупка корпуса в магазине (кванты) сохраняет модули и прокачку систем.</p>
<p><b>4 системы прокачки</b> (в «Оснащении», крафт по времени: ядра + ресурсы):
Орудия, Бронирование, Двигатель, Навигация. Первый уровень открыт сразу,
следующие — за репутацию со СВОЕЙ фракцией (набирается заданиями и вкладом).
Прокачка меняет облик корабля по тирам. Ускорение — за Эоны.</p>
<p><b>Модули</b> — пассивные (характеристики) и активные (способности в бою).
Установка и прокачка ядрами — в «Оснащении» мастерской (мини-апп).</p>
<p><b>Поломки 🛠️</b> — ограничивают потолок ремонта «Залатать» (макс −5% за поломку).
Снимаются ремкомплектами (один комплект чинит несколько поломок): крафт, магазин
или подработка в Штабе. В выпавший из боёв лут ремкомплекты не попадают.
Летать слегка поломанным — нормальная стратегия экономии.</p>

<h3>👹 Босс нейтральной фракции (Операции → Босс)</h3>
<p>Появляется <b>каждую среду</b> — бить можно <b>до вторника</b>. Это флотилия
нейтральной фракции, с которой у вашей фракции наихудшие отношения (ваша репутация
у нейтральных фракций копится в общую копилку отношений).</p>
<p><b>В сражение</b> — 1⚡ энергии. Запас 3⚡ (растёт от объекта «Реакторы»),
1⚡ восстанавливается за 3 часа. Бой реальный, лимит 10 раундов — чем дольше
продержитесь и чем больше урона внесёте, тем больше квантов за попытку.</p>
<p><b>Вклад</b> — ослабление флота ресурсами: Осадные сооружения (металлолом, −HP),
Щитовой купол (компоненты, −урон босса), Сеть наведения (ресурсы, +ваш урон),
Реакторы зарядки (ресурсы, +энергия всех). Уровни дорожают в геометрической прогрессии.</p>
<p><b>Награды за победу</b> — две таблицы топа (по урону и по вкладу): модульные ядра
(база от вклада с понижающимся коэффициентом) + бонус топ-3/10/25 и редкие ресурсы.</p>

<h3>☄️ Космоугроза (Операции → Космоугроза)</h3>
<p>Раз в неделю в случайный день <b>четверга–субботы</b> фракция отражает атаку
органического войска (до 4 дней битвы). Все игроки действуют как одна флотилия.</p>
<p>Битва идёт <b>сессиями по 30 минут</b>: выберите одно действие на сессию
(повтор заменяет): Атака, Способность модуля (×1.5, нужен активный модуль со способностью),
Нано-боты (лечат корпус флотилии — тратит нано-патч) или Боевой стим (×1.5 — тратит расходник).
В конце сессии всё суммируется.</p>
<p>Типы: Бронированный (−50% урона), Регенерирующий (восстанавливает HP), Паразит
(поглощает урон). Фазы 70/40/15% повышают агрессию. Не отбита — дебафы фракции:
кванты ×0.75 и ремонт дороже. Участие — кванты за сессии дня, победа — топ активности.</p>

<h3>Прочие операции и сюжет</h3>
<p><b>Стройка станции</b> — смена на время (до 12 ч); во время смены доступна только
отмена (часы засчитаются пропорционально). При достройке все получают ядра и награды по вкладу.</p>
<p><b>Арена</b> — в «Операциях»; <b>Рейтинг капитанов</b> — в «Штабе». Сезонные PvP-рейтинги,
охота за меткой топ-N.</p>
<p><b>Мутатор недели</b> — меняет правила мира каждый понедельник.</p>
<p><b>Разведка недели</b> — 3 цели недели: прогресс и вехи видны в «Журнале» мини-аппа и команде «Задания» в чате.</p>
<p><b>Задания и ежедневки</b> — первое обучающее задание принято сразу; следующее в цепочке становится доступным и принимается в Штабе (в мини-аппе — «Журнал», кнопка «Принять»). Награда указана в карточке каждого задания. 4 ежедневных задания обновляются каждый день: прогресс идёт с первого действия, без необходимости открывать список, кванты начисляются сразу.</p>
<p><b>Чёрный ящик</b> — редкая находка: вскрывается бесплатно в пятницу (или за Эоны раньше).</p>

<h3>Торговцы, рынок, репутация</h3>
<p><b>Скупщик реликвий</b> — нейтральный торговец: выкупает осколки реликвий или ваши
крафтовые <b>торговые товары</b> (рационы, болванки, энергоячейки) по цене рынка за 7 дней
+ наценка. Торговля товарами — способ заработать крафтом.</p>
<p><b>Репутация ⭐</b> — важна вдвойне: репутация со своей фракцией открывает уровни систем корабля (со 2-го), репутация у торговцев — их товары; а взаимодействия фракций влияют на выбор босса недели.
Поддержка в событиях дипломатии меняет и личную, и общую копилку.</p>
<p><b>Аукцион и обмен</b> — торговля между игроками за кванты; кванты ↔ Эоны через рынок Эонов.</p>
<p><b>Чат фракции 💬</b> — команда «чат» в боте (кнопка в Штабе): приватный чат только
вашей фракции. Бот проверяет состав и исключает чужаков.</p>

<h3>Перки, подписка, титулы</h3>
<p><b>Перки</b> (магазин в мини-аппе, вкладка «Перки») — пассивные эффекты навсегда за Эоны,
прокачиваются с ростом цены (оптимизатор производства, сборщик, резервист и другие).</p>
<p><b>Подписка</b> — бонусы инвентаря/крафта/заправки. Реферальная программа: 7 дней
подписки вам и другу. Промокоды и титулы — за достижения и в магазине (применяются в «Общей информации»).</p>
</div>`;
function viewHelp() {
  return card("❓ Справка", HELP_HTML);
}

// --- Статистика -------------------------------------------------------------------


// --- роутер ----------------------------------------------------------------------
async function render() {
  renderNav();
  try {
    let html = toast();
    if (SECTION === "ship") {
      html += `<div class="subtabs">` + SHIP_TABS.map(([id, label]) =>
        `<button class="${SHIP_TAB === id ? "active" : ""}" onclick="goShipTab('${id}')">${label}</button>`).join("") + `</div>`;
      html += SHIP_TAB === "info" ? await viewShipInfo()
        : SHIP_TAB === "inv" ? await viewInventory()
        : SHIP_TAB === "waiting" ? await viewWaiting() : await viewEquipment();
    } else if (SECTION === "craft") html += await viewCraft();
    else if (SECTION === "shop") {
      html += `<div class="subtabs">` + [["offers", "Витрина"], ["perks", "Перки"]].map(([id, label]) =>
        `<button class="${SHOP_TAB === id ? "active" : ""}" onclick="goShopTab('${id}')">${label}</button>`).join("") + `</div>`;
      html += SHOP_TAB === "perks" ? await viewShopPerks() : await viewShop();
    }
    else if (SECTION === "events") {
      html += `<div class="subtabs">` + EVENT_TABS.map(([id, label]) =>
        `<button class="${EVENT_TAB === id ? "active" : ""}" onclick="goEventTab('${id}')">${label}</button>`).join("") + `</div>`;
      html += EVENT_TAB === "boss" ? await viewBoss()
        : EVENT_TAB === "threat" ? await viewThreat()
        : await viewWar();
    }
    else if (SECTION === "help") {
      html += `<div class="subtabs">` + HELP_TABS.map(([id, label]) =>
        `<button class="${HELP_TAB === id ? "active" : ""}" onclick="goHelpTab('${id}')">${label}</button>`).join("") + `</div>`;
      html += HELP_TAB === "lore" ? viewLore() : viewHelp();
    }
    else if (SECTION === "journal") html += await viewJournal();
    else if (SECTION === "exchange") html += await viewExchange();
    else { SECTION = "ship"; html += await viewShipInfo(); }
    $c().innerHTML = html;
  } catch (e) {
    $c().innerHTML = card("Ошибка", `<div class="err">${e.message}</div>
      <button class="btn ghost" onclick="render()">Обновить</button>`);
  }
}
render();


async function rushShip() {
  try {
    const r = await api("/api/ship/systems/rush", { method: "POST", body: "{}" });
    TOAST = r.message;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;
  render();
}
async function upgradeShip(stat) {
  try {
    const r = await api("/api/ship/systems/upgrade", { method: "POST", body: JSON.stringify({ track: stat }) });
    TOAST = r.message;
  } catch (e) { TOAST = "Ошибка: " + e.message; }
  ME = null;
  render();
}

</script>
</body>
</html>"""


@router.get("/app", response_class=HTMLResponse)
async def miniapp_page() -> HTMLResponse:
    # no-store: вебвью VK агрессивно кэширует HTML — иначе игроки не видят обновлений
    return HTMLResponse(PAGE, headers={"Cache-Control": "no-store, must-revalidate"})

