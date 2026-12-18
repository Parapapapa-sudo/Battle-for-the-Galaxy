"""P0: ремонт корабля в порту — ремкомплект и кванты."""
import uuid

import pytest

from app import characters, repair
from app.models_game import Character, Ship
from core.errors import DomainError
from core.hull import max_hull
from tests.conftest import requires_db


async def _character(session, seeded) -> Character:
    account, _ = await characters.get_or_create_account(
        session, platform="console", platform_user_id=f"user-{uuid.uuid4().hex[:12]}"
    )
    return await characters.create_character(
        session,
        account_id=account.id,
        name=f"Ремонт{uuid.uuid4().hex[:6]}",
        faction_code="azimuth",
    )


async def _kit_qty(session, character) -> int:
    _, rows = await characters.list_inventory(session, character.id)
    return sum(r.qty for r in rows if r.code == "repair_kit")


@requires_db
async def test_repair_kit_removes_malfunction_and_restores_max(session, seeded):
    character = await _character(session, seeded)
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.malfunctions = 1
    ship.current_hull = 40
    await session.flush()
    kits_before = await _kit_qty(session, character)
    assert kits_before >= 1

    result = await repair.repair_ship(session, character, "kit")
    assert result["method"] == "kit"
    assert result["malfunctions"] == 0
    assert result["hull"] == max_hull(ship.base_max_hull, 0) == ship.current_hull
    assert await _kit_qty(session, character) == kits_before - 1


@requires_db
async def test_repair_kit_fixes_multiple_malfunctions(session, seeded):
    """Один ремкомплект чинит несколько поломок (repair.kit_fix_count, ТЗ дизайна)."""
    character = await _character(session, seeded)
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.malfunctions = 4
    ship.current_hull = 40
    await session.flush()
    kits_before = await _kit_qty(session, character)

    result = await repair.repair_ship(session, character, "kit")
    assert result["fixed"] == 3 and result["malfunctions"] == 1
    assert await _kit_qty(session, character) == kits_before - 1
    # второй комплект добирает остаток
    result = await repair.repair_ship(session, character, "kit")
    assert result["fixed"] == 1 and result["malfunctions"] == 0


@requires_db
async def test_repair_errors_are_clear(session, seeded):
    character = await _character(session, seeded)
    ship = await session.get(Ship, character.id)
    assert ship is not None

    with pytest.raises(DomainError) as exc_info:
        await repair.repair_ship(session, character, "kit")
    assert exc_info.value.code == "hull_full"

    # ремонт за кванты убран (ТЗ): любой метод кроме kit — понятная ошибка
    with pytest.raises(DomainError) as exc_info:
        await repair.repair_ship(session, character, "quant")
    assert exc_info.value.code == "bad_method"

    ship.current_hull = 40
    ship.status = "expedition"
    await session.flush()
    with pytest.raises(DomainError) as exc_info:
        await repair.repair_ship(session, character, "kit")
    assert exc_info.value.code == "repair_not_port"

    ship.status = "dock"
    ship.malfunctions = 0
    ship.current_hull = 40
    await session.flush()
    # потратить все ремкомплекты: остаётся понятная ошибка, а не молчание
    _, rows = await characters.list_inventory(session, character.id)
    kits = sum(r.qty for r in rows if r.code == "repair_kit")
    if kits:
        await characters.remove_items(session, character, code="repair_kit", qty=kits)
    await session.flush()
    with pytest.raises(DomainError) as exc_info:
        await repair.repair_ship(session, character, "kit")
    assert exc_info.value.code == "no_repair_kit"

    with pytest.raises(DomainError) as exc_info:
        await repair.repair_ship(session, character, "magic")
    assert exc_info.value.code == "bad_method"


@requires_db
async def test_repair_keyboard_buttons_only_when_damaged(session, seeded):
    from app.keyboards import keyboard_for_character

    character = await _character(session, seeded)
    character.hall = "workshop"
    ship = await session.get(Ship, character.id)
    assert ship is not None
    await session.flush()

    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    labels = [b["action"]["label"] for row in kb["buttons"] for b in row]
    assert "🔧 Ремонт" not in labels

    ship.current_hull = 40
    await session.flush()
    kb = await keyboard_for_character(session, character.id)
    assert kb is not None
    labels = [b["action"]["label"] for row in kb["buttons"] for b in row]
    assert "🔧 Ремонт" in labels and "🪙 Ремонт за кванты" not in labels  # за кванты нет (ТЗ)
    # «Заправиться» и «Ремонт» — на одной строке (ТЗ)
    rows = [[b["action"]["label"] for b in row] for row in kb["buttons"]]
    assert any("⛽ Заправиться" in r and "🔧 Ремонт" in r for r in rows)


@requires_db
async def test_repair_command_reports_result(session, seeded):
    """Текстовая команда «ремонт» понятно отвечает и действительно чинит корабль."""
    from app import handlers
    from app.bus import CommandContext

    character = await _character(session, seeded)
    character.hall = "workshop"
    ship = await session.get(Ship, character.id)
    assert ship is not None
    ship.current_hull = 40
    await session.flush()

    ctx = CommandContext(subject=f"char:{character.id}", character_id=character.id)
    result = await handlers.cmd_repair(session, ctx, {"rest": "kit"})
    assert "Ремкомплект использован" in result.message
    assert ship.current_hull == ship.base_max_hull
