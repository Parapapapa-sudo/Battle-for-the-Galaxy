"""Репутация у фракций: стадии, источники (убийства/события), вступление, виды фракций."""
import random
import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import battles, characters, expeditions, reputation
from app.models_game import Character, Expedition, Faction, Reputation, Ship
from core.errors import DomainError
from tests.conftest import requires_db


async def _character(session, seeded, faction: str = "azimuth") -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    return await characters.create_character(
        session, account_id=account.id, name=f"Реп{uuid.uuid4().hex[:6]}", faction_code=faction
    )


async def _rep(session, character, faction_code: str) -> int | None:
    faction = await session.scalar(sa.select(Faction).where(Faction.code == faction_code))
    assert faction is not None
    row = await session.get(Reputation, (character.id, faction.id))
    return row.value if row else None


@requires_db
async def test_trader_offer_flow(session, seeded):
    """Торговец: только при репутации > 0; товар с порогом репутации; покупка."""
    character = await _character(session, seeded)
    expedition = await _expedition(session, character)
    # без репутации торговец не приходит
    assert (
        await expeditions._offer_trader(session, character, expedition, random.Random(1), "ru")
        is None
    )

    # репутация с Пиратами > 0 → торговец появляется, товары с порогами в кнопках
    await reputation.grant(session, character, "pirates", 100)
    event = await expeditions._offer_trader(session, character, expedition, random.Random(1), "ru")
    assert event is not None
    assert "Торговец" in event.snapshot["name"]
    choices = event.snapshot["script"]["choices"]
    assert len(choices) == 3  # сиды пиратов: 3 товара
    assert any("нужно" in c["text"] for c in choices)  # дорогие — с требованием стадии

    # покупка доступного товара: списание квантов и выдача
    from app import economy

    await economy.credit(session, character, economy.QUANT, 500, reason="test")
    cheap = next(c for c in choices if c["outcome"]["trader"]["min_rep"] == 0)
    line = await expeditions._trader_purchase(session, character, cheap["outcome"]["trader"])
    assert "Куплено" in line and "Нано-боты" in line
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    # 500 кредита + 200 за авто-принятое первое задание (вылет) − 150 покупка
    assert wallet.balance == 500 + 200 - 150

    # дорогой товар (превознесение) — отказ по репутации
    rare = next(c for c in choices if c["outcome"]["trader"]["min_rep"] == 50000)
    line = await expeditions._trader_purchase(session, character, rare["outcome"]["trader"])
    assert "отказал" in line and "Превознесение" in line


async def _expedition(session: AsyncSession, character: Character) -> Expedition:
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.fuel = 50
    await session.flush()
    return await expeditions.launch_expedition(session, character)


@requires_db
async def test_hostility_weight_and_enemy_pool(session, seeded):
    """Веса встреч: враждебная фракция — чаще, дружественная — реже (база PvP)."""
    scale = 10000
    assert reputation.hostility_weight(0, scale) == 1.0
    assert reputation.hostility_weight(-10000, scale) == 2.0
    assert reputation.hostility_weight(-50000, scale) == 6.0
    assert reputation.hostility_weight(10000, scale) == 0.5
    assert reputation.hostility_weight(50000, scale) < 0.2

    # пул врагов: выбор идёт через веса (детерминированный rng)
    character = await _character(session, seeded)
    picked = await reputation.pick_enemy_by_reputation(
        session, character, ["pirate_scout", "pirate_raider"], random.Random(1)
    )
    assert picked in ("pirate_scout", "pirate_raider")


@requires_db
async def test_faction_relations_propagation_and_stages(session, seeded):
    """Действия игрока двигают отношения его фракции с другими ОСНОВНЫМИ фракциями."""
    character = await _character(session, seeded, faction="helion")
    helion = await session.scalar(sa.select(Faction).where(Faction.code == "helion"))
    azimuth = await session.scalar(sa.select(Faction).where(Faction.code == "azimuth"))
    assert helion is not None and azimuth is not None

    # +репутация с azimuth → отношения helion↔azimuth растут
    await reputation.grant(session, character, "azimuth", 500)
    assert await reputation.relation_value(session, helion.id, azimuth.id) == 500
    # ещё игрок той же пары — накапливается (глобальные отношения)
    character2 = await _character(session, seeded, faction="helion")
    await reputation.grant(session, character2, "azimuth", -200)
    assert await reputation.relation_value(session, helion.id, azimuth.id) == 300

    # нейтральные фракции отношений не создают
    await reputation.grant(session, character, "pirates", -100)
    pirates = await session.scalar(sa.select(Faction).where(Faction.code == "pirates"))
    assert pirates is not None
    assert await reputation.relation_value(session, helion.id, pirates.id) == 0

    # стадии отношений
    cases = [
        (-5_000_000_001, "Война"),
        (-5_000_000_000, "Вражда"),
        (-100_000_000, "Неприязнь"),
        (0, "Нейтралитет"),
        (999_999, "Нейтралитет"),
        (1_000_000, "Торговля"),
        (100_000_000, "Партнёрство"),
        (1_000_000_000, "Доверие"),
        (5_000_000_000, "Союзничество"),
    ]
    for value, expected in cases:
        assert await reputation.relation_stage_label(session, value) == expected, value


@requires_db
async def test_faction_quest_offer_flow(session, seeded):
    """Посланник нейтральной фракции: 100% шанс (config) → предложение; принятие
    активирует квест; выполнение даёт награду и репутацию с фракцией."""
    from app.models_game import CharacterQuest, QuestTemplate

    character = await _character(session, seeded)
    # форсируем появление посланника
    from app.models import ConfigParam

    param = await session.get(ConfigParam, "expedition.faction_quest_chance_pct")
    if param is None:
        session.add(ConfigParam(key="expedition.faction_quest_chance_pct", value=100))
    else:
        param.value = 100
    await session.flush()

    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.fuel = 50
    await session.flush()
    expedition = await expeditions.launch_expedition(session, character)
    await expeditions.proceed(session, character, rng=random.Random(1))
    from datetime import UTC, datetime, timedelta

    await session.refresh(expedition)
    expedition.next_event_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await expeditions.arrive_event(
        session, {"expedition_id": str(expedition.id)}, rng=random.Random(1)
    )
    offered = await expeditions._current_offered_event(session, expedition)
    assert offered is not None
    assert offered.snapshot["code"] == "faction_quest_offer"
    assert "Посланник" in offered.snapshot["name"]

    # принимаем
    await expeditions.resolve_choice(session, character, "accept", rng=random.Random(1))
    active = (
        await session.execute(
            sa.select(QuestTemplate)
            .join(CharacterQuest, CharacterQuest.quest_id == QuestTemplate.id)
            .where(
                CharacterQuest.character_id == character.id,
                CharacterQuest.status == "active",
                QuestTemplate.kind == "faction",
            )
        )
    ).scalar_one_or_none()
    assert active is not None
    assert character.tracked_quest == active.code
    faction = await session.get(Faction, active.faction_id)
    assert faction is not None and faction.kind == "neutral"

    # выполняем цель квеста напрямую через track и проверяем награды
    from app import quests as quests_mod

    goal = active.objectives[0]
    for _ in range(int(goal.get("count", 1))):
        await quests_mod.track(
            session, character, str(goal["type"]), {"faction": goal.get("faction")}
        )
    state = await session.scalar(
        sa.select(CharacterQuest).where(
            CharacterQuest.character_id == character.id,
            CharacterQuest.quest_id == active.id,
        )
    )
    assert state is not None and state.status == "completed"
    # репутация из наград начислена своей фракции квеста
    rep = await _rep(session, character, faction.code)
    assert rep == 500


@requires_db
async def test_chain_quest_grants_own_faction_reputation(session, seeded):
    """Задания цепочки (Штаб) улучшают репутацию со своей фракцией (+250)."""
    character = await _character(session, seeded, faction="helion")
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.fuel = 50
    await session.flush()
    await expeditions.launch_expedition(session, character)  # цель tutorial_1
    assert await _rep(session, character, "helion") == 250  # quests.own_faction_rep


@requires_db
async def test_admin_enemy_editor(session, seeded):
    """Редактор врагов: создание с фракцией/репутацией, правка, защита от удаления."""
    from app import admin
    from app.models_game import AdminUser

    owner = await session.scalar(sa.select(AdminUser).where(AdminUser.login == "owner"))
    assert owner is not None

    created = await admin.create_content(session, owner, "enemy", {
        "code": "test_marauder", "name": "Тестовый мародёр", "category": "dangerous",
        "faction": "red_syndicate",
        "hull": 60, "damage": 10, "xp": 25,
        "reputation": {"red_syndicate": -40},
    })
    assert created["faction"] == "red_syndicate"
    assert created["reputation"]["red_syndicate"] == -40

    updated = await admin.update_content(session, owner, "enemy", "test_marauder", {
        "name": "Мародёр v2", "category": "elite", "faction": "pirates",
        "hull": 80, "damage": 12, "xp": 30,
        "reputation": {"pirates": -60},
    })
    assert updated["category"] == "elite" and updated["faction"] == "pirates"

    # валидация: кривая категория и stats без hull
    for bad in (
        {"name": "X", "category": "godlike", "hull": 1, "damage": 1},
        {"name": "X", "category": "normal", "hull": 0, "damage": 1},
    ):
        with pytest.raises(DomainError):
            await admin.create_content(session, owner, "enemy", {"code": "bad_e", **bad})

    # свободный враг удаляется
    result = await admin.delete_content(session, owner, "enemy", "test_marauder")
    assert result["mode"] == "hard"

    # враг, участвовавший в боях, — защищён от удаления
    fighter = await _character(session, seeded)
    await battles.start_battle(session, fighter, enemy_code="pirate_scout")
    with pytest.raises(DomainError) as exc_info:
        await admin.delete_content(session, owner, "enemy", "pirate_scout")
    assert exc_info.value.code == "bad_content" and "боях" in exc_info.value.message


@requires_db
async def test_stages_boundaries(session, seeded):
    """Границы стадий: ненависть < -10000 ≤ враждебность < 0 ≤ нейтралитет < 10000 ≤
    дружелюбие < 50000 ≤ превознесение."""
    cases = [
        (-10001, "Ненависть"),
        (-10000, "Враждебность"),
        (-1, "Враждебность"),
        (0, "Нейтралитет"),
        (9999, "Нейтралитет"),
        (10000, "Дружелюбие"),
        (49999, "Дружелюбие"),
        (50000, "Превознесение"),
    ]
    for value, expected in cases:
        assert await reputation.stage_label(session, value) == expected, value


@requires_db
async def test_join_sets_own_and_penalizes_other_main_factions(session, seeded):
    """Вступление: своя фракция — start_value, остальные MAIN — штраф, нейтральных нет."""
    character = await _character(session, seeded, faction="helion")
    assert await _rep(session, character, "helion") == 0
    for other in ("azimuth", "cinder", "lumen"):
        assert await _rep(session, character, other) == -1000  # faction.join_penalty
    assert await _rep(session, character, "pirates") is None  # нейтральные — с нуля


@requires_db
async def test_neutral_faction_not_joinable(session, seeded):
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    with pytest.raises(DomainError) as exc_info:
        await characters.create_character(
            session, account_id=account.id, name=f"Пират{uuid.uuid4().hex[:5]}",
            faction_code="pirates",
        )
    assert exc_info.value.code == "faction_not_joinable"


@requires_db
async def test_victory_grants_quants_and_item_drops(session, seeded):
    """Победа: всегда кванты (диапазон конфига) + дроп предметов по их % (админка)."""
    from app import economy
    from app.models_game import ItemTemplate

    character = await _character(session, seeded)
    # настраиваем предмет: 100% дроп в бою, 2 шт
    tpl = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == "trinium_ore"))
    assert tpl is not None
    tpl.battle_drop_weight = 100
    tpl.drop_qty_min = tpl.drop_qty_max = 2
    await session.flush()

    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.base_max_hull = 2000
    ship.current_hull = 2000
    await session.flush()
    before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance

    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    rng = random.Random(5)
    for _ in range(60):
        battle = await battles.player_attack(session, character, rng=rng)
        if battle.status != "active":
            break
    assert battle.status == "won"

    after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    assert 15 <= after - before <= 25  # combat.victory_quant_min/max
    _, items = await characters.list_inventory(session, character.id)
    trinium = sum(r.qty for r in items if r.code == "trinium_ore")
    assert trinium == 2  # гарантированный боевой дроп
    # строка наград содержит кванты
    outcome = str(battle.state.get("outcome_message", ""))
    assert "квантов" in outcome
    tpl.battle_drop_weight = 0  # откат
    await session.flush()


@requires_db
async def test_enemy_kill_grants_reputation(session, seeded):
    """Победа над пиратом снижает репутацию с Пиратами (enemy.reputation)."""
    character = await _character(session, seeded)
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.base_max_hull = 2000
    ship.current_hull = 2000
    await session.flush()
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    rng = random.Random(5)
    for _ in range(60):
        battle = await battles.player_attack(session, character, rng=rng)
        if battle.status != "active":
            break
    assert battle.status == "won"
    assert await _rep(session, character, "pirates") == -25  # scout: -25


@requires_db
async def test_event_outcome_reputation(session, seeded):
    """Исход события может давать/отнимать репутацию (outcome.reputation)."""
    character = await _character(session, seeded)
    result = await reputation.grant(session, character, "veil_keepers", 150)
    assert result is not None
    name, value = result
    assert name == "Хранители завесы" and value == 150
    lines = await reputation.apply_deltas(session, character, {"red_syndicate": -300})
    assert lines and "Красный синдикат" in lines[0]
    assert await _rep(session, character, "red_syndicate") == -300
    # стадия в строке профиля
    block = await reputation.describe_reputations(session, character)
    assert "Хранители завесы" in block and "Нейтралитет" in block
    assert "Враждебность" in block  # red_syndicate -300


@requires_db
async def test_faction_quest_counts_only_target_faction(session, seeded):
    """Квест «победить N кораблей фракции X»: враги других фракций не считаются."""
    from app.models_game import CharacterQuest, QuestTemplate

    character = await _character(session, seeded)
    quest = await session.scalar(
        sa.select(QuestTemplate).where(QuestTemplate.code == "faction_quest_helios")
    )
    assert quest is not None
    objective = quest.objectives[0]
    assert objective.get("faction") == "pirates"
    session.add(
        CharacterQuest(character_id=character.id, quest_id=quest.id, status="active")
    )
    character.tracked_quest = quest.code
    await session.flush()

    # бой с кораблём Гелиоса (не пират) — прогресса нет
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.base_max_hull = 2000
    ship.current_hull = 2000
    await session.flush()
    battle = await battles.start_battle(session, character, enemy_code="solar_scout")
    await battles._finish_win(
        session, character, battle, await battles._battle_loadout(session, battle),
        random.Random(1),
    )
    state = await session.scalar(
        sa.select(CharacterQuest).where(
            CharacterQuest.character_id == character.id,
            CharacterQuest.quest_id == quest.id,
        )
    )
    assert state is not None and int(state.progress.get("0", 0)) == 0

    # бой с пиратом — прогресс засчитан
    battle = await battles.start_battle(session, character, enemy_code="pirate_scout")
    await battles._finish_win(
        session, character, battle, await battles._battle_loadout(session, battle),
        random.Random(1),
    )
    await session.refresh(state)
    assert int(state.progress.get("0", 0)) == 1
