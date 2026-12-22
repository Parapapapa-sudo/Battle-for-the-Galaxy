"""Контент-спринт: новые события (конвой, груз, обломки, зонд, пари,
попутчик, инспекция, аномалия, микрометеориты)."""
import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from app import characters, economy, expeditions
from app.models_game import Character, ExpeditionEvent
from tests.conftest import requires_db

NEW_CODES = [
    "convoy_under_attack",
    "abandoned_cargo",
    "caravan_wreckage",
    "lost_probe",
    "captains_bet",
    "hitchhiker",
    "customs_inspection",
    "gravity_anomaly",
    "micrometeor_stream",
]


async def _character(session, seeded) -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session,
        account_id=account.id,
        name=f"Тестер{uuid.uuid4().hex[:6]}",
        faction_code="azimuth",
    )
    await session.flush()
    return character


async def _forced_event(
    session, character, code: str, seed: int = 1
) -> ExpeditionEvent:
    expedition = await expeditions.launch_expedition(session, character)
    expedition.event_queue = [code]
    expedition.queue_pos = 0
    await session.execute(
        sa.text(
            "UPDATE config_params SET value='0' WHERE key IN "
            "('pvp.chance_pct','neutral.dispute_chance_pct','neutral.help_chance_pct',"
            "'neutral.relic_chance_pct','expedition.faction_quest_chance_pct',"
            "'expedition.trader_chance_pct','expedition.fuel_cache_low_pct',"
            "'expedition.fuel_cache_critical_pct','extra.container_chance_pct',"
            "'extra.black_market_chance_pct','extra.deep_vein_chance_pct',"
            "'extra.refugee_chance_pct','extra.ghost_ship_chance_pct',"
            "'extra.casino_chance_pct','extra.jettison_chance_pct','extra.prism_chance_pct',"
            "'war.convoy_chance_pct',"
            "'war.provocation_chance_pct')"
        )
    )
    # жилы подменяют автоматические события — для детерминизма убираем их шанс
    await session.execute(sa.text("UPDATE item_templates SET drop_weight = 0"))
    await session.flush()
    await expeditions.proceed(session, character, rng=random.Random(seed))
    expedition.next_event_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.flush()
    await expeditions.arrive_event(
        session, {"expedition_id": str(expedition.id)}, rng=random.Random(seed)
    )
    event = await session.scalar(
        sa.select(ExpeditionEvent)
        .where(ExpeditionEvent.expedition_id == expedition.id)
        .order_by(ExpeditionEvent.seq.desc())
        .limit(1)
    )
    assert event is not None and event.snapshot["code"] == code
    result: ExpeditionEvent = event
    return result


@requires_db
@pytest.mark.parametrize("code", NEW_CODES)
async def test_new_event_arrives(session, seeded, code: str):
    """Каждое новое событие прибывает и имеет валидный снапшот."""
    character = await _character(session, seeded)
    event = await _forced_event(session, character, code)
    assert event.snapshot["name"]
    assert event.status == "offered" or event.status == "resolved"


@requires_db
async def test_captains_bet_quant_transfer(session, seeded):
    """Пари капитана: кванты уходят/приходят по исходу (ТЗ)."""
    character = await _character(session, seeded)
    event = await _forced_event(session, character, "captains_bet")
    wallet_before = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    wallet_after = (await economy.get_wallet(session, character.id, economy.QUANT)).balance
    delta = wallet_after - wallet_before
    assert delta in (200, -100)  # выигрыш или ставка
    await session.refresh(event)
    assert event.status == "resolved"


@requires_db
async def test_hitchhiker_wallet_never_below_zero(session, seeded):
    """Вор-попутчик не уводит кошелёк ниже нуля (ТЗ).

    Автоматическое событие разрешается при прибытии; прогоняем разные сиды,
    пока не выпадет вор (шанс 0.25), и проверяем инвариант баланса.
    """
    thief_seen = False
    for attempt in range(40):
        character = await _character(session, seeded)
        event = await _forced_event(session, character, "hitchhiker", seed=attempt)
        assert event.status == "resolved"
        wallet = await economy.get_wallet(session, character.id, economy.QUANT)
        assert wallet.balance >= 0, "кошелёк ушёл в минус"
        effects = " ".join((event.resolution or {}).get("effects") or [])
        message = str(((event.resolution or {}).get("outcome") or {}).get("message", ""))
        if "вором" in message or "вором" in effects:
            thief_seen = True
            assert "кванты -" in effects  # списание отражено
    assert thief_seen, "вор не выпал за 40 попыток — проверьте шансы события"


@requires_db
async def test_customs_inspection_refuse_reputation(session, seeded):
    """Отказ от досмотра: минус репутация с Конкордатом (ТЗ)."""
    from app.models_game import Faction, Reputation

    character = await _character(session, seeded)
    event = await _forced_event(session, character, "customs_inspection")
    faction = await session.scalar(sa.select(Faction).where(Faction.code == "helion"))
    before = await session.get(Reputation, (character.id, faction.id))
    before_value = int(before.value) if before else 0
    await expeditions.resolve_choice(session, character, "2", rng=random.Random(1))
    await session.refresh(event)
    assert event.status == "resolved"
    row = await session.get(Reputation, (character.id, faction.id))
    assert row is not None and int(row.value) == before_value - 150


@requires_db
async def test_caravan_wreckage_search_flow(session, seeded, bus):
    """Обломки каравана: выбор открывает мини-игру «Поиск»."""
    character = await _character(session, seeded)
    event = await _forced_event(session, character, "caravan_wreckage")
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    await session.refresh(event)
    state = (event.resolution or {}).get("search")
    assert state is not None and int(state["attempts_left"]) == 3


@requires_db
async def test_convoy_battle_grants_reputation(session, seeded):
    """Конвой: бой начинается, репутация с Красным синдикатом начислена (ТЗ)."""
    from app import battles
    from app.models_game import Faction, Reputation

    character = await _character(session, seeded)
    await _forced_event(session, character, "convoy_under_attack")
    faction = await session.scalar(sa.select(Faction).where(Faction.code == "red_syndicate"))
    before = await session.get(Reputation, (character.id, faction.id))
    before_value = int(before.value) if before else 0
    await expeditions.resolve_choice(session, character, "1", rng=random.Random(1))
    battle = await battles.get_active_battle(session, character.id)
    assert battle is not None  # бой начался
    row = await session.get(Reputation, (character.id, faction.id))
    assert row is not None and int(row.value) == before_value + 150


@requires_db
async def test_travel_texts_pool_from_config(session, seeded, monkeypatch):
    """Экран путешествия: текст выбирается из пула travel.texts (ТЗ)."""
    from app.models import ConfigParam

    param = await session.get(ConfigParam, "travel.texts")
    if param is None:
        session.add(ConfigParam(key="travel.texts", value=["Текст А.", "Текст Б."]))
    else:
        param.value = ["Текст А.", "Текст Б."]
    await session.flush()

    from app.expeditions import describe_travel

    character = await _character(session, seeded)
    expedition = await expeditions.launch_expedition(session, character)
    seen = set()
    for _ in range(30):
        text = await describe_travel(session, character, expedition)
        seen.add(text.split("\n\n")[0])
    assert seen == {"Текст А.", "Текст Б."}


@requires_db
async def test_event_image_pack_per_event_code(session, seeded):
    """Не боевые события: пак картинки = events/<код> при наличии файлов (ТЗ)."""
    import asyncio
    from pathlib import Path

    from app.expeditions import event_image_pack

    specific_dir = Path("assets/images/events/captains_bet")

    def _setup_probe() -> bool:
        specific_dir.mkdir(parents=True, exist_ok=True)
        has_images = any(
            p.suffix in (".jpg", ".jpeg", ".png", ".gif") for p in specific_dir.iterdir()
        )
        if not has_images:
            (specific_dir / "probe_pack_test.txt").write_text("x", encoding="utf-8")
        return not has_images

    def _cleanup() -> None:
        (specific_dir / "probe_pack_test.txt").unlink(missing_ok=True)

    created = await asyncio.to_thread(_setup_probe)
    try:
        snap_missing = {"code": "totally_missing_event", "script": {"choices": [
            {"key": "1", "text": "x", "outcome": {"message": "y"}},
        ]}}
        snap_battle = {"code": "missing_battle_event", "script": {"choices": [
            {"key": "1", "text": "x", "outcome": {"battle": {"enemy": "pirate_scout"}}},
        ]}}
        assert event_image_pack(snap_missing) == "events"
        # у заполненных событий своя папка в приоритете (картинки заказчика)
        assert event_image_pack({"code": "captains_bet", "script": {}}) == "events/captains_bet"
        assert event_image_pack({"code": "solar_storm", "script": {}}) == "events/solar_storm"
        assert event_image_pack(snap_battle) == "battle_events"
    finally:
        if created:
            await asyncio.to_thread(_cleanup)
