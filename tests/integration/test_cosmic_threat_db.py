"""0093: космоугроза — спавн по дню недели, действия за сессию, резолв, дебафы."""
import uuid

import sqlalchemy as sa

from app import cosmic_threat, economy
from tests.conftest import requires_db


async def _character(session, seeded, faction: str = "azimuth"):
    from app import characters

    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id,
        name=f"Капитан{uuid.uuid4().hex[:6]}", faction_code=faction,
    )
    await session.flush()
    return character


def _force_spawn(monkeypatch, type_code: str = "regenerator") -> list[str]:
    from datetime import UTC, datetime, timedelta

    from app import announcements

    monkeypatch.setattr(cosmic_threat, "spawn_day", lambda week, code: 0)
    monkeypatch.setattr(cosmic_threat, "spawn_type", lambda week, code: type_code)
    monkeypatch.setattr(
        cosmic_threat, "week_start", lambda week: datetime.now(UTC) - timedelta(seconds=1)
    )
    posts: list[str] = []

    async def _fake_post(*args: object, **kwargs: object) -> bool:
        posts.append(str(args[1]))
        return True

    monkeypatch.setattr(announcements, "post_wall", _fake_post)
    return posts


@requires_db
async def test_threat_spawn_action_resolve_and_points(session, seeded, monkeypatch):
    """Спавн (день 0), действие за сессию, резолв сессии, очки вклада."""
    _force_spawn(monkeypatch, "armored")
    await session.execute(
        sa.text("UPDATE config_params SET value='1'::jsonb WHERE key='threat.session_sec'")
    )
    await session.execute(
        sa.text("UPDATE config_params SET value='10'::jsonb WHERE key='threat.hp_min'")
    )
    character = await _character(session, seeded)
    threat = await cosmic_threat.current_threat(session, character.faction_id)
    assert threat is not None
    assert threat.type_code == "armored"
    threat.hull_total = threat.hull_left = 100000  # не пробить корпус за тест
    await session.flush()

    # действие сессии; повторное заменяет
    r1 = await cosmic_threat.choose_action(session, character, "attack")
    assert r1["replaced"] is False
    r2 = await cosmic_threat.choose_action(session, character, "attack")
    assert r2["replaced"] is True

    # «прошло» 5 секунд → несколько сессий резолвится одним вызовом статуса
    from datetime import UTC, datetime, timedelta

    threat.created_at = datetime.now(UTC) - timedelta(seconds=5)
    await session.flush()
    data = await cosmic_threat.threat_status(session, character)
    assert data["threat"] is not None
    assert int(data["threat"].hp_left) < int(data["threat"].hp_total)  # урон зачёлся
    assert data["my_points"] > 0
    # лечение корпуса флотилии: выдали нано-ботов и выбрали heal
    from app.characters import grant_items

    await grant_items(session, character, code="nano_patch", qty=1, allow_loss=True)
    hull_before = int(data["threat"].hull_left)
    await cosmic_threat.choose_action(session, character, "heal")
    threat.created_at = datetime.now(UTC) - timedelta(seconds=7)
    await session.flush()
    data = await cosmic_threat.threat_status(session, character)
    # хил компенсировал свою сессию; хвостовая пустая сессия бьёт по корпусу
    assert int(data["threat"].hull_left) >= hull_before - 50


@requires_db
async def test_threat_escape_debuffs_and_repair_cost(session, seeded, monkeypatch):
    """Поражение по дедлайну: дебаф квантов и двойной расход ремкомплектов."""
    _force_spawn(monkeypatch, "parasite")
    await session.execute(
        sa.text("UPDATE config_params SET value='1'::jsonb WHERE key='threat.session_sec'")
    )
    character = await _character(session, seeded)
    threat = await cosmic_threat.current_threat(session, character.faction_id)
    assert threat is not None

    # дедлайн в прошлом — угроза сбежала
    from datetime import UTC, datetime, timedelta

    threat.ends_at = datetime.now(UTC) - timedelta(seconds=1)
    threat.hull_left = 0  # корпус флотилии пробит
    await session.flush()
    data = await cosmic_threat.threat_status(session, character)
    assert "calm" in data and data["calm"]["has_last"]
    assert data["calm"]["defeated"] is False  # угроза сбежала, не уничтожена

    quant_mult = await cosmic_threat.threat_debuff_mult(session, character, "quant")
    repair_mult = await cosmic_threat.threat_debuff_mult(session, character, "repair")
    assert quant_mult == 0.75
    assert repair_mult == 1.5

    # тихий режим: угроза сбежала — итоги последней битвы
    calm = await cosmic_threat.threat_status(session, character)
    assert "calm" in calm and calm["calm"]["has_last"]
    text = cosmic_threat.format_status(calm)
    assert "Сейчас спокойно" in text and "не отбита" in text


@requires_db
async def test_threat_defeat_rewards(session, seeded, monkeypatch):
    """Победа: HP в нуль при резолве → статус defeated, ядра и кванты участнику."""
    _force_spawn(monkeypatch, "armored")
    await session.execute(
        sa.text("UPDATE config_params SET value='1'::jsonb WHERE key='threat.session_sec'")
    )
    await session.execute(
        sa.text("UPDATE config_params SET value='10'::jsonb WHERE key='threat.hp_min'")
    )
    character = await _character(session, seeded, faction="helion")
    threat = await cosmic_threat.current_threat(session, character.faction_id)
    assert threat is not None
    threat.hp_left = 1
    await session.flush()

    await cosmic_threat.choose_action(session, character, "attack")
    from datetime import UTC, datetime, timedelta

    threat.created_at = datetime.now(UTC) - timedelta(seconds=3)
    await session.flush()
    data = await cosmic_threat.threat_status(session, character)
    assert "calm" in data and data["calm"]["has_last"] and data["calm"]["defeated"]

    from app.characters import list_inventory

    _, inv = await list_inventory(session, character.id)
    cores = sum(int(r.qty) for r in inv if r.code == "module_core")
    assert cores > 0  # топ-1 активности: базовые ядра + бонус
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    assert wallet.balance >= 25  # ежедневная награда за участие (1 сессия)
    outbox = (
        await session.scalars(
            sa.text("SELECT text FROM outbox WHERE character_id=:cid"),
            {"cid": character.id},
        )
    ).all()
    assert any("уничтожила" in text for text in outbox)
