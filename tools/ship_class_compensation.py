"""Разовая компенсация владельцам купленных кораблей (0095).

Старые шаблоны заменены классами корпуса. Если старый корабль стоил дороже
класса, в который он мигрировал, разница возвращается в квантах (одноразово,
помечено в ledger ref_id=ship_class_compensation). Запускать один раз на проде:
    ./.venv/bin/python tools/ship_class_compensation.py
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import sqlalchemy as sa

from app import economy, stores
from app.db import session_factory, transactional
from app.models_game import Character, Ship, ShipTemplate


# класс по цене старого шаблона — зеркало миграции 0095
def class_by_price(price: int) -> str:
    if price <= 0:
        return "scout"
    if price <= 2500:
        return "corvette"
    if price <= 8000:
        return "frigate"
    return "cruiser"


CLASS_PRICE = {"scout": 0, "corvette": 2000, "frigate": 7000, "cruiser": 20000}


async def main() -> None:
    from app.ships import SHIP_CLASSES

    async with session_factory() as session, transactional(session):
        rows = (
            await session.execute(
                sa.select(Ship, ShipTemplate).join(
                    ShipTemplate, Ship.template_id == ShipTemplate.id
                )
            )
        ).all()
        compensated = 0
        for ship, template in rows:
            cls = class_by_price(int(template.price_quant))
            diff = int(template.price_quant) - CLASS_PRICE[cls]
            if diff <= 0:
                continue
            character = await session.get(Character, ship.character_id)
            if character is None:
                continue
            await economy.credit(
                session, character, economy.QUANT, diff,
                reason="ship_class_compensation", ref_id=str(template.code),
            )
            await stores.add_outbox(
                session, character_id=character.id,
                text=(
                    "🚀 Корабли обновлены: вместо витрины моделей — классы корпуса "
                    f"с прокачкой систем. Ваш «{template.name}» стал корпусом класса "
                    f"«{SHIP_CLASSES[cls]['name']}», разница в цене возвращена: "
                    f"+{diff} квантов. Подробности — в разделе «Оснащение»."
                ),
            )
            compensated += 1
        print(f"compensated {compensated} owners")


if __name__ == "__main__":
    asyncio.run(main())
