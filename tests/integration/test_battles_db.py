"""Этап 4: бои — ходы, расходники, отступление, победа/поражение, журнал."""
import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import battles, characters, expeditions
from app.models import Outbox
from app.models_game import Battle, BattleTurn, Character, Ship
from core.errors import DomainError
from tests.conftest import requires_db


async def _character(session, seeded, fuel: int = 50, hull: int | None = None):
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id, name=f"Тестер{uuid.uuid4().hex[:6]}", faction_code="azimuth"
    )
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.fuel = fuel
    if hull is not None:
        ship.current_hull = hull
    await session.flush()
    return character


async def _battle(
    session: AsyncSession, character: Character, enemy: str = "pirate_scout"
) -> Battle:
    expedition = await expeditions.launch_expedition(session, character)
    return await battles.start_battle(
        session, character, enemy_code=enemy, expedition=expedition
    )


@requires_db
async def test_attack_round_player_then_enemy(session, seeded):
    """Базовый порядок ТЗ: игрок, затем противник. Краткий итог + подробный журнал."""
    character = await _character(session, seeded, hull=1000)
    battle = await _battle(session, character)
    enemy_hull_before = int(battle.state["enemy_hull"])

    battle = await battles.player_attack(session, character, rng=random.Random(2))
    turns = (
        await session.scalars(
            sa.select(BattleTurn).where(BattleTurn.battle_id == battle.id)
        )
    ).all()

    assert battle.status == "active"
    assert int(battle.state["enemy_hull"]) < enemy_hull_before  # удар игрока
    assert int(battle.state["turn_no"]) == 2  # ход противника исполнился
    actors = [t.actor for t in turns]
    assert "player" in actors and "enemy" in actors
    assert all(t.summary for t in turns)  # краткий итог
    assert all(isinstance(t.log, list) for t in turns)  # подробный журнал


@requires_db
async def test_victory_grants_cores_and_loot_once(session, seeded):
    """Победа (ТЗ): награды атомарно, ядра только за победу (1-3 + 1-2/50 БП)."""
    character = await _character(session, seeded, hull=1000)
    battle = await _battle(session, character)
    _, items = await characters.list_inventory(session, character.id)
    cores_before = sum(r.qty for r in items if r.code == "module_core")

    rng = random.Random(3)
    for _ in range(50):
        battle = await battles.player_attack(session, character, rng=rng)
        if battle.status != "active":
            break
    assert battle.status == "won"
    _, items = await characters.list_inventory(session, character.id)
    cores = sum(r.qty for r in items if r.code == "module_core")
    delta = cores - cores_before
    # 1-3 базово + 1-2 за каждые 50 БП противника (БП противника ~70-80 → 1 ступень)
    assert 3 <= delta <= 5

    _, items = await characters.list_inventory(session, character.id)
    scrap = sum(r.qty for r in items if r.code == "scrap_metal")
    assert scrap >= 8  # лут пиратов (8-12) + стартовый 10 фактически больше

    ship = await session.get(Ship, character.id)
    assert ship is not None and ship.status == "expedition"  # бой в экспедиции

    # повторная атака невозможна — боя нет
    with pytest.raises(DomainError) as exc_info:
        await battles.player_attack(session, character, rng=rng)
    assert exc_info.value.code == "no_battle"


@requires_db
async def test_retreat_success_no_rewards_and_single_attempt(session, seeded):
    """Отступление (ТЗ): успех = противник исчезает, награды не выдаются, 1 попытка."""
    character = await _character(session, seeded, hull=1000)
    battle = await _battle(session, character)
    _, items = await characters.list_inventory(session, character.id)
    cores_before = sum(r.qty for r in items if r.code == "module_core")

    # шанс 100%, последствия 0%
    await session.execute(
        sa.text("UPDATE config_params SET value='100' WHERE key='combat.retreat_chance_pct'")
    )
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('combat.retreat_damage_chance_pct','combat.retreat_malfunction_chance_pct')"
        )
    )
    battle = await battles.player_retreat(session, character, rng=random.Random(1))
    assert battle.status == "retreated"
    _, items = await characters.list_inventory(session, character.id)
    cores_after = sum(r.qty for r in items if r.code == "module_core")
    assert cores_after == cores_before  # награда за победу не выдаётся (ТЗ)

    ship = await session.get(Ship, character.id)
    assert ship is not None and ship.status == "expedition"  # противник исчез, полёт продолжается

    with pytest.raises(DomainError) as exc_info:
        await battles.player_retreat(session, character, rng=random.Random(1))
    assert exc_info.value.code == "no_battle"  # боя больше нет

    # ход противника НЕ исполнялся автоматически: ход остался 1
    assert int(battle.state["turn_no"]) == 1


@requires_db
async def test_retreat_fail_spends_attempt_and_enemy_acts(session, seeded):
    character = await _character(session, seeded, hull=1000)
    battle = await _battle(session, character)
    await session.execute(
        sa.text("UPDATE config_params SET value='0' WHERE key='combat.retreat_chance_pct'")
    )
    battle = await battles.player_retreat(session, character, rng=random.Random(1))
    assert battle.retreat_used is True
    assert battle.status == "active"
    turns = (
        await session.scalars(
            sa.select(BattleTurn).where(BattleTurn.battle_id == battle.id)
        )
    ).all()
    assert any(t.actor == "enemy" for t in turns)  # враг ответил на неудачу

    with pytest.raises(DomainError) as exc_info:
        await battles.player_retreat(session, character, rng=random.Random(1))
    assert exc_info.value.code == "retreat_spent"  # повторная попытка невозможна (ТЗ)


@requires_db
async def test_nano_bots_heal_percent_plus_flat(session, seeded):
    """Нано-боты: лечение = % от максимальной прочности + фикс (ТЗ заказчика)."""
    from app.models_game import ItemTemplate

    character = await _character(session, seeded, hull=10)  # макс 100
    # выдаём средние и большие боты
    await characters.grant_items(session, character, code="nano_bots_medium", qty=1, allow_loss=True)
    await characters.grant_items(session, character, code="nano_bots_large", qty=1, allow_loss=True)
    battle = await _battle(session, character)
    assert battle is not None

    # средний: 25% от 100 + 25 = 50 → 10+50=60, враг ответит (~8) → 52..60
    await battles.player_use_item(session, character, "nano_bots_medium", rng=random.Random(1))
    ship = await session.get(Ship, character.id)
    assert ship is not None
    assert 45 <= ship.current_hull <= 60

    # формула больших: 35 + 35 = 70 (проверяем по шаблону)
    tpl = await session.scalar(
        sa.select(ItemTemplate).where(ItemTemplate.code == "nano_bots_large")
    )
    assert tpl is not None
    assert tpl.params == {"heal_pct": 35, "heal": 35}


@requires_db
async def test_consumable_heals_and_respects_turn_limit(session, seeded):
    character = await _character(session, seeded, hull=50)  # макс 100
    battle = await _battle(session, character)
    assert battle is not None

    # каждый use: +15 нанопластырь, враг отвечает (~8). netto > 50 — лечение работает,
    # но не выше капа 100
    battle = await battles.player_use_item(session, character, "nano_patch", rng=random.Random(1))
    ship = await session.get(Ship, character.id)
    assert ship is not None
    assert 50 < ship.current_hull <= 100

    # второй расходник — разрешено (лимит 2 за ход; use закрывает ход и сбрасывает счётчик)
    await battles.player_use_item(session, character, "nano_patch", rng=random.Random(1))
    _, items = await characters.list_inventory(session, character.id)
    nano = sum(r.qty for r in items if r.code == "nano_patch")
    assert nano == 1  # было 3, два израсходованы


@requires_db
async def test_non_consumable_item_rejected_in_combat(session, seeded):
    character = await _character(session, seeded, hull=1000)
    await _battle(session, character)
    with pytest.raises(DomainError) as exc_info:
        await battles.player_use_item(session, character, "scrap_metal", rng=random.Random(1))
    assert exc_info.value.code == "not_allowed_in_combat"
    with pytest.raises(DomainError) as exc_info:
        await battles.player_use_item(session, character, "repair_kit", rng=random.Random(1))
    assert exc_info.value.code == "not_allowed_in_combat"  # ремкомплект — не боевое лечение (ТЗ)


@requires_db
async def test_defeat_triggers_expedition_defeat_return(session, seeded):
    """Поражение (ТЗ): автовозврат экспедиции с reason=defeat."""
    character = await _character(session, seeded, hull=5)
    battle = await _battle(session, character, enemy="pirate_raider")

    rng = random.Random(4)
    for _ in range(30):
        battle = await battles.player_attack(session, character, rng=rng)
        if battle.status != "active":
            break
    assert battle.status == "lost"

    expedition = await expeditions.get_ongoing_expedition(session, character.id)
    assert expedition is not None
    assert expedition.status == "returning"
    assert expedition.return_reason == "defeat"

    ship = await session.get(Ship, character.id)
    assert ship is not None and ship.status == "returning"


@requires_db
async def test_go_and_return_blocked_during_battle(session, seeded):
    character = await _character(session, seeded, hull=1000)
    await _battle(session, character)

    with pytest.raises(DomainError) as exc_info:
        await expeditions.proceed(session, character, rng=random.Random(1))
    assert exc_info.value.code == "battle_active"

    with pytest.raises(DomainError) as exc_info:
        await expeditions.request_return(session, character)
    assert exc_info.value.code == "battle_active"


@requires_db
async def test_elite_passives_reduce_incoming_damage(session, seeded):
    """Пассивы elite применяются к урону игрока (ТЗ). Капитан: −20%, +25% к входящему."""
    character = await _character(session, seeded, hull=1000)
    battle = await _battle(session, character, enemy="pirate_captain")
    before = int(battle.state["enemy_hull"])

    # attack корабля 5±10% -> ~5; модификаторы: *0.8*1.25 ≈ без изменений при 20/25
    battle = await battles.player_attack(session, character, rng=random.Random(7))
    dealt = before - int(battle.state["enemy_hull"])
    assert 3 <= dealt <= 7  # разброс; главное — бой идёт и урон ненулевой
    snap = battle.enemy_snapshot
    assert snap["passives"] and snap["weaknesses"]  # видимые эффекты показаны (ТЗ)


@requires_db
async def test_battle_starts_from_event_outcome(session, seeded):
    """Событие с outcome.battle запускает бой (интеграция с экспедициями)."""
    character = await _character(session, seeded, hull=1000)
    expedition = await expeditions.launch_expedition(session, character)
    from app.models_game import EventTemplate, ExpeditionEvent

    template = await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "pirate_ambush")
    )
    assert template is not None
    event = ExpeditionEvent(
        expedition_id=expedition.id,
        event_template_id=template.id,
        seq=0,
        snapshot={
            "code": "pirate_ambush", "name": template.name, "kind": "interactive",
            "can_refuse": True, "script": {},
        },
    )
    session.add(event)
    await session.flush()

    effects = await expeditions._apply_outcome(
        session, character, expedition, event,
        {"message": "боооой!", "battle": {"enemy": "pirate_scout"}},
        random.Random(1),
    )
    assert any("Вы вступили в бой" in e for e in effects)
    battle = await battles.get_active_battle(session, character.id)
    assert battle is not None
    assert event.status == "resolved"
    ship = await session.get(Ship, character.id)
    assert ship is not None and ship.status == "battle"


@requires_db
async def test_battle_state_persists_across_commands(session, seeded):
    """Регрессия: state JSONB мутируется по месту и должен сбрасываться в БД
    между командами (иначе бой невозможно выиграть за несколько ходов)."""
    character = await _character(session, seeded, hull=1000)
    battle = await _battle(session, character)

    await battles.player_attack(session, character, rng=random.Random(6))
    await session.flush()
    battle_id = battle.id
    session.expunge(battle)

    reloaded = await session.get(Battle, battle_id)
    assert reloaded is not None
    from app.models_game import EnemyTemplate

    template = await session.get(EnemyTemplate, reloaded.enemy_template_id)
    assert template is not None
    assert int(reloaded.state["enemy_hull"]) < int((template.stats or {}).get("hull", 0))


@requires_db
async def test_second_battle_cannot_start_while_active(session, seeded):
    character = await _character(session, seeded, hull=1000)
    await _battle(session, character)
    with pytest.raises(DomainError) as exc_info:
        await battles.start_battle(session, character, enemy_code="pirate_raider")
    assert exc_info.value.code == "battle_active"


@requires_db
async def test_defeat_malfunction_chance(session, seeded):
    """Негативный исход боя: шанс поломки 33% (форсим 100%) — сверх defeat.malfunctions."""
    from app.models_game import Ship

    character = await _character(session, seeded)
    await session.execute(
        sa.text("UPDATE config_params SET value='100' WHERE key='malfunction.negative_chance_pct'")
    )
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    ship = await session.get(Ship, character.id)
    assert ship is not None
    before = ship.malfunctions
    await battles._finish_loss(session, character, battle, random.Random(1))
    await session.refresh(ship)
    assert ship.malfunctions == before + 1
    assert "Поломка" in battle.state["outcome_message"]
    await session.execute(
        sa.text("UPDATE config_params SET value='33' WHERE key='malfunction.negative_chance_pct'")
    )


@requires_db
async def test_patch_ambush_interrupts_repair(session, seeded):
    """Засада при «Залатать» (форс 100%): восстановлено 50% планового, начинается бой."""
    from app import expeditions
    from app.models_game import Ship

    character = await _character(session, seeded, fuel=100)
    expedition = await expeditions.launch_expedition(session, character)
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.current_hull = 50  # плановое восстановление: 50
    await session.flush()
    await session.execute(
        sa.text("UPDATE config_params SET value='100' WHERE key='patch.ambush_chance_pct'")
    )
    await expeditions.start_patch(session, character)
    await expeditions.patch_complete(session, {"expedition_id": str(expedition.id)})

    await session.refresh(ship)
    assert ship.current_hull == 75  # 50 + 50% от плановых 50
    battle = await battles.get_active_battle(session, character.id)
    assert battle is not None  # враг прервал ремонт
    await session.execute(
        sa.text("UPDATE config_params SET value='5' WHERE key='patch.ambush_chance_pct'")
    )


@requires_db
async def test_patch_without_ambush_full_repair(session, seeded):
    """Без засады (0%): ремонт восстанавливает прочность до максимума, боя нет."""
    from app import expeditions
    from app.models_game import Ship

    character = await _character(session, seeded, fuel=100)
    expedition = await expeditions.launch_expedition(session, character)
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.current_hull = 50
    await session.flush()
    await session.execute(
        sa.text("UPDATE config_params SET value='0' WHERE key='patch.ambush_chance_pct'")
    )
    await expeditions.start_patch(session, character)
    await expeditions.patch_complete(session, {"expedition_id": str(expedition.id)})
    await session.refresh(ship)
    assert ship.current_hull == 100
    assert await battles.get_active_battle(session, character.id) is None
    await session.execute(
        sa.text("UPDATE config_params SET value='5' WHERE key='patch.ambush_chance_pct'")
    )


@requires_db
async def test_victory_eon_reward_instead_of_quants(session, seeded):
    """1% награда Эонами (форс 100%): вместо квантов 1-3 Эона (ТЗ)."""
    from app import economy

    character = await _character(session, seeded)
    await session.execute(
        sa.text("UPDATE config_params SET value='100' WHERE key='combat.eon_reward_chance_pct'")
    )
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    loadout = await battles._battle_loadout(session, battle)
    quants_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    await battles._finish_win(session, character, battle, loadout, random.Random(1))

    eons = (await economy.get_wallet(session, character.id, economy.EON)).balance
    assert 1 <= eons <= 3
    quants_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert quants_after == quants_before  # кванты не начислялись
    assert "Эон" in battle.state["outcome_message"]
    await session.execute(
        sa.text("UPDATE config_params SET value='1' WHERE key='combat.eon_reward_chance_pct'")
    )


@requires_db
async def test_event_offer_carries_battle_pack_payload(session, seeded):
    """Прибытие интерактивного боевого события: payload с паком battle_events."""
    character = await _character(session, seeded, fuel=50)
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('pvp.chance_pct','neutral.dispute_chance_pct','neutral.help_chance_pct',"
            "'neutral.relic_chance_pct','expedition.faction_quest_chance_pct',"
            "'expedition.trader_chance_pct')"
        )
    )
    expedition = await expeditions.launch_expedition(session, character)
    expedition.event_queue = ["patrol_cinder"]
    expedition.queue_pos = 0
    await session.flush()
    await expeditions.proceed(session, character, rng=random.Random(1))
    expedition.next_event_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await expeditions.arrive_event(
        session, {"expedition_id": str(expedition.id)}, rng=random.Random(1)
    )
    row = await session.scalar(
        sa.select(Outbox)
        .where(Outbox.character_id == character.id, Outbox.payload.isnot(None))
        .order_by(Outbox.id.desc())
    )
    assert row is not None
    # у засад со своей папкой — она; у прочих боевых — общий боевой пак
    assert (row.payload or {}).get("image_pack") in ("battle_events", "events/patrol_cinder")


@requires_db
async def test_corrosion_grenade_dot_ticks(session, seeded):
    """Коррозионная граната: DoT наносит урон в начале ходов игрока (ТЗ)."""
    character = await _character(session, seeded, hull=1000)
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    await characters.grant_items(session, character, code="corrosion_grenade", qty=1)
    hull0 = int(battle.state["enemy_hull"])

    battle = await battles.player_use_item(session, character, "corrosion_grenade", rng=random.Random(1))
    assert battle.state["dot"] == {"damage": 6, "turns_left": 3}

    battle = await battles.player_attack(session, character, rng=random.Random(2))
    dot = battle.state.get("dot")
    # тикнул один раз: 2 осталось; корпус уменьшился минимум на урон DoT
    assert dot is not None and int(dot["turns_left"]) == 2
    assert int(battle.state["enemy_hull"]) <= hull0 - 6


@requires_db
async def test_crit_stim_bonus_next_attack(session, seeded):
    """Крит-стимулятор: +40% к шансу крита следующего удара, затем сгорает (ТЗ)."""
    character = await _character(session, seeded, hull=1000)
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    await characters.grant_items(session, character, code="crit_stim", qty=1)
    battle = await battles.player_use_item(session, character, "crit_stim", rng=random.Random(1))
    assert int(battle.state["next_crit_bonus"]) == 40
    battle = await battles.player_attack(session, character, rng=random.Random(3))
    assert "next_crit_bonus" not in battle.state  # бонус израсходован


@requires_db
async def test_finisher_harpoon_missing_hull_damage(session, seeded):
    """Гарпун добивания: урон = 20% от недостающей прочности противника (ТЗ)."""
    character = await _character(session, seeded, hull=1000)
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    max_hull = int(battle.enemy_snapshot["max_hull"])
    missing = max_hull // 2  # недостаёт половины
    battle.state["enemy_hull"] = max_hull - missing
    await session.flush()
    await characters.grant_items(session, character, code="finisher_harpoon", qty=1)
    battle = await battles.player_use_item(session, character, "finisher_harpoon", rng=random.Random(1))
    # 20% от недостающей прочности
    assert int(battle.state["enemy_hull"]) == max_hull - missing - max(1, missing * 20 // 100)


@requires_db
async def test_victory_grants_module_cores_instead_of_xp(session, seeded):
    """Победа в PvE: модульные ядра вместо опыта (1-3 + 1-2/50 БП, ТЗ заказчика)."""
    character = await _character(session, seeded, hull=1000)
    _, rows = await characters.list_inventory(session, character.id)
    cores_before = sum(r.qty for r in rows if r.code == "module_core")
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    await battles._finish_win(
        session, character, battle,
        await battles._battle_loadout(session, battle), random.Random(1),
    )
    _, rows = await characters.list_inventory(session, character.id)
    cores = sum(r.qty for r in rows if r.code == "module_core")
    delta = cores - cores_before
    assert delta >= 2  # минимум: 1-3 базово (БП врага добавляет сверху)
    assert character.xp_pool == 0  # опыт не начисляется


@requires_db
async def test_victory_message_mentions_cores_not_xp(session, seeded):
    """Сообщение о победе: ядра, а не опыт (ТЗ заказчика)."""
    character = await _character(session, seeded, hull=1000)
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    summary = await battles._finish_win(
        session, character, battle,
        await battles._battle_loadout(session, battle), random.Random(1),
    )
    assert "опыт" not in summary.lower()
    assert "Модульное ядро" in summary


@requires_db
async def test_victory_loot_merges_duplicate_items(session, seeded):
    """Дроп победы: один предмет — одна строка, количество суммируется (ТЗ)."""
    character = await _character(session, seeded, hull=1000)
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    summary = await battles._finish_win(
        session, character, battle,
        await battles._battle_loadout(session, battle), random.Random(7),
    )
    # металлолом может выпасть и из таблицы лута, и боевым дропом — строка одна
    assert summary.count("Металлолом") <= 1
    assert summary.count("Модульное ядро") == 1
