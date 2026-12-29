"""Проверка фронтенда мини-аппа на ВЫЧИСЛЕННОЙ строке PAGE (не на исходнике .py)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from adapters.http.miniapp_page import PAGE


@pytest.mark.skipif(shutil.which("node") is None, reason="node не установлен")
def test_miniapp_inline_scripts_syntax_and_render_smoke(tmp_path):
    blocks = re.findall(r"<script[^>]*>([\s\S]*?)</script>", PAGE)
    assert blocks, "в PAGE не найдено <script>"
    for i, code in enumerate(blocks):
        if not code.strip():
            continue
        f = tmp_path / f"script_{i}.js"
        f.write_text(code, encoding="utf-8")
        res = subprocess.run(["node", "--check", str(f)], capture_output=True, text=True)
        assert res.returncode == 0, f"синтаксическая ошибка в скрипте #{i}: {res.stderr}"

    main_js = max(blocks, key=len)
    boss_payload = {
        "cycle": "2026-W53", "status": "active", "neutral": "Пираты", "faction": "Лига",
        "hp_left": 8000, "hp_total": 10000,
        "ends_at": "2099-01-01T00:00:00+00:00",
        "energy": 2, "energy_max": 4, "next_energy_in": 1800,
        "my_damage": 1234, "my_contrib": 50, "my_hits": 5,
        "my_contrib_points": 0, "chat_url": "https://vk.me/club1",
        "systems": [
            {"code": "siege", "name": "Осадные сооружения", "desc": "−1% прочности босса за уровень",
             "level": 1, "points": 60, "next_cost": 70, "remaining": 10, "pct": 33},
        ],
        "systems_avail": {"siege": 25},
        "rounds": 10,
    }
    journal_payload = {
        "quests": [
            {"code": "q1", "name": "Тестовое", "description": "Описание", "status": "available",
             "progress": "", "reward": "🎁 Награда: 10 ядер"},
            {"code": "q2", "name": "Активное", "description": "Делать", "status": "active",
             "progress": "0/2", "reward": "🎁 Награда: 100 🪙"},
        ],
        "dailies": [], "achievements": [], "reputation": [], "faction_relations": [],
        "weekly": {"week": "2026-W01", "goals": [], "claimed": []},
        "in_hq": False, "own_faction": "Лига",
    }
    me_payload = {
        "name": "Капитан", "faction": "Лига", "created_at": "01.01.2026",
        "app_bg": "/icons/ui/app_bg.png", "eon": 5, "quant": 100, "luck": 2,
        "inventory_size": 20, "ship": None, "combat": None, "buffs": [],
    }
    routes = {
        "/api/me": me_payload,
        "/api/stats": {"battles_total": 1, "battles_won": 1, "expeditions_total": 1, "quests_completed": 0},
        "/api/titles": {"active": None, "display": "Капитан", "owned": [{"code": "t1", "name": "Титул"}]},
        "/api/ref": {
            "code": "B" * 32, "short_code": "BBBBBBBB", "link": "https://vk.com/app1#ref=BBB",
            "invites": 2, "max_invites": 20, "invited": False,
        },
        "/api/ref/claim": {"inviter": "Друг"},
        "/api/events/boss/contribute": {"message": "Вложено"},
        "/api/journal": journal_payload,
        "/api/boss": boss_payload,
        "/api/threat": {"active": False, "calm": {"has_last": False}},
        "/api/war": None,
    }

    harness = """
const API_DATA = __API_DATA__;
const calls = [];
global.location = { search: '?vk_app_id=54921050', hash: '', pathname: '/app' };
global.history = { replaceState(){} };
const elems = {};
function makeEl() { return { innerHTML: '', textContent: '', value: 'ABCDEF12', style: {}, select(){}, classList: { toggle(){}, add(){} } }; }
global.document = {
  getElementById(id) { return elems[id] || (elems[id] = makeEl()); },
  createElement() { return makeEl(); },
  body: { style: {}, appendChild(){}, removeChild(){} }
};
global.window = global;
global.navigator = { clipboard: { writeText: async () => {} } };
global.fetch = async (url, opts) => {
  calls.push(url);
  const key = url.split("?")[0];
  return { ok: true, json: async () => (key in API_DATA ? API_DATA[key] : {}) };
};

__MAIN_JS__

(async () => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const contentHtml = () => elems.content.innerHTML;
  const assertClean = (label, html) => {
    if (html.includes('class="err"')) throw new Error(label + " error card: " + html.slice(0, 300));
    if (html.includes("undefined")) throw new Error(label + " contains undefined: " + html.slice(0, 600));
    if (html.includes("NaN")) throw new Error(label + " contains NaN");
  };
  await sleep(1200);
  assertClean("initial info", contentHtml());
  if (!contentHtml().includes("Друзья: +7 дней")) throw new Error("ref card missing on info");

  ME = null;
  await refClaimManual();
  await sleep(200);
  assertClean("after refClaimManual", contentHtml());

  SECTION = "journal"; ME = null;
  await render(); await sleep(150);
  assertClean("journal !in_hq", contentHtml());
  if (!contentHtml().includes("В Штаб, чтобы принять")) throw new Error("journal HQ button missing");

  const jHq = JSON.parse(JSON.stringify(API_DATA["/api/journal"]));
  jHq.in_hq = true; API_DATA["/api/journal"] = jHq;
  await render(); await sleep(150);
  assertClean("journal in_hq", contentHtml());
  if (!contentHtml().includes("questAccept")) throw new Error("accept button missing in hq");

  SECTION = "events"; EVENT_TAB = "boss";
  await render(); await sleep(150);
  assertClean("boss active", contentHtml());
  if (!contentHtml().includes("btn sm")) throw new Error("compact boss buttons missing");

  await bossContrib("siege", 10);
  await sleep(100);
  API_DATA["/api/boss"] = { calm: { has_last: false } };
  await render(); await sleep(150);
  assertClean("boss calm", contentHtml());

  console.log("SMOKE_OK");
})().catch(e => { console.error(e.stack || e); process.exit(2); });
""".replace("__API_DATA__", json.dumps(routes, ensure_ascii=False)).replace("__MAIN_JS__", main_js)

    script_path = tmp_path / "smoke.js"
    script_path.write_text(harness, encoding="utf-8")
    res = subprocess.run(["node", str(script_path)], capture_output=True, text=True, timeout=30)
    assert res.returncode == 0, f"smoke failed: {res.stderr}\n{res.stdout}"
    assert "SMOKE_OK" in res.stdout


@pytest.mark.skipif(shutil.which("node") is None, reason="node не установлен")
def test_vkbridge_loaded_sync_before_main_and_sends_init_to_android(tmp_path):
    """Нативный мост грузится синхронно ДО основного скрипта и шлёт VKWebAppInit в AndroidBridge."""
    assert '<script src="/vendor/vkbridge.js" defer>' not in PAGE
    tag = '<script src="/vendor/vkbridge.js"></script>'
    assert tag in PAGE
    bridge_pos = PAGE.index(tag)
    main_marker = PAGE.index("const LP = location.search")
    assert bridge_pos < main_marker

    bridge_js = Path("assets/js/vkbridge.js").read_text(encoding="utf-8")
    blocks = re.findall(r"<script[^>]*>([\s\S]*?)</script>", PAGE)
    main_js = max(blocks, key=len)

    harness = """
const nativeMsgs = [];
global.window = global;
window.AndroidBridge = new Proxy({}, {
  get(target, prop) {
    if (prop in target) return target[prop];
    return function(arg) { nativeMsgs.push(prop + "(" + String(arg) + ")"); };
  }
});
global.location = { search: '?vk_app_id=54921050&vk_platform=mobile_android&vk_user_id=58984637', hash: '', pathname: '/app' };
global.history = { replaceState(){} };
const elems = {};
function makeEl() { return { innerHTML: '', textContent: '', value: '', style: {}, select(){}, classList: { toggle(){}, add(){} } }; }
global.document = {
  getElementById(id) { return elems[id] || (elems[id] = makeEl()); },
  createElement() { return makeEl(); },
  body: { style: {}, appendChild(){}, removeChild(){} }
};
global.navigator = {};
global.fetch = async (url) => ({ ok: false, json: async () => ({ detail: "stop after init" }) });
__BRIDGE_JS__

if (typeof window.vkBridge === "undefined") { console.error("vkBridge undefined after bridge script"); process.exit(3); }
__MAIN_JS__

setTimeout(() => {
  const joined = nativeMsgs.join(" | ");
  if (!joined.includes("VKWebAppInit")) {
    console.error("VKWebAppInit NOT sent to AndroidBridge! native msgs:", joined.slice(0, 500));
    process.exit(4);
  }
  console.log("HANDSHAKE_OK");
}, 800);
"""
    harness = harness.replace("__BRIDGE_JS__", bridge_js).replace("__MAIN_JS__", main_js)
    f = tmp_path / "handshake.js"
    f.write_text(harness, encoding="utf-8")
    res = subprocess.run(["node", str(f)], capture_output=True, text=True, timeout=20)
    assert res.returncode == 0, f"handshake test failed: {res.stderr}\n{res.stdout}"
    assert "HANDSHAKE_OK" in res.stdout
