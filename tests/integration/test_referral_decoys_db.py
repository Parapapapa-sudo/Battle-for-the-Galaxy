"""0081: рефералка (обе стороны +7 дней подписки), побег из перехвата ловушками."""
import random
import uuid

import pytest
import sqlalchemy as sa

from app import expeditions, market, referral
from tests.conftest import requires_db


async def _character(session, seeded, name: str | None = None, faction: str = "azimuth"):
    from app import characters

    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id,
        name=name or f"Капитан{uuid.uuid4().hex[:6]}", faction_code=faction,
    )
    await session.flush()
    return character


@requires_db
async def test_referral_claim_gives_subscription_to_both(session, seeded):
    inviter = await _character(session, seeded, "Старик")
    newcomer = await _character(session, seeded, "Новичок")

    code = referral.invite_code(inviter)
    result = await referral.claim(session, newcomer, code)
    assert result["inviter"] == "Старик"

    from app.models_game import Subscription

    for char in (inviter, newcomer):
        sub = await session.scalar(
            sa.select(Subscription).where(
                Subscription.character_id == char.id, Subscription.status == "active"
            )
        )
        assert sub is not None and sub.kind == "sub_7"
        assert char.inventory_size > 30  # бонус подписки применён

    # повторный claim — отказ (один реферал на аккаунт)
    from core.errors import DomainError

    with pytest.raises(DomainError):
        await referral.claim(session, newcomer, code)
    # свой собственный код — отказ
    with pytest.raises(DomainError):
        await referral.claim(session, inviter, referral.invite_code(inviter))

    data = await referral.status(session, inviter)
    assert data["invites"] == 1 and data["code"] == code


@requires_db
async def test_referral_extends_active_subscription(session, seeded):
    inviter = await _character(session, seeded, "Ветеран")
    newcomer = await _character(session, seeded, "Друг")
    await market.grant_subscription(session, inviter, "sub_7")
    from datetime import UTC, datetime

    from app.models_game import Subscription

    before = await session.scalar(
        sa.select(Subscription.expires_at).where(
            Subscription.character_id == inviter.id, Subscription.status == "active"
        )
    )
    await referral.claim(session, newcomer, referral.invite_code(inviter))
    after = await session.scalar(
        sa.select(Subscription.expires_at).where(
            Subscription.character_id == inviter.id, Subscription.status == "active"
        )
    )
    assert after > before  # продление, а не замена
    assert (after - datetime.now(UTC)).total_seconds() > 10 * 86400


@requires_db
async def test_intercept_escape_consumes_heat_decoys(session, seeded):
    """Тепловые ловушки: исход intercept_escape снимает 1 предмет, бой не начался."""
    from app import characters as characters_app

    character = await _character(session, seeded)
    expedition = await expeditions.launch_expedition(session, character)
    await characters_app.grant_items(session, character, code="heat_decoys", qty=2, allow_loss=True)
    from app.models_game import EventTemplate, ExpeditionEvent

    template = await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "faction_quest_offer")
    )
    event = ExpeditionEvent(
        expedition_id=expedition.id,
        event_template_id=template.id,
        seq=expedition.queue_pos,
        snapshot={"code": "pvp_intercept", "kind": "interactive", "script": {"choices": []}},
    )
    expedition.queue_pos += 1
    session.add(event)
    await session.flush()
    await expeditions._apply_outcome(
        session, character, expedition, event,
        {"message": "уходим", "intercept_escape": True}, random.Random(1),
    )
    assert event.status == "resolved"
    _, rows = await characters_app.list_inventory(session, character.id)
    decoys = sum(int(r.qty) for r in rows if r.code == "heat_decoys")
    assert decoys == 1  # одна ловушка потрачена
