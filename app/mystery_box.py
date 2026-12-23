"""«Чёрный ящик» (0090): контент среды–пятницы.

По среде каждому активному игроку выдаётся запечатанный black_box. Бесплатно
вскрывается в пятницу; досрочно — за Эоны; нераспакованный можно продать
на аукционе (спекуляция ценой к пятнице). Лут: кванты / редкие рег-ресурсы /
маленький шанс эпического.
"""
import random
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, economy, stores
from app.models_game import Character
from core.errors import DomainError

BOX_CODE = "black_box"
RARE_REGS = ("durastal", "energy_crystal", "psi_crystal", "xeno_mass")
EPIC_REGS = ("titanostal", "plasma_concentrate", "osmium_ore")


def _weekday() -> int:
    return datetime.now(UTC).weekday()  # 2 = среда, 4 = пятница


async def grant_wednesday(session: AsyncSession, character: Character) -> None:
    """Выдача ящика по средам (лениво, при активации дня). Один в неделю."""
    if _weekday() != 2:  # не среда
        return
    state = dict(character.weekly or {})
    from app.mutators import current_week

    week = current_week()
    if state.get("box_week") == week:
        return
    _, rows = await characters.list_inventory(session, character.id)
    owned = sum(r.qty for r in rows if r.code == BOX_CODE)
    if owned > 0:
        state["box_week"] = week
        character.weekly = state
        await session.flush()
        return
    await characters.grant_items(session, character, code=BOX_CODE, qty=1, allow_loss=True)
    character.weekly = {**state, "box_week": week}
    await stores.add_outbox(
        session,
        character_id=character.id,
        text=(
            "🎁 Среда! Вам передали чёрный ящик неизвестного содержимого. "
            "Бесплатное вскрытие — в пятницу («ящик»), досрочно — за Эоны. "
            "Нераспакованный можно продать на аукционе."
        ),
    )
    await session.flush()


async def open_box(session: AsyncSession, character: Character, rng: random.Random) -> str:
    """Вскрытие: бесплатно с пятницы, раньше — за Эоны."""
    _, rows = await characters.list_inventory(session, character.id)
    owned = sum(r.qty for r in rows if r.code == BOX_CODE)
    if owned <= 0:
        raise DomainError("no_box", "У вас нет чёрного ящика. Ждите среды.")
    if _weekday() < 4:
        price = int(await stores.get_param(session, "box.open_now_price_eon", 10))
        wallet = await economy.get_wallet(session, character.id, economy.EON)
        if wallet.balance < price:
            raise DomainError(
                "not_enough_eons",
                f"Досрочное вскрытие — {price} Эонов (у вас {wallet.balance}). "
                "В пятницу вскроется бесплатно.",
            )
        await economy.debit(session, character, economy.EON, price, reason="box_early_open")
    await characters.remove_items(session, character, code=BOX_CODE, qty=1)

    q_min, q_max = (int(v) for v in (await stores.get_param(session, "box.loot_quant", [200, 600])))
    epic_chance = float(await stores.get_param(session, "box.chance_epic_pct", 3))
    roll = rng.uniform(0, 100)
    if roll < epic_chance:
        item = rng.choice(EPIC_REGS)
        await characters.grant_items(session, character, code=item, qty=1, allow_loss=True)
        name = await characters.item_name(session, item)
        return f"🎁 Редчайшая удача! В ящике: 1× {name} (эпический рег-ресурс)!"
    if roll < 25:
        quants = rng.randint(q_min, q_max)
        item = rng.choice(RARE_REGS)
        await economy.credit(session, character, economy.QUANT, quants, reason="box_loot")
        await characters.grant_items(session, character, code=item, qty=1, allow_loss=True)
        name = await characters.item_name(session, item)
        return f"🎁 В ящике: {quants} квантов и 1× {name}!"
    quants = rng.randint(q_min, q_max)
    await economy.credit(session, character, economy.QUANT, quants, reason="box_loot")
    return f"🎁 В ящике: {quants} квантов. В пятницу удача могла быть щедрее!"
