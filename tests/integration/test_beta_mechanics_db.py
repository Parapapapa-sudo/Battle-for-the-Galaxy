"""Бета-механики (0080): мутаторы недели, босс фракции, сезоны PvP, охота за меткой."""
import random
import uuid

import pytest
import sqlalchemy as sa

from app import economy, events_extra, expeditions, mutators, neutral_boss, rating, seasons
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
async def test_boss_real_battle_energy_and_contributions(session, seeded):
    """Нейтральный босс: реальный бой; вклад — в движке событий; атаки по энергии."""
    from app import battles, neutral_boss

    character = await _character(session, seeded)
    await session.execute(
        sa.text("UPDATE config_params SET value='2'::jsonb WHERE key='nboss.energy_max'")
    )
    await session.execute(
        sa.text("UPDATE config_params SET value='86400'::jsonb WHERE key='nboss.energy_recharge_sec'")
    )
    boss = await neutral_boss.current_boss(session, character.faction_id)
    assert boss is not None
    assert boss.hp_left == boss.hp_total and boss.hp_total >= 100000

    async def _finish_fight() -> int:
        fight = await battles.get_active_battle(session, character.id)
        assert fight is not None and fight.enemy_snapshot.get("boss") is True
        while fight.status == "active":
            await battles.player_attack(session, character, rng=random.Random(1))
        assert fight.status in ("won", "timeout", "lost")
        return int(fight.enemy_snapshot["max_hull"]) - int(fight.state["enemy_hull"])

    result = await neutral_boss.attack(session, character)
    assert result["rounds"] == 10
    damage = await _finish_fight()
    assert damage > 0

    status = await neutral_boss.boss_status(session, character)
    assert status["my_damage"] == damage and status["my_hits"] == 1
    assert int(status["boss"].hp_left) == int(status["boss"].hp_total) - damage
    assert status["energy"] == 1 and status["energy_max"] == 2
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    assert wallet.balance >= 100  # награда за попытку: ходы + урон
    text = neutral_boss.format_status(status)
    assert "Флотилия" in text and "Энергия" in text

    # вторая атака сразу — ок (энергия была 2)
    await neutral_boss.attack(session, character)
    damage2 = await _finish_fight()
    status = await neutral_boss.boss_status(session, character)
    assert status["my_hits"] == 2 and status["energy"] == 0
    assert status["my_damage"] == damage + damage2

    # вклад в движке событий: очки = урон, действия = 2
    from app import contributions as contrib
    from app.models_game import Faction

    faction = await session.get(Faction, character.faction_id)
    dmg_key, _ = neutral_boss.event_keys(boss.cycle, faction.code)
    contribution = await contrib.player_row(session, dmg_key, character.id)
    assert int(contribution.points) == damage + damage2
    assert int(contribution.actions) == 2
    assert await contrib.event_total(session, dmg_key) == damage + damage2

    # третья подряд — отказ: энергия на исходе (восстановление 24 ч)
    from core.errors import DomainError

    with pytest.raises(DomainError) as exc_info:
        await neutral_boss.attack(session, character)
    assert "энерг" in exc_info.value.message.lower()


@requires_db
async def test_boss_energy_recharge_kill_and_relations(session, seeded, monkeypatch):
    """Энергия восстанавливается; убийство — итоговые награды; копилка отношений."""
    from datetime import UTC, datetime, timedelta

    from app import announcements
    from app import contributions as contrib
    from app.characters import grant_items, list_inventory
    from app.models_game import Faction, FactionNeutralRelation

    posts: list[str] = []

    async def _fake_post(*args: object, **kwargs: object) -> bool:
        posts.append(str(args[1]))
        return True

    async def _fake_mark(event_key: str) -> bool:
        return True  # метка живёт отдельной транзакцией — в тесте глушим

    monkeypatch.setattr(announcements, "post_wall", _fake_post)
    monkeypatch.setattr(announcements, "mark_posted", _fake_mark)

    await session.execute(
        sa.text("UPDATE config_params SET value='5'::jsonb WHERE key='nboss.energy_max'")
    )
    await session.execute(
        sa.text("UPDATE config_params SET value='1'::jsonb WHERE key='nboss.energy_recharge_sec'")
    )
    await session.execute(
        sa.text("UPDATE config_params SET value='50'::jsonb WHERE key='nboss.hp_min'")
    )
    await session.execute(
        sa.text("UPDATE config_params SET value='0'::jsonb WHERE key='nboss.hp_factor'")
    )
    character = await _character(session, seeded, faction="helion")

    # копилка отношений: положительная репутация у пиратов, отрицательная у картеля
    from app import reputation

    await reputation.grant(session, character, "pirates", 50)
    await reputation.grant(session, character, "dark_cartel", -80)
    faction = await session.get(Faction, character.faction_id)
    pirate = await session.scalar(sa.select(Faction).where(Faction.code == "pirates"))
    pool = await session.get(FactionNeutralRelation, (faction.id, pirate.id))
    assert int(pool.value) == 50

    boss = await neutral_boss.current_boss(session, character.faction_id)
    assert boss is not None
    assert boss.hp_total == 50
    # анонс — только планировщиком/явным вызовом (спавн строки молчит)
    assert posts == []
    assert await neutral_boss.announce_boss(session, boss) is True
    assert posts and "НАПАДЕНИЕ" in posts[0] and "«Босс»" in posts[0]  # анонс в группу
    neutral = await session.get(Faction, boss.neutral_id)
    assert neutral.code == "dark_cartel"  # наихудшие отношения

    # ручной довод энергии и «старение» таймера: +3 единицы за 3 секунды
    row = await neutral_boss.my_row(session, boss.id, character.id)
    row.energy = 1
    row.energy_at = datetime.now(UTC) - timedelta(seconds=3)
    await session.flush()
    energy, _, _ = await neutral_boss.energy_state(session, boss, row)
    assert energy == 4

    # вклад: 50 металлолома → 1 уровень осадных сооружений → HP босса ×0.99
    await grant_items(session, character, code="scrap_metal", qty=50, allow_loss=True)
    invested = await neutral_boss.invest(session, character, "siege", 50)
    assert invested["invested"] == 50 and invested["level"] == 1
    assert int(invested["boss"].hp_total) == 49

    # убийство босса: урон выше HP → итоговые награды (ядра + ресурсы)
    result = await neutral_boss.record_damage(session, character, 60, killed=False, rounds=5)
    assert result["killed"] is True and result["hp_left"] == 0
    dmg_key, contrib_key = neutral_boss.event_keys(boss.cycle, faction.code)
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    assert wallet.balance >= 75  # награда за попытку (5 ходов × 15)
    _, inv_rows = await list_inventory(session, character.id)
    cores = sum(int(r.qty) for r in inv_rows if r.code == "module_core")
    assert cores > 0  # топ-1 по урону: базовые ядра + бонус рейтинга
    outbox = (
        await session.scalars(
            sa.text("SELECT text FROM outbox WHERE character_id=:cid"),
            {"cid": character.id},
        )
    ).all()
    assert any("повергла" in text for text in outbox)
    assert await contrib.event_total(session, dmg_key) == 60
    assert await contrib.event_total(session, contrib_key) == 50

    # тихий режим: босс повержен — итоги последней битвы и «сейчас спокойно»
    calm = await neutral_boss.boss_status(session, character)
    assert "calm" in calm and calm["calm"]["has_last"] and calm["calm"]["defeated"]
    text = neutral_boss.format_status(calm)
    assert "Сейчас спокойно" in text and "победа фракции" in text
    assert any(character.name in line for line in text.splitlines())  # топ-3 урона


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


@requires_db
async def test_new_events_jettison_and_prism(session, seeded):
    """0088: перегруз (jettison) и призматическая туманность (luck_aura) эмитятся."""
    from app import characters as characters_app
    from app.expeditions import _apply_outcome
    from app.models_game import EventTemplate, ExpeditionEvent

    character = await _character(session, seeded, "Событие")
    expedition = await expeditions.launch_expedition(session, character)
    for offer in (events_extra.offer_jettison, events_extra.offer_prism_nebula):
        ev = await offer(session, character, expedition, random.Random(1))
        assert ev is not None and ev.snapshot["code"] in ("jettison_cargo", "prism_nebula")
    # исходы работают: сброс груза и аура удачи
    template = await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "faction_quest_offer")
    )
    ev = ExpeditionEvent(
        expedition_id=expedition.id, event_template_id=template.id,
        seq=expedition.queue_pos,
        snapshot={"code": "jettison_cargo", "kind": "interactive", "script": {}},
    )
    expedition.queue_pos += 1
    session.add(ev)
    await session.flush()
    await characters_app.grant_items(session, character, code="ion_gas", qty=10, allow_loss=True)
    await _apply_outcome(
        session, character, expedition, ev,
        {"message": "x", "jettison": {"code": "ion_gas", "qty": 5}}, random.Random(1),
    )
    _, rows = await characters_app.list_inventory(session, character.id)
    ion = sum(r.qty for r in rows if r.code == "ion_gas")
    assert ion == 5  # 10 − 5 сброшено


@requires_db
async def test_contributions_engine_no_double_claim_and_top(session, seeded):
    """Движок вклада: вехи выдаются один раз, топ игроков по очкам."""
    from app import contributions as contrib

    key = "test:event:001"
    first = await _character(session, seeded, faction="azimuth")
    second = await _character(session, seeded, faction="azimuth")
    from typing import Any

    kwargs: dict[str, Any] = {"milestones": [10, 20], "milestone_rewards": [100, 200]}

    r1 = await contrib.contribute(session, key, first, 5, **kwargs)
    assert r1["reward_lines"] == []  # до порога
    r2 = await contrib.contribute(session, key, first, 5, **kwargs)
    assert any("Вклад 10+" in line for line in r2["reward_lines"])
    assert not any("Вклад 20+" in line for line in r2["reward_lines"])
    r3 = await contrib.contribute(session, key, first, 2, **kwargs)  # 12 — веха 20 не пересечена
    assert r3["reward_lines"] == []
    r4 = await contrib.contribute(session, key, first, 8, **kwargs)  # 20 — вторая веха
    assert any("Вклад 20+" in line for line in r4["reward_lines"])
    r5 = await contrib.contribute(session, key, first, 30, **kwargs)  # 50 — повторно не выдаётся
    assert r5["reward_lines"] == []

    await contrib.contribute(session, key, second, 15, **kwargs)
    top = await contrib.top_players(session, key, limit=5)
    assert [cid for cid, _ in top] == [first.id, second.id]
    assert await contrib.event_total(session, key) == 65
    # персональная строка: points итоговые, actions = число вкладов
    row = await contrib.player_row(session, key, first.id)
    assert int(row.points) == 50 and int(row.actions) == 5


@requires_db
async def test_miniapp_events_api_actions(session, seeded):
    """Мини-апп события (вариант A): вклад босса и действие угрозы работают через API."""
    from adapters.http import miniapp_api
    from app.characters import grant_items

    character = await _character(session, seeded, faction="cinder")
    await grant_items(session, character, code="scrap_metal", qty=20, allow_loss=True)
    boss = await miniapp_api.api_boss(session=session, character=character)
    assert boss.get("systems_avail") is not None

    res = await miniapp_api.api_boss_contribute(
        {"system": "siege", "qty": 5}, session=session, character=character
    )
    assert "5" in res["message"]
    boss2 = await miniapp_api.api_boss(session=session, character=character)
    assert boss2["my_contrib"] == 5


@requires_db
async def test_miniapp_session_commits_writes(session, seeded):
    """Мини-апп (Depends(_session)): выход из генератора коммитит записи в БД."""
    import uuid as _uuid

    import sqlalchemy as sa

    from adapters.http import miniapp_api
    from app.db import session_factory

    key = f"test_commit_probe_{_uuid.uuid4().hex[:10]}"
    gen = miniapp_api._session()
    s1 = await gen.__anext__()
    await s1.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES ('{key}', '1'::jsonb)")
    )
    import contextlib

    with contextlib.suppress(StopAsyncIteration):
        await gen.__anext__()

    async with session_factory() as s2:
        val = await s2.scalar(
            sa.text(f"SELECT value FROM config_params WHERE key = '{key}'")
        )
        assert int(val) == 1  # дошло до БД настоящим коммитом, а не только flush
        await s2.execute(sa.text(f"DELETE FROM config_params WHERE key = '{key}'"))
        await s2.commit()
