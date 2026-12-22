"""Этап 6: крафт (материалы, слоты, таймеры, отмена, «Ожидает получения») и склад."""
import uuid
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, crafting, expeditions
from app.bus import CommandBus
from app.models import Outbox, Timer
from app.models_game import Character, Ship
from app.timer_handlers import build_timer_handlers
from core.errors import DomainError
from tests.conftest import requires_db


async def _character(session, seeded, scrap: int = 0, fuel: int = 50) -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    character = await characters.create_character(
        session, account_id=account.id, name=f"Тестер{uuid.uuid4().hex[:6]}", faction_code="azimuth"
    )
    character.hall = "workshop"  # крафт и оснащение — только в Мастерской
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.fuel = fuel
    if scrap:
        await characters.grant_items(session, character, code="scrap_metal", qty=scrap, allow_loss=True)
        # дюрасталь для рецепта ремкомплекта (ТЗ: редкий материал в крафте)
        await characters.grant_items(
            session, character, code="durastal", qty=max(1, scrap // 5), allow_loss=True
        )
    await session.flush()
    return character


async def _backdate_job(session: AsyncSession, job) -> None:
    """Ускорение заказа: job и его таймер в прошлое."""
    job.finishes_at = datetime.now(UTC) - timedelta(seconds=1)
    await session.execute(
        sa.update(Timer)
        .where(Timer.type == "craft_done", Timer.payload["job_id"].astext == str(job.id))
        .values(fires_at=job.finishes_at)
    )
    await session.flush()


async def _run_due(session: AsyncSession, bus: CommandBus | None = None) -> int:
    bus = bus or CommandBus()
    handlers = await build_timer_handlers()
    return await bus.run_due_timers(timer_handlers=handlers, session=session)


@requires_db
async def test_start_craft_consumes_materials_and_schedules_timer(session, seeded):
    character = await _character(session, seeded, scrap=10)
    job = await crafting.start_craft(session, character, "craft_repair_kit")
    assert job is not None

    assert job.status == "running"
    assert job.finishes_at > datetime.now(UTC)
    _, items = await characters.list_inventory(session, character.id)
    scrap = sum(r.qty for r in items if r.code == "scrap_metal")
    assert scrap == 20 - 10  # стартовые 10 + выданные 10, списано 10 (рецепт 0079)

    timer = await session.scalar(
        sa.select(Timer).where(Timer.type == "craft_done", Timer.status == "pending")
    )
    assert timer is not None and timer.payload["job_id"] == str(job.id)


@requires_db
async def test_craft_missing_materials_nothing_consumed(session, seeded):
    character = await _character(session, seeded)
    await characters.remove_items(session, character, code="scrap_metal", qty=10)  # стартовый лом убран
    with pytest.raises(DomainError) as exc_info:
        await crafting.start_craft(session, character, "craft_nano_patch")
    assert exc_info.value.code == "missing_materials"
    assert "scrap_metal" in exc_info.value.message
    _, items = await characters.list_inventory(session, character.id)
    assert sum(r.qty for r in items if r.code == "scrap_metal") == 0  # ничего не списано (ТЗ)


@requires_db
async def test_craft_materials_tiers_and_component_chain(session, seeded):
    """Материалы: градация дропа по редкости; компоненты крафтятся из базовых."""
    from app import crafting
    from app.models_game import ItemTemplate

    # легендарные — самый редкий дроп (1%), обычные заметно чаще
    async def dw(code: str) -> int:
        tpl = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == code))
        assert tpl is not None
        return int(tpl.drop_weight)

    assert await dw("null_metal") == 1
    assert await dw("trinium_ore") == 1  # «особенно триниевая» — редчайшая
    assert await dw("durastal") > await dw("titanostal") > await dw("null_metal")
    assert await dw("cobalt_ore") > await dw("osmium_ore")

    # цепочка компонентов: руда+кристалл → микросхемы; микросхемы+… → процессор
    character = await _character(session, seeded)
    character.hall = "workshop"
    await session.flush()
    await characters.grant_items(session, character, code="cobalt_ore", qty=8, allow_loss=True)
    await characters.grant_items(session, character, code="energy_crystal", qty=4, allow_loss=True)
    await characters.grant_items(session, character, code="psi_crystal", qty=1, allow_loss=True)
    await characters.grant_items(session, character, code="osmium_ore", qty=1, allow_loss=True)

    job = await crafting.start_craft(session, character, "craft_microchips", qty=3)
    assert job is not None  # компоненты — за время (не мгновенный крафт)
    await _backdate_job(session, job)
    await _run_due(session)
    _, items = await characters.list_inventory(session, character.id)
    chips = sum(r.qty for r in items if r.code == "microchips")
    assert chips == 3

    job = await crafting.start_craft(session, character, "craft_quantum_processor")
    assert job is not None


@requires_db
async def test_refuel_price_cooldown_and_subscription(session, seeded):
    """Заправка: полный бак за 500 квантов, кулдаун 2ч; подписка делит его на 2."""
    from datetime import UTC, datetime, timedelta

    from app import economy, market
    from app.models_game import Subscription

    character = await _character(session, seeded)  # hall=workshop, топливо 50 из 100
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.fuel = 10
    await economy.credit(session, character, economy.QUANT, 1000, reason="test")
    await session.flush()

    # полный бак заправлять нельзя
    ship.fuel = 100
    await session.flush()
    with pytest.raises(DomainError) as exc_info:
        await crafting.refuel(session, character)
    assert exc_info.value.code == "fuel_full"

    # заправка: −500 квантов, бак полный, кулдаун запущен
    ship.fuel = 10
    await session.flush()
    fuel, cap = await crafting.refuel(session, character)
    assert (fuel, cap) == (100, 100)
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    assert wallet.balance == 500
    with pytest.raises(DomainError) as exc_info:
        await crafting.refuel(session, character)  # бак полон И кулдаун
    assert exc_info.value.code == "fuel_full"

    # кулдаун: 2 часа без подписки
    ship.fuel = 10
    character.last_refuel_at = datetime.now(UTC) - timedelta(hours=1)
    await session.flush()
    with pytest.raises(DomainError) as exc_info:
        await crafting.refuel(session, character)
    assert exc_info.value.code == "refuel_cooldown"

    # с подпиской кулдаун вдвое короче: час прошёл — можно
    session.add(
        Subscription(
            character_id=character.id,
            kind="sub_7",
            started_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(days=7),
        )
    )
    await session.flush()
    assert await market.has_active_subscription(session, character)
    fuel, _ = await crafting.refuel(session, character)
    assert fuel == 100

    # вне Мастерской заправка недоступна
    character.hall = "main"
    ship.fuel = 10
    character.last_refuel_at = None
    await session.flush()
    with pytest.raises(DomainError) as exc_info:
        await crafting.refuel(session, character)
    assert exc_info.value.code == "not_in_workshop"


@requires_db
async def test_craft_and_uninstall_require_workshop(session, seeded):
    """Крафт и снятие модулей недоступны вне Мастерской (ТЗ заказчика)."""
    character = await _character(session, seeded, scrap=10)
    character.hall = "main"
    await session.flush()
    with pytest.raises(DomainError) as exc_info:
        await crafting.start_craft(session, character, "craft_repair_kit")
    assert exc_info.value.code == "not_in_workshop"

    from app import modules

    await modules.install_module(session, character, "aim_computer")  # установка — можно где угодно в порту
    with pytest.raises(DomainError) as exc_info:
        await modules.uninstall_module(session, character, "aim_computer")
    assert exc_info.value.code == "not_in_workshop"

    character.hall = "workshop"
    await session.flush()
    await modules.uninstall_module(session, character, "aim_computer")  # в Мастерской — можно


@requires_db
async def test_craft_requires_port_and_slot(session, seeded):
    character = await _character(session, seeded, scrap=20)
    await crafting.start_craft(session, character, "craft_repair_kit")
    with pytest.raises(DomainError) as exc_info:  # 1 слот по умолчанию
        await crafting.start_craft(session, character, "craft_repair_kit")
    assert exc_info.value.code == "no_free_slot"

    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.fuel = 50
    await expeditions.launch_expedition(session, character)
    with pytest.raises(DomainError) as exc_info:
        await crafting.start_craft(session, character, "craft_repair_kit")
    assert exc_info.value.code == "not_in_port"


@requires_db
async def test_craft_completion_grants_result_via_timer(session, seeded, bus):
    character = await _character(session, seeded, scrap=10)
    job = await crafting.start_craft(session, character, "craft_repair_kit")
    assert job is not None
    await _backdate_job(session, job)
    await session.flush()

    assert await _run_due(session, bus) >= 1
    await session.refresh(job)
    assert job.status == "done"
    _, items = await characters.list_inventory(session, character.id)
    kits = sum(r.qty for r in items if r.code == "repair_kit")
    assert kits == 5 + 1  # стартовые 5 (ТЗ) + скрафченный

    texts = [m.text for m in (await session.scalars(sa.select(Outbox))).all()]
    assert any("Крафт завершён" in t for t in texts)


@requires_db
async def test_instant_craft_consumable_and_qty(session, seeded):
    """Расходники крафтятся мгновенно (без таймера/слота); крафт ×N списывает ×N."""
    character = await _character(session, seeded, scrap=10)
    # мгновенный: job=None, результат сразу, таймера нет (1 шт за крафт)
    job = await crafting.start_craft(session, character, "craft_nano_patch")
    assert job is None
    _, items = await characters.list_inventory(session, character.id)
    assert sum(r.qty for r in items if r.code == "nano_patch") == 3 + 1
    timer = await session.scalar(
        sa.select(Timer).where(Timer.type == "craft_done", Timer.status == "pending")
    )
    assert timer is None

    # мгновенный ×3: материалы ×3 (9 лома), результат ×3
    job = await crafting.start_craft(session, character, "craft_nano_patch", qty=3)
    assert job is None
    _, items = await characters.list_inventory(session, character.id)
    assert sum(r.qty for r in items if r.code == "nano_patch") == 4 + 3
    assert sum(r.qty for r in items if r.code == "scrap_metal") == 20 - 3 - 9

    # max_craftable: лома 8, рецепт ремкомплекта — 10 на шт → максимум 0
    _, items = await characters.list_inventory(session, character.id)
    owned = {r.code: r.qty for r in items}
    recipes = await crafting.list_recipes(session, character)
    kit = next(r for r in recipes if r["code"] == "craft_repair_kit")
    assert crafting.max_craftable(kit["materials"], owned) == 0

    # таймерный крафт: заказ с qty=1 (ремкомплект — «запчасти», за время; 10 лома)
    await characters.grant_items(session, character, code="scrap_metal", qty=2, allow_loss=True)
    job = await crafting.start_craft(session, character, "craft_repair_kit", qty=1)
    assert job is not None and job.qty == 1


@requires_db
async def test_craft_luck_crit_doubles_instant_result(session, seeded):
    """Удача ≥100 → крит гарантирован: мгновенный крафт выдаёт ×2 результата."""
    character = await _character(session, seeded, scrap=10)
    character.luck = 1000  # 1000% шанс крита → 100% срабатывание
    await session.flush()

    job = await crafting.start_craft(session, character, "craft_nano_patch")
    assert job is None
    _, items = await characters.list_inventory(session, character.id)
    assert sum(r.qty for r in items if r.code == "nano_patch") == 3 + 2  # база 1, крит ×2


async def test_craft_luck_crit_doubles_timed_result(session, seeded, bus):
    """Крит в таймерном крафте: job.crit=True, при завершении — ×2 результата."""
    character = await _character(session, seeded, scrap=10)
    character.luck = 1000
    await session.flush()

    job = await crafting.start_craft(session, character, "craft_repair_kit", qty=1)
    assert job is not None and job.crit is True

    await _backdate_job(session, job)
    await session.flush()
    assert await _run_due(session, bus) >= 1
    await session.refresh(job)
    assert job.status == "done"
    _, items = await characters.list_inventory(session, character.id)
    assert sum(r.qty for r in items if r.code == "repair_kit") == 5 + 2  # старт 5 + крит ×2


async def test_craft_result_goes_to_waiting_when_full(session, seeded, bus):
    """Результат таймера при полном инвентаре — в «Ожидает получения», не теряется (ТЗ)."""
    character = await _character(session, seeded)
    # материалы с запасом: после старта крафта стеки не освобождают слоты
    await characters.grant_items(session, character, code="cobalt_ore", qty=3)
    await characters.grant_items(session, character, code="energy_crystal", qty=2)
    # добиваем инвентарь ломом до всех 30 слотов
    await characters.grant_items(session, character, code="scrap_metal", qty=3000, allow_loss=True)
    _, check = await characters.list_inventory(session, character.id)
    assert len(check) == 30  # инвентарь полон
    job = await crafting.start_craft(session, character, "craft_microchips")  # нового предмета нет
    assert job is not None
    await _backdate_job(session, job)

    await _run_due(session, bus)
    await session.refresh(job)
    assert job.status == "done"

    _, waiting_items = await characters.list_inventory(session, character.id, kind="waiting")
    chips = sum(r.qty for r in waiting_items if r.code == "microchips")
    assert chips == 1  # результат в разделе ожидания (ТЗ)


@requires_db
async def test_waiting_auto_flushes_when_space_freed(session, seeded):
    """При освобождении места предметы из waiting автоматически возвращаются (ТЗ)."""
    character = await _character(session, seeded)
    await characters.grant_items(session, character, code="scrap_metal", qty=3000, allow_loss=True)
    await characters.grant_items(session, character, code="nano_patch", qty=3, kind="waiting", allow_loss=True)
    _, ship_items = await characters.list_inventory(session, character.id)
    occupied = len(ship_items)
    assert occupied <= 30
    _, waiting_before = await characters.list_inventory(session, character.id, kind="waiting")
    assert sum(r.qty for r in waiting_before if r.code == "nano_patch") == 3

    # освобождаем слот: снимаем 1 полный стек лома
    await characters.remove_items(session, character, code="scrap_metal", qty=50)
    _, waiting_after = await characters.list_inventory(session, character.id, kind="waiting")
    _, ship_after = await characters.list_inventory(session, character.id)
    nano_ship = sum(r.qty for r in ship_after if r.code == "nano_patch")
    nano_waiting = sum(r.qty for r in waiting_after if r.code == "nano_patch")
    assert nano_ship + nano_waiting == 6  # 3 стартовых + 3 из waiting
    assert nano_ship > 3  # часть автоматически вернулась (ТЗ)


@requires_db
async def test_cancel_craft_partial_return_and_timer_cancelled(session, seeded, bus):
    character = await _character(session, seeded, scrap=10)
    job = await crafting.start_craft(session, character, "craft_repair_kit")  # 10 лома
    assert job is not None
    text = await crafting.cancel_craft(session, character, 1)
    await session.refresh(job)
    assert job.status == "cancelled"
    assert "5× Металлолом" in text  # 50% от 10; игроку — названия, не коды (ТЗ)

    _, items = await characters.list_inventory(session, character.id)
    assert sum(r.qty for r in items if r.code == "scrap_metal") == 20 - 10 + 5

    # таймер отменён — даже если бы сработал, эффекта нет
    assert await _run_due(session, bus) == 0
    timer = await session.scalar(
        sa.select(Timer).where(Timer.type == "craft_done", Timer.payload["job_id"].astext == str(job.id))
    )
    assert timer is not None and timer.status == "cancelled"


@requires_db
async def test_notifications_grouped_and_important_separate(session, seeded, bus):
    """Завершения объединяются в одно уведомление; важные — отдельно (ТЗ)."""
    character = await _character(session, seeded, scrap=20)
    character.craft_slots = 2  # два параллельных заказа для проверки группировки
    for code, qty in (("microchips", 3), ("psi_crystal", 1), ("osmium_ore", 1)):
        await characters.grant_items(session, character, code=code, qty=qty)
    await session.flush()
    kit_job = await crafting.start_craft(session, character, "craft_repair_kit")
    rare_job = await crafting.start_craft(session, character, "craft_quantum_processor")  # rare!
    assert kit_job is not None and rare_job is not None
    await _backdate_job(session, kit_job)
    await _backdate_job(session, rare_job)

    await _run_due(session, bus)
    texts = [m.text for m in (await session.scalars(sa.select(Outbox))).all()]
    assert any("Крафт завершён" in t and "Ремкомплект" in t for t in texts)
    assert any("Важный результат крафта" in t and "Квантовый процессор" in t for t in texts)


@requires_db
async def test_warehouse_store_take_and_blocks(session, seeded):
    character = await _character(session, seeded, scrap=10)
    await crafting.store_item(session, character, "scrap_metal", 6)
    _, wh = await characters.list_inventory(session, character.id, kind="warehouse")
    assert sum(r.qty for r in wh if r.code == "scrap_metal") == 6
    _, ship = await characters.list_inventory(session, character.id)
    assert sum(r.qty for r in ship if r.code == "scrap_metal") == 14  # 20 стартовых − 6

    await crafting.take_item(session, character, "scrap_metal", 2)
    _, ship = await characters.list_inventory(session, character.id)
    assert sum(r.qty for r in ship if r.code == "scrap_metal") == 16

    # склад недоступен в экспедиции (ТЗ)
    ship_row = await session.get(Ship, character.id)
    assert ship_row is not None
    ship_row.fuel = 50
    await expeditions.launch_expedition(session, character)
    with pytest.raises(DomainError) as exc_info:
        await crafting.store_item(session, character, "scrap_metal", 1)
    assert exc_info.value.code == "not_in_port"


@requires_db
async def test_store_frees_slots_and_flushes_waiting(session, seeded):
    """Перенос на склад освобождает слоты → waiting автоматически возвращается (ТЗ)."""
    character = await _character(session, seeded)
    await characters.grant_items(session, character, code="scrap_metal", qty=3000, allow_loss=True)
    await characters.grant_items(session, character, code="nano_patch", qty=3, kind="waiting", allow_loss=True)
    _, waiting_before = await characters.list_inventory(session, character.id, kind="waiting")
    assert sum(r.qty for r in waiting_before if r.code == "nano_patch") == 3

    # склад принимает 15 стеков (warehouse_size=20)
    await crafting.store_item(session, character, "scrap_metal", 50 * 15)
    _, ship_after = await characters.list_inventory(session, character.id)
    nano_ship = sum(r.qty for r in ship_after if r.code == "nano_patch")
    assert nano_ship > 0  # освободилось место — waiting вернулась автоматически


@requires_db
async def test_refuel_emergency_free_when_tank_empty_and_broke(session, seeded):
    """Защита от стартового тупика: пустой бак и 0 квантов → бесплатная заправка."""
    from app import economy

    character = await _character(session, seeded, fuel=0)
    # даже активный кулдаун не должен запирать новичка без топлива и денег
    character.last_refuel_at = datetime.now(UTC)
    await session.flush()
    assert (await economy.get_wallet(session, character.id, economy.QUANT)).balance == 0

    fuel, cap = await crafting.refuel(session, character)
    assert (fuel, cap) == (100, 100)
    assert (await economy.get_wallet(session, character.id, economy.QUANT)).balance == 0

    # при наличии квантов обычная платная заправка не меняется
    await economy.credit(session, character, economy.QUANT, 1000, reason="test")
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.fuel = 0
    character.last_refuel_at = None
    await session.flush()
    fuel, _ = await crafting.refuel(session, character)
    assert fuel == 100
    assert (await economy.get_wallet(session, character.id, economy.QUANT)).balance == 500


@requires_db
async def test_craft_module_recipe_grants_module(session, seeded):
    """Крафт модуля (ТЗ): рецепт за время, результат — модуль в оснащении, не предмет."""
    from app import modules
    from app.models_game import ItemTemplate

    character = await _character(session, seeded)
    character.hall = "workshop"
    # материалы для «Прицельного комплекса»
    for code, qty in (("microchips", 3), ("energy_crystal", 2), ("durastal", 2)):
        await characters.grant_items(session, character, code=code, qty=qty)
    await session.flush()

    recipes = await crafting.list_recipes(session, character)
    recipe = next(r for r in recipes if r["code"] == "craft_sniper_complex")
    assert recipe["result"]["category"] == "module_passive"  # skill → пассивный
    assert recipe["result"]["name"] == "Прицельный комплекс"
    assert recipe["can_craft"] is True

    job = await crafting.start_craft(session, character, "craft_sniper_complex")
    assert job is not None  # за время, не мгновенно
    await _backdate_job(session, job)
    await session.flush()
    assert await _run_due(session) >= 1
    await session.refresh(job)
    assert job.status == "done"

    mods = await modules.list_modules(session, character)
    assert any(m["code"] == "sniper_complex" for m in mods)
    # в инвентарь предмет не падал
    _, items = await characters.list_inventory(session, character.id)
    assert not any(r.code == "sniper_complex" for r in items)
    assert await session.scalar(
        sa.select(ItemTemplate).where(ItemTemplate.code == "sniper_complex")
    ) is None  # модули — не предметы

    # установка модуля даёт бонус крита
    await modules.install_module(session, character, "sniper_complex")
    stats = await modules.effective_combat_stats(session, character)
    assert stats["crit_chance_pct"] == 20 + 3


@requires_db
async def test_recipes_sum_stacks_for_materials(session, seeded):
    """Остаток материалов = сумма всех стаков, а не последний стак (ТЗ)."""
    character = await _character(session, seeded, scrap=0)
    # лимит стака металлолома 100 (0087) → 30+30 сольются в один стак
    await characters.grant_items(session, character, code="scrap_metal", qty=30, allow_loss=True)
    await characters.grant_items(session, character, code="scrap_metal", qty=30, allow_loss=True)
    _, rows = await characters.list_inventory(session, character.id)
    assert len([r for r in rows if r.code == "scrap_metal"]) == 1  # один стак

    recipes = await crafting.list_recipes(session, character)
    nano = next(r for r in recipes if r["code"] == "craft_nano_patch")
    scrap = next(m for m in nano["materials"] if m["code"] == "scrap_metal")
    assert scrap["have"] == 70  # стартовые 10 + два стака по 30 (сумма, а не 30)
