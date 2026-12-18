"""0083: строительство станции фракции (смены, отмена пропорционально, награды)."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app import characters as characters_app
from app import economy, expeditions, station
from app.models import Outbox
from app.models_game import FactionStationWork
from tests.conftest import requires_db


async def _character(session, seeded, name: str | None = None, faction: str = "azimuth"):
    from app import characters

    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id,
        name=name or f"Строитель{uuid.uuid4().hex[:6]}", faction_code=faction,
    )
    await session.flush()
    return character


@requires_db
async def test_station_shift_complete_and_rewards_by_contribution(session, seeded):
    await session.execute(
        sa.text("UPDATE config_params SET value='1'::jsonb WHERE key='station.hours_per_player'")
    )
    await session.execute(
        sa.text("UPDATE config_params SET value='1'::jsonb WHERE key='station.shift_hours'")
    )
    await session.execute(
        sa.text("UPDATE config_params SET value='200'::jsonb WHERE key='station.quant_per_hour'")
    )
    a = await _character(session, seeded, "СтроительА")
    b = await _character(session, seeded, "СтроительБ")

    st = await station.current_station(session, a.faction_id)
    assert st.hours_total == 2.0  # 2 игрока × 1 час

    # оба улетили на смену; экспедиция заблокирована
    await station.start_shift(session, a)
    await station.start_shift(session, b)
    from core.errors import DomainError

    with pytest.raises(DomainError):
        await expeditions.launch_expedition(session, a)

    # смены завершены таймером
    await station.complete_shift(session, {"character_id": str(a.id)})
    await station.complete_shift(session, {"character_id": str(b.id)})
    assert not station.is_working(a) and not station.is_working(b)

    st = await station.current_station(session, a.faction_id)
    assert st.completed_at is not None  # 4 часа вклада при цели 4
    works = (
        await session.scalars(
            sa.select(FactionStationWork).where(FactionStationWork.station_id == st.id)
        )
    ).all()
    assert all(w.rewards_granted for w in works)
    for char in (a, b):
        _, rows = await characters_app.list_inventory(session, char.id)
        cores = sum(int(r.qty) for r in rows if r.code == "module_core")
        assert cores >= 3  # гарантированные ядра
        wallet = await economy.get_wallet(session, char.id, economy.QUANT)
        assert wallet.balance == 200  # 1 ч × 200
    texts = [m.text for m in (await session.scalars(sa.select(Outbox))).all()]
    assert any("достроена" in t for t in texts)


@requires_db
async def test_station_cancel_credits_proportional_hours(session, seeded):
    await session.execute(
        sa.text("UPDATE config_params SET value='10'::jsonb WHERE key='station.hours_per_player'")
    )
    await session.execute(
        sa.text("UPDATE config_params SET value='4'::jsonb WHERE key='station.shift_hours'")
    )
    character = await _character(session, seeded)
    await station.start_shift(session, character)
    # имитируем прошедшую половину смены
    construction = dict(character.construction or {})
    construction["started_at"] = (
        datetime.now(UTC) - timedelta(hours=2)
    ).isoformat()
    character.construction = construction
    await session.flush()

    result = await station.cancel_shift(session, character)
    assert result["hours"] == pytest.approx(2.0, abs=0.1)
    assert not station.is_working(character)
    status = await station.station_status(session, character)
    assert status["my_hours"] == pytest.approx(2.0, abs=0.1)
    from core.errors import DomainError

    with pytest.raises(DomainError):
        await station.cancel_shift(session, character)  # уже не на стройке
