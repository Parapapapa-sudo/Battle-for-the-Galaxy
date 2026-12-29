from pathlib import Path


def rep(path, old, new):
    p = Path(path)
    data = p.read_bytes()
    for eol in ("\r\n", "\n", "\r"):
        o = old.replace("\n", eol).encode("utf-8")
        if data.count(o) == 1:
            p.write_bytes(data.replace(o, new.replace("\n", eol).encode("utf-8")))
            print("OK", path, ascii(old[:35]))
            return
    raise RuntimeError(f"MISS {path}: {ascii(old[:90])}")


# ===================== 3. МИНИ-АПП: локальный vkBridge + защита =====================
P = "adapters/http/miniapp_page.py"

rep(P, '''<script src="https://unpkg.com/@vkontakte/vk-bridge/dist/browser.min.js"></script>''',
    '''<script src="/vendor/vkbridge.js" defer></script>''')

rep(P, '''@router.get("/fonts/{filename}")''',
    '''@router.get("/vendor/vkbridge.js")
async def vkbridge_js() -> FileResponse:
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


@router.get("/fonts/{filename}")''')

rep(P, '''<script>
const LP = location.search.replace(/^[?]/, "");''',
    '''<script>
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
const LP = location.search.replace(/^[?]/, "");''')

rep(P, '''.btn.sm { display: inline-block;''',
    '''.refinput { width: 100%; padding: 8px 10px; border-radius: 8px; background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.14); color: #e7ecf5; font-size: 12px; margin-top: 6px; }
.btn.sm { display: inline-block;''')

# ===================== 1. РЕФЕРАЛЬНАЯ СИСТЕМА =====================
# короткий 8-значный код + каноничный код хранения
rep("app/referral.py", '''def invite_code(character: Character) -> str:
    """Персональный код приглашения — полный hex id персонажа (обратим)."""
    return character.id.hex.upper()''',
    '''def invite_code(character: Character) -> str:
    """Персональный код приглашения — полный hex id персонажа (обратим)."""
    return character.id.hex.upper()


def short_code(character: Character) -> str:
    """Короткий код для ручного ввода (8 знаков hex)."""
    return invite_code(character)[:8]''')

rep("app/referral.py", '''    code = code.strip().upper()
    if code == invite_code(character):
        raise DomainError("self_ref", "Нельзя пригласить самого себя.")''',
    '''    code = "".join(str(code).upper().split())
    if len(code) not in (32,) and not (6 <= len(code) < 32):
        raise DomainError("bad_code", "Код приглашения — 8 знаков (из ссылки друга) или ссылка целиком.")''')

rep("app/referral.py", '''    # пригласивший: ищем персонажа по коду
    try:
        inviter_char_id = uuid.UUID(hex=code.lower())
    except ValueError:
        inviter_char_id = None
    inviter = (
        await session.get(Character, inviter_char_id)
        if inviter_char_id is not None
        else None
    )
    if inviter is None or inviter.account_id == character.account_id:''',
    '''    # пригласивший: ищем персонажа по полному или короткому hex-коду
    inviter = None
    if len(code) == 32:
        try:
            inviter_char_id = uuid.UUID(hex=code.lower())
        except ValueError:
            inviter_char_id = None
        inviter = (
            await session.get(Character, inviter_char_id)
            if inviter_char_id is not None
            else None
        )
    else:
        norm_id = sa.func.replace(sa.cast(Character.id, sa.String), "-", "")
        candidates = (
            await session.scalars(
                sa.select(Character).where(norm_id.like(code.lower() + "%")).limit(2)
            )
        ).all()
        if len(candidates) == 1:
            inviter = candidates[0]
        elif len(candidates) > 1:
            raise DomainError(
                "bad_code", "Код слишком короткий — откройте друга по ссылке приглашения."
            )
    if inviter is None or inviter.account_id == character.account_id:''')

rep("app/referral.py", '''    account.referral = {"invited_by": code, "rewarded": True}''',
    '''    account.referral = {"invited_by": canon_code, "rewarded": True}''')

rep("app/referral.py", '''    max_invites = int(await stores.get_param(session, "referral.max_invites", 20))
    if await _invites_count(session, code) >= max_invites:''',
    '''    canon_code = invite_code(inviter)
    max_invites = int(await stores.get_param(session, "referral.max_invites", 20))
    if await _invites_count(session, canon_code) >= max_invites:''')

rep("app/referral.py", '''async def status(session: AsyncSession, character: Character) -> dict[str, Any]:
    code = invite_code(character)
    account = await session.get(Account, character.account_id)
    return {
        "code": code,
        "link": await my_link(session, character),
        "invited": bool((account.referral or {}).get("rewarded")) if account else False,
        "invites": await _invites_count(session, code),
        "max_invites": int(await stores.get_param(session, "referral.max_invites", 20)),
    }''',
    '''async def status(session: AsyncSession, character: Character) -> dict[str, Any]:
    code = invite_code(character)
    account = await session.get(Account, character.account_id)
    invites = await _invites_count(session, code)
    return {
        "code": code,
        "short_code": short_code(character),
        "link": await my_link(session, character),
        "invited": bool((account.referral or {}).get("rewarded")) if account else False,
        "invites": invites,
        "max_invites": int(await stores.get_param(session, "referral.max_invites", 20)),
    }''')

rep("adapters/http/miniapp_api.py", '''    from app import referral as referral_mod

    result = await referral_mod.claim(session, character, str(body.get("code", "")))
    return {"inviter": result["inviter"]}''',
    '''    from app import referral as referral_mod
    from core.errors import DomainError

    try:
        result = await referral_mod.claim(session, character, str(body.get("code", "")))
    except DomainError as exc:
        raise HTTPException(status_code=400, detail=exc.message) from exc
    return {"inviter": result["inviter"]}''')

# авто-claim из location.hash И из vk_hash launch-параметра (VK переносит hash ссылки в vk_hash!)
rep(P, '''// рефералка: ссылка-приглашение vk.com/appXXX#ref=КОД — принимаем код автоматически
async function claimRefFromHash() {
  const m = (location.hash || "").match(/ref=([A-Za-z0-9]+)/);
  if (!m) return;
  try {
    const r = await api("/api/ref/claim", { method: "POST", body: JSON.stringify({ code: m[1] }) });
    TOAST = "🎁 Приглашение капитана " + r.inviter + " принято: 7 дней подписки!";
  } catch (e) {
    TOAST = "Рефералка: " + e.message;
  }
  history.replaceState(null, "", location.pathname + location.search);
}''',
    '''// рефералка: ссылка-приглашение vk.com/appXXX#ref=КОД — VK кладёт hash в параметр vk_hash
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
}''')

# карточка рефералки на «Общей информации» (сразу после выбора титула)
rep(P, '''  html += await titlePicker();  // выбор титула — под блоком «Капитан»''',
    '''  html += await titlePicker();  // выбор титула — под блоком «Капитан»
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
  } catch (e) {}''')

rep(P, '''// --- Корабль: инвентарь (слоты) -------------------------------------------------''',
    '''async function copyRefLink(link) {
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

// --- Корабль: инвентарь (слоты) -------------------------------------------------''')

# чат: кнопка «🎁 Друзья» в одной строке с «Заданиями» в Штабе + текст рефа
rep("app/keyboards.py", '''        fixed_rows: list[list[Any]] = [
            ["quests"],''', '''        fixed_rows: list[list[Any]] = [
            ["quests", ("ref", t("kb_ref", lang))],''')

rep("app/locale.py", '"kb_quests": "📜 Задания",',
    '"kb_ref": "🎁 Друзья", "kb_quests": "📜 Задания",')
rep("app/locale.py", '"kb_quests": "📜 Quests",',
    '"kb_ref": "🎁 Invite friends", "kb_quests": "📜 Quests",')

rep("app/handlers.py", '''    code = str(args.get("rest", "")).strip()
    if code:
        result = await referral_app.claim(session, character, code)
        return CommandResult(
            message=f"🎁 Приглашение принято! Капитан {result['inviter']} — ваша ссылка. Обе стороны получили 7 дней подписки."
        )
    data = await referral_app.status(session, character)
    lines = [
        "🎁 Реферальная программа: пригласите друга — оба получите 7 дней подписки.",
        f"Ваш код: {data['code']}",
    ]
    if data.get("link"):
        lines.append(f"Ссылка: {data['link']}")
    lines.append(f"Приглашено: {data['invites']}/{data['max_invites']}. Принять чужой код: «реф КОД».")''',
    '''    code = str(args.get("rest", "")).strip()
    if code:
        result = await referral_app.claim(session, character, code)
        return CommandResult(
            message=(
                f"🎁 Вы приняли приглашение капитана «{result['inviter']}»! "
                "Обоим начислено по 7 дней подписки (продлена, если уже активна)."
            )
        )
    data = await referral_app.status(session, character)
    lines = [
        "🎁 Реферальная программа: пригласите друга — вы оба получите по 7 дней подписки.",
        f"Ваш короткий код: {data['short_code']}",
    ]
    if data.get("link"):
        lines.append(f"Ссылка для друга: {data['link']}")
        lines.append("Друг открывает ссылку и заходит в мини-апп (или вводит код командой «реф КОД») до получения бонуса.")
    else:
        lines.append("Передайте другу ваш код: «реф " + data["short_code"] + "» в боте.")
    lines.append(
        f"Приглашено: {data['invites']}/{data['max_invites']} (лимит на одного пригласившего). "
        "Принять чужой код: «реф КОД»."
    )''')

# тест клавиатуры Штаба под первую строку из 2 кнопок
rep("tests/integration/test_keyboards.py", '    assert rows[0] == ["📜 Задания"]',
    '    assert rows[0] == ["📜 Задания", "🎁 Друзья"]')

# ===================== 2. ВОЙНА В ЧАТЕ: ДЕЙСТВИЯ И КНОПКИ =====================
rep("app/handlers.py", '''    rest = str(args.get("rest", "")).strip().lower()
    if rest:
        tokens = rest.split()
        if tokens[0] in ("припасы", "supply", "сдать"):
            if len(tokens) > 1:
                return await _war_deliver(session, character, tokens[1])
            return CommandResult(
                message=await front_war.supply_menu_text(session, character)
            )
    return CommandResult(message=await front_war.status_text(session, character))''',
    '''    rest = str(args.get("rest", "")).strip().lower()
    if rest:
        tokens = rest.split()
        if tokens[0] in ("припасы", "supply", "сдать"):
            if len(tokens) > 1:
                character.hall = "war_supply"
                await session.flush()
                return await _war_deliver(session, character, tokens[1])
            character.hall = "war_supply"
            character.hall_page = 0
            await session.flush()
            return CommandResult(
                message=await front_war.supply_menu_text(session, character),
                image_pack="port_ops",
            )
    character.hall = "war"
    character.hall_page = 0
    await session.flush()
    return CommandResult(
        message=await front_war.status_text(session, character),
        image_pack="port_ops",
    )''')

rep("app/handlers.py", '''    lines.extend(result["lines"])
    return CommandResult(message="\\n".join(lines))''',
    '''    lines.extend(result["lines"])
    lines.append("\\nОставшиеся припасы можно сдать кнопками ниже. Статус фронта — «война».")
    return CommandResult(message="\\n".join(lines), image_pack="port_ops")''')

rep("app/handlers.py", '''            message="Укажите припасы: сдать <war_ration|war_ammo|war_fuel|all>."''',
    '''            message="Укажите, что сдать: «сдать all» (всё) или откройте «война припасы» для выбора кнопками."''')

rep("app/keyboards.py", '''    if hall == "war":
        # ⚔️ Война — неделя фронта (0100): припасы / в основной зал.
        return vk_keyboard(
            [
                [("hall war_supply", t("kb_war_supply", lang))],
                [("hall main", t("kb_hall_main", lang))],
            ],
            lang,
        )
    if hall == "war_supply":
        # 📦 Сдача припасов: кнопка по каждому виду, который есть у игрока.
        from app import front_war

        _, inv_rows = await characters_app.list_inventory(session, character.id)
        supply_owned = {
            r.code: int(r.qty) for r in inv_rows
            if r.code in front_war.SUPPLY_ITEMS
        }
        supply_rows: list[list[Any]] = []
        for code in front_war.SUPPLY_ITEMS:
            qty = supply_owned.get(code, 0)
            if qty <= 0:
                continue
            name = await characters_app.item_name(session, code)
            supply_rows.append([(f"war supply {code}", f"{name} ×{qty}")])
        if supply_rows:
            supply_rows.append([("war supply all", t("kb_all", lang))])
        supply_rows.append([("hall war", t("kb_war_back", lang))])
        return vk_keyboard(supply_rows, lang)''',
    '''    if hall == "war":
        # ⚔️ Война — неделя фронта: припасы, PvP-арена, экспедиция (патрули), обновить.
        return vk_keyboard(
            [
                [("hall war_supply", t("kb_war_supply", lang)), ("hall war", t("kb_boss_refresh", lang))],
                [("arena", t("kb_arena", lang)), ("launch", t("kb_launch", lang))],
                [("hall main", t("kb_hall_main", lang))],
            ],
            lang,
        )
    if hall == "war_supply":
        # 📦 Сдача припасов: кнопка по каждому виду, который есть у игрока.
        from app import front_war

        _, inv_rows = await characters_app.list_inventory(session, character.id)
        supply_owned = {
            r.code: int(r.qty) for r in inv_rows
            if r.code in front_war.SUPPLY_ITEMS
        }
        supply_rows: list[list[Any]] = []
        for code in front_war.SUPPLY_ITEMS:
            qty = supply_owned.get(code, 0)
            if qty <= 0:
                continue
            name = await characters_app.item_name(session, code)
            supply_rows.append([(f"war supply {code}", f"{name} ×{qty}")])
        if supply_rows:
            supply_rows.append([("war supply all", t("kb_supply_all", lang))])
        else:
            supply_rows.append([("recipes", t("kb_recipes", lang))])
        supply_rows.append(
            [("hall war", t("kb_war_back", lang)), ("hall main", t("kb_hall_main", lang))]
        )
        return vk_keyboard(supply_rows, lang)''')

rep("app/locale.py", '"kb_war_supply": "📦 Припасы",',
    '"kb_war_supply": "📦 Сдать припасы", "kb_supply_all": "🎁 Сдать всё разом",')
rep("app/locale.py", '"kb_war_supply": "📦 Supplies",',
    '"kb_war_supply": "📦 Donate supplies", "kb_supply_all": "🎁 Donate all",')

rep("app/front_war.py", '''    code = code.strip().lower()
    if code in ("all", "всё", "все"):''',
    '''    code = code.strip().lower()
    code = {
        "1": "war_ration", "ration": "war_ration", "концентрат": "war_ration",
        "2": "war_ammo", "ammo": "war_ammo", "кассета": "war_ammo",
        "3": "war_fuel", "fuel": "war_fuel", "топливо": "war_fuel",
    }.get(code, code)
    if code in ("all", "всё", "все"):''')

rep("app/front_war.py", '''    lines.append("Сдача: «сдать <код|all>» или кнопки зала «Война» → «Припасы».")''',
    '''    lines.append("Сдача — кнопками ниже (сдаётся весь запас выбранного вида) или командой «сдать all». Назад к статусу — «война».")''')

rep("app/front_war.py", '''            "Снабжение: крафтите и сдавайте припасы (×1.5 к очкам) — «война припасы»."''',
    '''            "Снабжение: крафтите и сдавайте припасы (×1.5 к очкам) — кнопка «📦 Сдать припасы» ниже."''')

print("ALL 3 TASKS PATCHED")
