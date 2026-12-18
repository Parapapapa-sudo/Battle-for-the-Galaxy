"""Бета-механики (0080): мутаторы недели, босс фракции, сезоны PvP, охота за меткой."""
import random
import uuid

import pytest
import sqlalchemy as sa

from app import economy, faction_boss, mutators, rating, seasons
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
async def test_mutators_deterministic_per_week(session, seeded):
    await session.execute(
        sa.text("UPDATE config_params SET value='true'::jsonb WHERE key='mutators.enabled'")
    )
    m1 = await mutators.active(session)
    m2 = await mutators.active(session)
    assert m1 is not None
    assert m1["code"] == (m2 or {}).get("code")
    assert mutators.current_week().startswith("20")
    # множители: неизвестный ключ — дефолт
    assert mutators.mult(m1, "battle_quant_mult") in (1.0, 1.5)
    assert mutators.mult(None, "battle_quant_mult") == 1.0
    assert mutators.mult(m1, "unknown_key") == 1.0
    line = await mutators.describe_line(session)
    assert line and "Мутатор недели" in line


@requires_db
async def test_boss_real_battle_rounds_damage_and_cooldown(session, seeded):
    """Босс: реальный бой с лимитом раундов; вклад = урон; кулдаун между попытками."""
    from app import battles

    character = await _character(session, seeded)
    await session.execute(
        sa.text("UPDATE config_params SET value='[1, 2, 3]'::jsonb WHERE key='boss.milestones'")
    )
    await session.execute(
        sa.text("UPDATE config_params SET value='[300, 600, 1200]'::jsonb WHERE key='boss.milestone_rewards'")
    )
    await session.execute(
        sa.text("UPDATE config_params SET value='3600'::jsonb WHERE key='boss.cooldown_sec'")
    )
    await session.execute(
        sa.text("UPDATE config_params SET value='100'::jsonb WHERE key='boss.damage_divisor'")
    )
    boss = await faction_boss.current_boss(session, character.faction_id)
    assert boss.hp_left == boss.hp_total and boss.hp_total >= 100000

    result = await faction_boss.attack(session, character)
    assert result["rounds"] == 10
    fight = await battles.get_active_battle(session, character.id)
    assert fight is not None and fight.enemy_snapshot.get("boss") is True

    # доводим бой до конца (лимит раундов)
    while fight.status == "active":
        await battles.player_attack(session, character, rng=random.Random(1))
    assert fight.status in ("won", "timeout", "lost")
    damage = int(fight.enemy_snapshot["max_hull"]) - int(fight.state["enemy_hull"])
    assert damage > 0

    status = await faction_boss.boss_status(session, character)
    assert status["my_damage"] == damage and status["my_hits"] == 1
    assert status["hp_left"] == status["hp_total"] - damage
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    assert wallet.balance >= 300  # первый майлстоун (порог 1 урона)
    text = faction_boss.format_status(status)
    assert "Босс фракции" in text and "раундов" in text

    # кулдаун: повторная попытка сразу — отказ
    from core.errors import DomainError

    with pytest.raises(DomainError) as exc_info:
        await faction_boss.attack(session, character)
    assert "попытка" in exc_info.value.message.lower() or "через" in exc_info.value.message


@requires_db
async def test_season_rollover_soft_reset_and_rewards(session, seeded):
    character = await _character(session, seeded)
    character.pvp_rating = 1600
    character.pvp_season = seasons.current_season(4) - 1  # прошлый сезон
    character.pvp_prev_rating = None
    await session.flush()
    await seasons.ensure_season(session, character)
    assert character.pvp_rating == 1300  # 1000 + (1600-1000)*0.5
    assert character.pvp_season == seasons.current_season(4)
    eon = await economy.get_wallet(session, character.id, economy.EON)
    assert eon.balance == 30  # порог 1600
    # повторный вызов в том же сезоне — идемпотентно
    await seasons.ensure_season(session, character)
    assert (await economy.get_wallet(session, character.id, economy.EON)).balance == 30


@requires_db
async def test_rating_marks_top_n(session, seeded):
    top = await _character(session, seeded, "Лидер")
    top.pvp_rating = 2000
    me = await _character(session, seeded, "Охотник")
    await session.flush()
    data = await rating.top_captains(session, me)
    assert data["top"][0]["marked"] is True
    assert data["top"][0]["name"] == "Лидер"
    text = rating.format_top(data)
    assert "🎯" in text


@requires_db
async def test_bounty_bonus_on_marked_win(session, seeded):
    """Победа над капитаном из топ-N — бонус квантов (охота за меткой)."""
    from app import pvpreal

    marked = await _character(session, seeded, "Мишень")
    marked.pvp_rating = 5000  # точно топ-1
    me = await _character(session, seeded, "Охотник")
    await session.flush()
    battle = await pvpreal.create_battle(session, me, marked)
    battle.attacker_hull = 1000
    battle.defender_hull = 1
    await session.flush()
    wallet_before = (await economy.get_wallet(session, me.id, economy.QUANT)).balance
    await pvpreal._finish(session, battle, winner_side="attacker", note="")
    wallet_after = (await economy.get_wallet(session, me.id, economy.QUANT)).balance
    assert wallet_after >= wallet_before + 150  # bounty.bonus_quant
    from app.models import Outbox

    texts = [m.text for m in (await session.scalars(
        sa.select(Outbox).where(Outbox.character_id == me.id)
    )).all()]
    assert any("Метка снята" in t for t in texts)
