"""Проверки UI-проводки рефералки и действий войны в чате + локальный vk-bridge."""
import json
import uuid

import pytest

from adapters.http.miniapp_page import vkbridge_js
from app import characters, front_war, handlers, referral
from app.bus import CommandContext
from app.keyboards import keyboard_for_character
from app.models_game import Character
from core.errors import DomainError
from tests.conftest import requires_db


async def _character(session, faction: str = "azimuth") -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session,
        account_id=account.id,
        name=f"Пров{uuid.uuid4().hex[:6]}",
        faction_code=faction,
    )
    await session.flush()
    return character


@requires_db
async def test_referral_short_code_canonical_count_and_self_guard(session, seeded):
    inviter = await _character(session, "azimuth")
    friend = await _character(session, "helion")
    inv_code = referral.invite_code(inviter)
    short = referral.short_code(inviter)
    assert len(short) == 8 and inv_code.startswith(short)

    res = await referral.claim(session, friend, short)
    assert res["inviter"] == inviter.name
    st = await referral.status(session, inviter)
    assert st["invites"] == 1 and st["short_code"] == short
    st_friend = await referral.status(session, friend)
    assert st_friend["invited"] is True

    # повторное применение (даже другим коротким написанием) не даёт вторую награду
    with pytest.raises(DomainError):
        await referral.claim(session, friend, inv_code)

    with pytest.raises(DomainError):
        await referral.claim(session, inviter, short)  # свой код


def test_local_vkbridge_route_and_war_parse():
    resp = vkbridge_js()
    assert str(resp.path).endswith("vkbridge.js")
    cmd, args = handlers.parse_command("war supply war_ration")
    assert cmd == "war" and args["rest"] == "supply war_ration"
    cmd2, args2 = handlers.parse_command("война припасы")
    assert cmd2 == "война" and args2["rest"] == "припасы"


@requires_db
async def test_war_chat_actions_buttons_and_delivery(session, seeded):
    character = await _character(session, "azimuth")
    await front_war.current_war(session)
    ctx = CommandContext(subject=f"char:{character.id}", character_id=character.id)

    # команда «война» переводит в зал войны с боевыми кнопками, а не только статус
    r = await handlers.cmd_war(session, ctx, {"rest": ""})
    assert "неделя фронта" in r.message or "не сформирован" in r.message
    assert character.hall == "war"
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    payloads = []
    for row in kb["buttons"]:
        for b in row:
            raw = b["action"].get("payload")
            if raw:
                payloads.append(json.loads(raw)["cmd"])
    assert "hall war_supply" in payloads and "arena" in payloads

    # припасы: кнопки сдачи при наличии ресурсов; после сдачи кнопка вида исчезает
    await characters.grant_items(session, character, code="war_ration", qty=3, allow_loss=True)
    await session.flush()
    r2 = await handlers.cmd_war(session, ctx, {"rest": "припасы"})
    assert "Сдача припасов" in r2.message or "не участвует" in r2.message
    assert character.hall == "war_supply"

    kb2 = await keyboard_for_character(session, character.id)
    assert kb2 is not None
    labels2 = [b["action"]["label"] for row in kb2["buttons"] for b in row]
    cmds2 = [
        json.loads(b["action"]["payload"])["cmd"]
        for row in kb2["buttons"] for b in row
        if b["action"].get("payload")
    ]
    assert any("Пищевой концентрат" in x for x in labels2)
    assert "war supply war_ration" in cmds2

    war = await front_war.current_war(session)
    if war is not None and front_war.sides_for(war, character.faction_id) is not None:
        r3 = await handlers.cmd_war(session, ctx, {"rest": "supply war_ration"})
        assert "Припасы сданы" in r3.message
        _, left = await characters.list_inventory(session, character.id)
        assert sum(int(x.qty) for x in left if x.code == "war_ration") == 0
