"""Регрессионные тесты по итогам симуляции новичков (баги P1 №3, №4, №2 и клавиатуры)."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app import characters, cosmic_threat, handlers, modules, neutral_boss, station
from app.bus import CommandContext
from app.keyboards import keyboard_for_character
from app.models_game import Character
from tests.conftest import requires_db


async def _character(session, faction: str = "azimuth") -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session,
        account_id=account.id,
        name=f"Рег{uuid.uuid4().hex[:6]}",
        faction_code=faction,
    )
    await session.flush()
    return character


@requires_db
async def test_station_full_shift_credits_hours(session, seeded):
    """Таймер station_shift срабатывает ПОСЛЕ ends_at: часы всё равно начисляются."""
    character = await _character(session)
    ends = (datetime.now(UTC) - timedelta(seconds=5)).isoformat()
    character.construction = {"ends_at": ends, "shift_sec": 3600}
    await session.flush()

    st = await station.current_station(session, character.faction_id)
    work = await station.my_work(session, st.id, character.id)
    before_hours = float(work.hours)
    before_done = float(st.hours_done)

    await station.complete_shift(session, {"character_id": str(character.id)})
    await session.refresh(character)
    assert not (character.construction or {})
    work = await station.my_work(session, st.id, character.id)
    st_after = await station.current_station(session, character.faction_id)
    assert float(work.hours) - before_hours >= 0.99
    assert float(st_after.hours_done) - before_done >= 0.99

    # повторный вызов по уже закрытой смене — идемпотентен (не начисляет дважды)
    await station.complete_shift(session, {"character_id": str(character.id)})
    work2 = await station.my_work(session, st.id, character.id)
    assert float(work2.hours) == float(work.hours)


@requires_db
async def test_boss_and_threat_calm_no_crash_and_clean_keyboards(session, seeded, monkeypatch):
    """В покое босса/угрозы «Вклад» не падает, клавиатура без боевых кнопок."""
    character = await _character(session)
    ctx = CommandContext(subject=f"char:{character.id}", character_id=character.id)

    async def fake_boss_status(_session, _character):
        return {"calm": {"has_last": False}}

    async def fake_threat_status(_session, _character):
        return {"calm": {"has_last": False}}

    monkeypatch.setattr(neutral_boss, "boss_status", fake_boss_status)
    monkeypatch.setattr(cosmic_threat, "threat_status", fake_threat_status)

    r_hall = await handlers.cmd_hall(session, ctx, {"rest": "boss_contrib"})
    assert "спокойно" in r_hall.message

    r_cmd = await handlers.cmd_boss(session, ctx, {"rest": "вклад"})
    assert "спокойно" in r_cmd.message

    for hall in ("boss", "threat", "threat_act"):
        character.hall = hall
        await session.flush()
        kb = await keyboard_for_character(session, character.id)
        assert kb is not None
        payloads = [
            str(btn["action"].get("payload", ""))
            for row in kb["buttons"]
            for btn in row
        ]
        joined = " ".join(payloads)
        assert "boss attack" not in joined
        assert "hall boss_contrib" not in joined
        assert "threat атака" not in joined
        assert "hall threat_act" not in joined


@requires_db
async def test_active_ability_scales_with_cores(session, seeded):
    """Вложенные в активный модуль ядра растят силу способности в бою."""
    character = await _character(session)
    inst = await modules.grant_module(session, character, "overclock_core")
    await modules.install_module(session, character, "overclock_core")

    ab1 = [
        a for a in await modules.installed_abilities(session, character)
        if a.get("module_code") == "overclock_core"
    ]
    assert len(ab1) == 1
    mult1 = float(ab1[0]["damage_mult"])
    assert mult1 == pytest.approx(2.0)
    label1 = modules.ability_effect_label(ab1[0])

    base, *_ = await modules._upgrade_cfg(session)
    inst.cores_invested = base * 10
    await session.flush()

    ab2 = [
        a for a in await modules.installed_abilities(session, character)
        if a.get("module_code") == "overclock_core"
    ]
    assert float(ab2[0]["damage_mult"]) > mult1
    assert modules.ability_effect_label(ab2[0]) != label1


@requires_db
async def test_workshop_has_craft_buttons_without_raw_codes_in_text(session, seeded):
    """В Мастерской есть кнопки крафта готовых рецептов; список рецептов без сырых кодов."""
    character = await _character(session)
    ctx = CommandContext(subject=f"char:{character.id}", character_id=character.id)
    character.hall = "workshop"
    await session.flush()

    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    import json

    craft_cmds = []
    for row in kb["buttons"]:
        for btn in row:
            raw = btn["action"].get("payload")
            if raw:
                cmd_str = str(json.loads(raw).get("cmd", ""))
                if cmd_str.startswith("craft "):
                    craft_cmds.append(cmd_str)
    assert craft_cmds, f"нет кнопок крафта: {kb}"

    r = await handlers.cmd_recipes(session, ctx, {})
    assert "craft craft_" not in r.message
