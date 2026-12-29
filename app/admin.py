"""Сервисы админ-панели (этап 9): RBAC, аудит, модерация, конфигурация, аналитика.

ТЗ-критерии:
- роли: администратор (предметы, рецепты, враги, события, дроп, игроки, экономика,
  лимиты, аналитика), модератор (баны/разбан, применение существующих эффектов,
  просмотр профиля/истории), контент-менеджер (публикация только в своей зоне);
- все действия администраторов/модераторов — в append-only audit_log (ТЗ);
- балансировочные параметры редактируются без изменения кода и без перезапуска (ТЗ).
"""
import hashlib
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import stores
from app.models import AuditLog, ConfigParam
from app.models_game import (
    Account,
    AdminUser,
    Battle,
    Character,
    CharacterEffect,
    CharacterQuest,
    CraftJob,
    EffectTemplate,
    EnemyAbility,
    EnemyTemplate,
    EventTemplate,
    Expedition,
    ExpeditionEvent,
    Faction,
    ItemTemplate,
    ModuleInstance,
    ModuleTemplate,
    QuestTemplate,
    RecipeTemplate,
    Ship,
    ShipTemplate,
    StoryStep,
    WalletLedger,
)
from core.errors import DomainError

# Зоны ответственности контент-менеджера (ТЗ: публикует только в своей зоне)
CONTENT_MANAGER_TABLES = {
    "event_templates": EventTemplate,
    "quest_templates": QuestTemplate,
    "recipe_templates": RecipeTemplate,
    "module_templates": ModuleTemplate,  # правит только админ (require_role ниже по зоне)
}
ADMIN_ONLY_TABLES = {"config_params", "formulas", "item_templates", "enemy_templates"}

# Редактор контента: контент-менеджер публикует только события/задания/рецепты.
# Корабли, фракции и враги — админская зона (README, ролевая матрица ТЗ).
CONTENT_MANAGER_ZONE = ("event", "quest", "recipe")

# Колонки шаблонов имеют ограничения длины: проверяем до записи, иначе БД
# вернёт ошибку усечения и админ увидит 500 вместо понятного сообщения.
_CODE_MAX = {"event": 64, "quest": 64, "recipe": 64, "ship": 64, "enemy": 64, "faction": 32, "module": 64, "story": 64}
_NAME_MAX = 128
_ITEM_NAME_MAX = 128
_ITEM_CATEGORY_MAX = 32


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def authenticate(session: AsyncSession, api_key: str) -> AdminUser:
    admin = await session.scalar(
        sa.select(AdminUser).where(
            AdminUser.api_key_hash == hash_key(api_key), AdminUser.status == "active"
        )
    )
    if admin is None:
        raise DomainError("unauthorized", "Недействительный ключ администратора.")
    return admin


def require_role(admin: AdminUser, *roles: str) -> None:
    if admin.role not in roles:
        raise DomainError("forbidden", f"Требуется роль: {'/'.join(roles)}.")


def _require_content_role(admin: AdminUser, kind: str) -> None:
    """Контент-менеджер — только события/задания/рецепты; остальное — админ."""
    if kind in CONTENT_MANAGER_ZONE:
        require_role(admin, "admin", "content_manager")
    else:
        require_role(admin, "admin")


async def audit(
    session: AsyncSession,
    admin: AdminUser,
    action: str,
    *,
    target_type: str | None = None,
    target_id: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    await stores.write_audit(
        session,
        actor_id=admin.login,
        actor_role=admin.role,
        action=action,
        target_type=target_type,
        target_id=target_id,
        before=before,
        after=after,
    )


async def create_admin(
    session: AsyncSession, admin: AdminUser, *, login: str, role: str
) -> str:
    """Создание администратора/модератора/контент-менеджера. Возвращает API-ключ (один раз)."""
    import re
    import secrets

    require_role(admin, "admin")
    login = login.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,64}", login):
        raise DomainError(
            "bad_login", "Логин: 3–64 символа (латиница, цифры, точка, дефис, _)."
        )
    if role not in ("admin", "moderator", "content_manager"):
        raise DomainError("bad_role", "Роль: admin|moderator|content_manager.")
    existing = await session.scalar(sa.select(AdminUser).where(AdminUser.login == login))
    if existing is not None:
        raise DomainError("admin_exists", f"«{login}» уже существует.")
    api_key = f"adm-{secrets.token_urlsafe(24)}"
    session.add(
        AdminUser(
            login=login,
            api_key_hash=hash_key(api_key),
            role=role,
            created_by=admin.login,
        )
    )
    await audit(session, admin, "create_admin", target_type="admin", target_id=login,
                after={"role": role})
    await session.flush()
    return api_key


# --- модерация ---------------------------------------------------------------------


async def ban_account(
    session: AsyncSession,
    admin: AdminUser,
    account_id: uuid.UUID,
    *,
    reason: str,
    hours: int | None = None,
) -> None:
    require_role(admin, "admin", "moderator")
    account = await session.get(Account, account_id)
    if account is None:
        raise DomainError("no_account", "Аккаунт не найден.")
    reason = (reason or "").strip() or "нарушение"
    if len(reason) > 1000:
        raise DomainError("bad_reason", "Причина бана слишком длинная (до 1000 символов).")
    if hours is not None:
        try:
            hours = int(hours)
        except (TypeError, ValueError):
            raise DomainError("bad_hours", "Часы бана: целое число.") from None
        if hours <= 0 or hours > 24 * 365 * 10:
            raise DomainError("bad_hours", "Часы бана: от 1 до 87600 (10 лет).")
    before = {"status": account.status, "ban_until": str(account.ban_until)}
    account.status = "banned"
    account.ban_reason = reason
    account.ban_until = (
        datetime.now(UTC) + timedelta(hours=hours) if hours else None
    )
    account.banned_by = admin.login
    await audit(
        session, admin, "ban_account", target_type="account", target_id=str(account_id),
        before=before, after={"status": "banned", "reason": reason},
    )
    await session.flush()


async def unban_account(session: AsyncSession, admin: AdminUser, account_id: uuid.UUID) -> None:
    require_role(admin, "admin", "moderator")
    account = await session.get(Account, account_id)
    if account is None:
        raise DomainError("no_account", "Аккаунт не найден.")
    account.status = "active"
    account.ban_until = None
    account.ban_reason = None
    await audit(
        session, admin, "unban_account", target_type="account", target_id=str(account_id)
    )
    await session.flush()


async def apply_effect(
    session: AsyncSession,
    admin: AdminUser,
    character_id: uuid.UUID,
    effect_code: str,
    params: dict[str, Any] | None = None,
    duration_sec: int | None = None,
) -> None:
    """Модератор применяет только существующий эффект (белый список — ТЗ)."""
    require_role(admin, "admin", "moderator")
    effect_code = effect_code.strip()
    if not effect_code:
        raise DomainError("no_effect", "Код эффекта не указан.")
    if params is not None and not isinstance(params, dict):
        raise DomainError("bad_effect", "Параметры эффекта: JSON-объект.")
    if duration_sec is not None:
        try:
            duration_sec = int(duration_sec)
        except (TypeError, ValueError):
            raise DomainError("bad_effect", "Длительность эффекта: целое число секунд.") from None
        if not 0 <= duration_sec <= 365 * 24 * 3600:
            raise DomainError("bad_effect", "Длительность эффекта: от 0 до 365 суток.")
    template = await session.scalar(
        sa.select(EffectTemplate).where(EffectTemplate.code == effect_code)
    )
    if template is None:
        raise DomainError("no_effect", f"Эффект «{effect_code}» не существует.")
    character = await session.get(Character, character_id)
    if character is None:
        raise DomainError("no_character", "Персонаж не найден.")
    duration = duration_sec if duration_sec is not None else template.duration_default_sec
    effect = CharacterEffect(
        character_id=character.id,
        effect_template_id=template.id,
        source_type="moderator",
        source_id=admin.login,
        params=params or {},
        expires_at=datetime.now(UTC) + timedelta(seconds=duration) if duration else None,
    )
    session.add(effect)
    await audit(
        session, admin, "apply_effect", target_type="character", target_id=str(character_id),
        after={"effect": effect_code, "params": params or {}},
    )
    await session.flush()


async def character_history(
    session: AsyncSession, admin: AdminUser, character_id: uuid.UUID
) -> dict[str, Any]:
    # История профиля — зона модератора/администратора (ТЗ), не контент-менеджера.
    require_role(admin, "admin", "moderator")
    character = await session.get(Character, character_id)
    if character is None:
        raise DomainError("no_character", "Персонаж не найден.")
    bans = (
        await session.scalars(
            sa.select(AuditLog).where(
                AuditLog.target_type == "account",
                AuditLog.target_id == str(character.account_id),
                AuditLog.action.in_(["ban_account", "unban_account"]),
            )
        )
    ).all()
    effects = (
        await session.scalars(
            sa.select(CharacterEffect).where(CharacterEffect.character_id == character_id)
        )
    ).all()
    return {
        "character": {"id": str(character.id), "name": character.name, "status": character.status},
        "effects": [
            {"params": e.params, "applied_at": str(e.created_at), "expires_at": str(e.expires_at)}
            for e in effects
        ],
        "bans_related": len(bans),
    }


# --- конфигурация (админ) -------------------------------------------------------------


async def set_config(
    session: AsyncSession, admin: AdminUser, key: str, value: Any
) -> dict[str, Any]:
    import re

    require_role(admin, "admin")
    key = key.strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", key):
        raise DomainError(
            "bad_config_key", "Ключ конфига: 1–128 символов (латиница, цифры, . _ -)."
        )
    if value is None:
        raise DomainError("bad_config", f"«{key}»: значение не заполнено.")
    param = await session.get(ConfigParam, key)
    if param is not None:
        value = _coerce_config_type(param.value, value, key)
        if param.value == value and type(param.value) is type(value):
            return {"key": key, "value": param.value}  # без ложных записей в аудит
    before = None if param is None else {"value": param.value}
    if param is None:
        param = ConfigParam(key=key, value=value, updated_by=admin.login)
        session.add(param)
    else:
        if not param.hot_reloadable:
            raise DomainError("not_hot_reloadable", f"«{key}» требует перезапуска.")
        param.value = value
        param.updated_by = admin.login
        param.version += 1
    await audit(
        session, admin, "set_config", target_type="config", target_id=key,
        before=before, after={"value": value},
    )
    await session.flush()
    return {"key": key, "value": value}


def _coerce_config_type(current: Any, value: Any, key: str) -> Any:
    """Не даёт generic-редактору незаметно испортить тип существующего параметра."""
    if isinstance(current, bool):
        if not isinstance(value, bool):
            raise DomainError("bad_config", f"«{key}»: ожидается true/false.")
        return value
    if isinstance(current, int):
        if isinstance(value, bool):
            raise DomainError("bad_config", f"«{key}»: ожидается целое число.")
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            raise DomainError("bad_config", f"«{key}»: ожидается целое число.") from None
    if isinstance(current, dict):
        if not isinstance(value, dict):
            raise DomainError("bad_config", f"«{key}»: ожидается JSON-объект.")
        return value
    if isinstance(current, float):
        if isinstance(value, bool):
            raise DomainError("bad_config", f"«{key}»: ожидается число.")
        try:
            return float(value)
        except (TypeError, ValueError):
            raise DomainError("bad_config", f"«{key}»: ожидается число.") from None
    if isinstance(current, list):
        if not isinstance(value, list):
            raise DomainError("bad_config", f"«{key}»: ожидается JSON-список.")
        return value
    if isinstance(current, str):
        if not isinstance(value, str):
            raise DomainError("bad_config", f"«{key}»: ожидается строка.")
        return value
    return value


# --- контент: публикация (контент-менеджер — в своей зоне) ----------------------------


async def set_content_status(
    session: AsyncSession,
    admin: AdminUser,
    table: str,
    code: str,
    status: str,
) -> dict[str, Any]:
    if status not in ("draft", "published", "archived"):
        raise DomainError("bad_status", "Статус: draft|published|archived.")
    model = cast(Any, CONTENT_MANAGER_TABLES.get(table))
    if model is None:
        if table in ADMIN_ONLY_TABLES:
            require_role(admin, "admin")  # только админ
            raise DomainError("not_implemented", f"Редактор «{table}» — в разработке.")
        raise DomainError("unknown_table", f"Неизвестная таблица: {table}")
    require_role(admin, "admin", "content_manager")
    zone = ("event_templates", "quest_templates", "recipe_templates")
    if table not in zone:  # контент-менеджер правит только события/задания/рецепты
        require_role(admin, "admin")
    row = await session.scalar(sa.select(model).where(model.code == code))
    if row is None:
        raise DomainError("not_found", f"«{code}» не найден.")
    before = {"status": row.status}
    row.status = status
    await audit(
        session, admin, "set_content_status", target_type=table, target_id=code,
        before=before, after={"status": status},
    )
    await session.flush()
    return {"code": code, "status": status}


# --- предметы (админ): справочник + редактор -----------------------------------------

ITEM_RARITIES = ("common", "rare", "epic", "legendary", "unique")
DEFAULT_ITEM_CATEGORIES = ("resource", "consumable", "supply", "module", "repair_kit", "special", "trade")


def _item_to_dict(item: ItemTemplate) -> dict[str, Any]:
    return {
        "code": item.code,
        "name": item.name,
        "description": item.description,
        "category": item.category,
        "rarity": item.rarity,
        "stack_limit": item.stack_limit,
        "is_unique": item.is_unique,
        "sellable": item.sellable,
        "tradable": item.tradable,
        "losable_on_defeat": item.losable_on_defeat,
        "drop_weight": item.drop_weight,
        "battle_drop_weight": item.battle_drop_weight,
        "drop_qty_min": item.drop_qty_min,
        "drop_qty_max": item.drop_qty_max,
        "params": item.params or {},
    }


async def list_items(session: AsyncSession, admin: AdminUser) -> dict[str, Any]:
    """Все предметы + список типов (для выпадающих списков редактора)."""
    require_role(admin, "admin")
    items = (
        await session.scalars(sa.select(ItemTemplate).order_by(ItemTemplate.code))
    ).all()
    categories = sorted(
        set(DEFAULT_ITEM_CATEGORIES) | {i.category for i in items if i.category}
    )
    return {
        "items": [_item_to_dict(i) for i in items],
        "categories": categories,
        "rarities": list(ITEM_RARITIES),
    }


def _validate_item(
    data: dict[str, Any], *, create: bool, current: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Проверка полей предмета; возвращает нормализованные значения.

    current — текущие значения при правке: отсутствующее в запросе поле
    сохраняется, а не сбрасывается в значение по умолчанию (защита от
    потери params/описания при частичном обновлении).
    """
    import re

    base = current or {}

    def pick(field: str, default: Any) -> Any:
        return data[field] if field in data else base.get(field, default)

    errors: list[str] = []
    code = str(pick("code", "")).strip().lower()
    if create and not re.fullmatch(r"[a-z0-9_]{2,64}", code):
        errors.append("код: 2–64 символа a-z, 0-9, _")
    name = str(pick("name", "")).strip()
    if not name:
        errors.append("название обязательно")
    elif len(name) > _ITEM_NAME_MAX:
        errors.append(f"название: до {_ITEM_NAME_MAX} символов")
    category = str(pick("category", "")).strip()
    if not category:
        errors.append("тип предмета обязателен")
    elif not re.fullmatch(r"[a-z0-9_-]{2,32}", category):
        errors.append(f"тип: до {_ITEM_CATEGORY_MAX} символов a-z, 0-9, _, -")
    rarity = str(pick("rarity", "common")).strip()
    if rarity not in ITEM_RARITIES:
        errors.append(f"редкость: {'|'.join(ITEM_RARITIES)}")

    def _int(field: str, default: int, lo: int, hi: int) -> int:
        raw = pick(field, default)
        try:
            value = int(raw)
        except (TypeError, ValueError):
            errors.append(f"{field}: целое число")
            return default
        if not lo <= value <= hi:
            errors.append(f"{field}: от {lo} до {hi}")
        return value

    def _pct(field: str, default: float) -> float:
        """Процент 0–100, дробный допустим (0.001%)."""
        raw = pick(field, default)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            errors.append(f"{field}: число")
            return default
        if not 0 <= value <= 100:
            errors.append(f"{field}: от 0 до 100")
        return value

    stack_limit = _int("stack_limit", 1, 1, 1_000_000)
    drop_weight = _pct("drop_weight", 0)
    battle_drop_weight = _pct("battle_drop_weight", 0)
    drop_qty_min = _int("drop_qty_min", 1, 1, 1_000_000)
    drop_qty_max = _int("drop_qty_max", 1, 1, 1_000_000)
    if drop_qty_max < drop_qty_min:
        errors.append("количество «до» меньше «от»")
    params = pick("params", {}) or {}
    if not isinstance(params, dict):
        errors.append("параметры: JSON-объект")
        params = {}
    if errors:
        raise DomainError("bad_item", "Ошибка: " + "; ".join(errors))
    return {
        "code": code,
        "name": name,
        "description": str(pick("description", "")).strip(),
        "category": category,
        "rarity": rarity,
        "stack_limit": stack_limit,
        "is_unique": bool(pick("is_unique", False)),
        "sellable": bool(pick("sellable", True)),
        "tradable": bool(pick("tradable", True)),
        "losable_on_defeat": bool(pick("losable_on_defeat", False)),
        "drop_weight": drop_weight,
        "battle_drop_weight": battle_drop_weight,
        "drop_qty_min": drop_qty_min,
        "drop_qty_max": drop_qty_max,
        "params": params,
    }


async def create_item(
    session: AsyncSession, admin: AdminUser, data: dict[str, Any]
) -> dict[str, Any]:
    require_role(admin, "admin")
    fields = _validate_item(data, create=True)
    existing = await session.scalar(
        sa.select(ItemTemplate).where(ItemTemplate.code == fields["code"])
    )
    if existing is not None:
        raise DomainError("bad_item", f"Ошибка: предмет «{fields['code']}» уже существует.")
    item = ItemTemplate(**fields)
    session.add(item)
    await audit(
        session, admin, "create_item", target_type="item_templates",
        target_id=fields["code"], after=fields,
    )
    await session.flush()
    return _item_to_dict(item)


async def update_item(
    session: AsyncSession, admin: AdminUser, code: str, data: dict[str, Any]
) -> dict[str, Any]:
    require_role(admin, "admin")
    item = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == code))
    if item is None:
        raise DomainError("bad_item", f"Ошибка: предмет «{code}» не найден.")
    fields = _validate_item(
        {**data, "code": code}, create=False, current=_item_to_dict(item)
    )
    before = _item_to_dict(item)
    for key, value in fields.items():
        if key != "code":  # код — первичный идентификатор, не меняем
            setattr(item, key, value)
    await audit(
        session, admin, "update_item", target_type="item_templates",
        target_id=code, before=before, after=_item_to_dict(item),
    )
    await session.flush()
    return _item_to_dict(item)


# --- контент: редактор событий/заданий/рецептов (админ + контент-менеджер) -------------

CONTENT_KINDS: dict[str, Any] = {
    "event": EventTemplate,
    "quest": QuestTemplate,
    "recipe": RecipeTemplate,
    "ship": ShipTemplate,
    "faction": Faction,
    "enemy": EnemyTemplate,
    "module": ModuleTemplate,
    "story": StoryStep,
}
_CONTENT_STATUSES = ("draft", "published", "archived")
_QUEST_KINDS = ("tutorial", "story", "faction")
_EVENT_KINDS = ("automatic", "interactive")


def _content_to_dict(kind: str, row: Any, *, faction_code: str = "") -> dict[str, Any]:
    if kind == "enemy":  # у врагов нет статуса публикации
        stats = row.stats or {}
        return {
            "code": row.code,
            "name": row.name,
            "category": row.category,
            "faction": faction_code,
            "hull": int(stats.get("hull", 10)),
            "damage": int(stats.get("damage", 5)),
            "xp": int(stats.get("xp", 0)),
            "reputation": row.reputation or {},
            "abilities": row.abilities or [],
            "passives": row.passives or {},
            "weaknesses": row.weaknesses or {},
        }
    if kind == "faction":  # у фракций нет статуса публикации
        return {
            "code": row.code,
            "name": row.name,
            "description": row.description,
            "kind": row.kind,
            "bonuses": row.bonuses or {},
            "trader_offers": row.trader_offers or [],
        }
    if kind == "ship":  # у кораблей нет статуса — поля характеристик плоские
        stats = row.base_stats or {}
        return {
            "code": row.code,
            "name": row.name,
            "faction": faction_code,
            "max_hull": int(stats.get("max_hull", 100)),
            "fuel_capacity": int(stats.get("fuel_capacity", 50)),
            "attack": int(stats.get("attack", 5)),
            "defense": int(stats.get("defense", 5)),
            "module_slots": row.module_slots,
        }
    if kind == "module":
        return {
            "code": row.code,
            "name": row.name,
            "status": row.status,
            "description": row.description,
            "kind": row.kind,
            "faction": faction_code,
            "params": row.params or {},
            "max_per_ship": row.max_per_ship,
            "in_combat_restrictions": row.in_combat_restrictions or {},
        }
    if kind == "story":
        return {"code": row.code, "name": row.name, "status": row.status,
                "description": row.description, "chapter": row.chapter, "step": row.step,
                "script": row.script or {}}
    base = {"code": row.code, "name": row.name, "status": row.status}
    if kind == "event":
        return base | {
            "description": row.description,
            "kind": row.kind,
            "fuel_cost": row.fuel_cost,
            "danger_min": row.danger_min,
            "danger_max": row.danger_max,
            "can_refuse": row.can_refuse,
            "is_unique_per_expedition": row.is_unique_per_expedition,
            "script": row.script or {},
            "conditions": row.conditions or {},
        }
    if kind == "quest":
        return base | {
            "description": row.description,
            "kind": row.kind,
            "chain_order": row.chain_order,
            "objectives": row.objectives or [],
            "rewards": row.rewards or {},
        }
    return base | {
        "result_item_code": row.result_item_code,
        "result_module_code": row.result_module_code or "",
        "result_qty": row.result_qty,
        "materials": row.materials or [],
        "duration_sec": row.duration_sec,
        "cancel_return_pct": row.cancel_return_pct,
        "requirements": row.requirements or {},
    }


async def list_content(session: AsyncSession, admin: AdminUser) -> dict[str, Any]:
    """Весь контент + справочники для подсказок в формах редактора."""
    require_role(admin, "admin", "content_manager")
    faction_codes = {
        f.id: f.code for f in (await session.scalars(sa.select(Faction))).all()
    }
    result: dict[str, Any] = {
        "faction_options": [
            {"code": code, "name": name}
            for code, name in (
                await session.execute(
                    sa.select(Faction.code, Faction.name).order_by(Faction.code)
                )
            ).all()
        ],
        # Подсказки для JSON/списковых полей: коды предметов и способностей.
        # Доступны контент-менеджеру, которому закрыт раздел «Предметы».
        "item_options": [
            {"code": code, "name": name}
            for code, name in (
                await session.execute(
                    sa.select(ItemTemplate.code, ItemTemplate.name)
                    .order_by(ItemTemplate.code)
                )
            ).all()
        ],
        "module_options": [
            {"code": code, "name": name}
            for code, name in (
                await session.execute(
                    sa.select(ModuleTemplate.code, ModuleTemplate.name)
                    .order_by(ModuleTemplate.code)
                )
            ).all()
        ],
        "ability_options": list(
            (await session.scalars(sa.select(EnemyAbility.code).order_by(EnemyAbility.code))).all()
        ),
        "bonus_options": [
            {"key": key, "label": label}
            for key, label in FACTION_BONUS_LABELS.items()
        ],
    }
    plural = {
        "event": "events",
        "quest": "quests",
        "recipe": "recipes",
        "ship": "ships",
        "faction": "factions",
        "enemy": "enemies",
        "module": "modules",
        "story": "story",
    }
    for kind, model in CONTENT_KINDS.items():
        rows = (await session.scalars(sa.select(model).order_by(model.code))).all()
        if kind in ("ship", "enemy", "module"):
            result[plural[kind]] = [
                _content_to_dict(kind, row, faction_code=faction_codes.get(row.faction_id, ""))
                for row in rows
            ]
        else:
            result[plural[kind]] = [_content_to_dict(kind, row) for row in rows]
    # Совместимость со старым ответом API (опечатка "enemys"); новый UI читает "enemies".
    result["enemys"] = result["enemies"]
    return result


def _check_int(
    raw: Any, label: str, lo: int, hi: int, errors: list[str], *, default: int | None = None
) -> int:
    """Мягкая проверка целого: ошибка в errors, возвращается безопасное значение."""
    if raw is None and default is not None:
        return default
    try:
        value = int(raw)
    except (TypeError, ValueError):
        errors.append(f"{label}: целое число")
        return default if default is not None else lo
    if not lo <= value <= hi:
        errors.append(f"{label}: от {lo} до {hi}")
    return value


def _validate_grants(grants: Any, label: str, errors: list[str]) -> None:
    if not isinstance(grants, list):
        errors.append(f"{label}: список [{{'code', 'qty'}}]")
        return
    for idx, grant in enumerate(grants, 1):
        if not isinstance(grant, dict):
            errors.append(f"{label}[{idx}]: объект {{'code', 'qty'}}")
            continue
        code = str(grant.get("code", "")).strip()
        if not code:
            errors.append(f"{label}[{idx}]: код предмета обязателен")
        elif len(code) > 64:
            errors.append(f"{label}[{idx}]: код предмета до 64 символов")
        _check_int(
            grant.get("qty", 1), f"{label}[{idx}].qty", 1, 1_000_000, errors, default=1
        )


def _validate_reputation_map(raw: Any, label: str, errors: list[str]) -> None:
    if not isinstance(raw, dict):
        errors.append(f"{label}: JSON-объект {{код_фракции: число}}")
        return
    for code_, delta in raw.items():
        if not str(code_).strip():
            errors.append(f"{label}: пустой код фракции")
        _check_int(delta, f"{label}.{code_}", -1_000_000, 1_000_000, errors)


def _validate_outcome(outcome: Any, label: str, errors: list[str]) -> None:
    """Исход события: message/grants/hull_damage/reputation/battle (поля необязательны)."""
    if not isinstance(outcome, dict):
        errors.append(f"{label}: объект исхода")
        return
    if "grants" in outcome:
        _validate_grants(outcome["grants"], f"{label}.grants", errors)
    if "hull_damage" in outcome:
        _check_int(outcome["hull_damage"], f"{label}.hull_damage", 0, 1_000_000, errors)
    if "reputation" in outcome:
        _validate_reputation_map(outcome["reputation"], f"{label}.reputation", errors)
    battle = outcome.get("battle")
    if battle is not None:
        if not isinstance(battle, dict):
            errors.append(f"{label}.battle: объект {{'enemy': 'код'}}")
            return
        enemy = str(battle.get("enemy", "")).strip()
        pool = battle.get("enemies")
        if enemy:
            return
        if isinstance(pool, list) and pool and all(
            isinstance(code_, str) and code_.strip() for code_ in pool
        ):
            return
        errors.append(f"{label}.battle: нужен enemy или непустой список enemies")


def _validate_variant(variant: Any, label: str, errors: list[str]) -> None:
    if not isinstance(variant, dict):
        errors.append(f"{label}: объект варианта")
        return
    if "chance" in variant:
        try:
            chance = float(variant["chance"])
        except (TypeError, ValueError):
            errors.append(f"{label}.chance: число от 0 до 1")
        else:
            if not 0 <= chance <= 1:
                errors.append(f"{label}.chance: от 0 до 1")
    # Сиды хранят исход «плоско» (message/grants/...), тесты/старый UI — во вложенном outcome.
    _validate_outcome(variant, label, errors)
    if isinstance(variant.get("outcome"), dict):
        _validate_outcome(variant["outcome"], f"{label}.outcome", errors)


def _validate_event_script(script: dict[str, Any], ekind: str, errors: list[str]) -> None:
    if ekind == "interactive":
        choices = script.get("choices")
        # Служебное событие-заготовка (например faction_quest_offer) хранит пустой
        # сценарий: варианты выбора собираются в рантайме под конкретную фракцию.
        if not script:
            return
        if not isinstance(choices, list) or not choices:
            errors.append("для interactive нужен непустой script.choices")
            return
        for idx, choice in enumerate(choices, 1):
            label = f"choices[{idx}]"
            if not isinstance(choice, dict):
                errors.append(f"{label}: объект выбора")
                continue
            if not str(choice.get("key", "")).strip():
                errors.append(f"{label}.key: обязателен")
            if not str(choice.get("text", "")).strip():
                errors.append(f"{label}.text: обязателен (текст кнопки)")
            variants = choice.get("variants")
            if variants is not None:
                if not isinstance(variants, list) or not variants:
                    errors.append(f"{label}.variants: непустой список")
                else:
                    for vidx, variant in enumerate(variants, 1):
                        _validate_variant(variant, f"{label}.variants[{vidx}]", errors)
            elif "outcome" in choice:
                _validate_outcome(choice["outcome"], f"{label}.outcome", errors)
            else:
                errors.append(f"{label}: нужен outcome или variants")
    elif ekind == "automatic":
        variants = script.get("variants")
        if not isinstance(variants, list) or not variants:
            errors.append("для automatic нужен непустой script.variants")
            return
        for idx, variant in enumerate(variants, 1):
            _validate_variant(variant, f"variants[{idx}]", errors)


def _validate_quest_rewards(rewards: dict[str, Any], errors: list[str]) -> None:
    for field in ("quant", "xp"):
        if field in rewards:
            _check_int(rewards[field], f"rewards.{field}", 0, 1_000_000_000, errors)
    if "items" in rewards:
        _validate_grants(rewards["items"], "rewards.items", errors)
    if "reputation" in rewards:
        _validate_reputation_map(rewards["reputation"], "rewards.reputation", errors)


def _validate_content(
    kind: str,
    data: dict[str, Any],
    *,
    create: bool,
    current: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Нормализация и валидация контента. current — для сохранения пропущенных полей."""
    import re

    base = current or {}

    def pick(field: str, default: Any) -> Any:
        return data[field] if field in data else base.get(field, default)

    errors: list[str] = []
    code = str(pick("code", "")).strip().lower()
    code_max = _CODE_MAX.get(kind, 64)
    if create and not re.fullmatch(rf"[a-z0-9_]{{2,{code_max}}}", code):
        errors.append(f"код: 2–{code_max} символа a-z, 0-9, _")
    name = str(pick("name", "")).strip()
    if not name:
        errors.append("название обязательно")
    elif len(name) > _NAME_MAX:
        errors.append(f"название: до {_NAME_MAX} символов")
    fields: dict[str, Any] = {"code": code, "name": name}
    if kind not in ("ship", "faction", "enemy"):  # нет статуса публикации
        status = str(pick("status", "published")).strip()
        if status not in _CONTENT_STATUSES:
            errors.append(f"статус: {'|'.join(_CONTENT_STATUSES)}")
        fields["status"] = status

    def _int(field: str, default: int, lo: int, hi: int) -> int:
        return _check_int(pick(field, default), field, lo, hi, errors, default=default)

    def _json(field: str, default: Any, expected: type) -> Any:
        value = pick(field, default)
        if not isinstance(value, expected):
            errors.append(f"{field}: {'список' if expected is list else 'объект'} JSON")
            return default
        return value

    if kind == "event":
        ekind = str(pick("kind", "")).strip()
        if ekind not in _EVENT_KINDS:
            errors.append(f"тип события: {'|'.join(_EVENT_KINDS)}")
        danger_min = _int("danger_min", 1, 1, 10)
        danger_max = _int("danger_max", 1, 1, 10)
        if danger_max < danger_min:
            errors.append("опасность «до» меньше «от»")
        script = _json("script", {}, dict)
        if ekind in _EVENT_KINDS:
            _validate_event_script(script, ekind, errors)
        fields |= {
            "description": str(pick("description", "")).strip(),
            "kind": ekind,
            "fuel_cost": _int("fuel_cost", 1, 0, 1000),
            "danger_min": danger_min,
            "danger_max": danger_max,
            "can_refuse": bool(pick("can_refuse", True)),
            "is_unique_per_expedition": bool(pick("is_unique_per_expedition", False)),
            "script": script,
            "conditions": _json("conditions", {}, dict),
        }
    elif kind == "quest":
        qkind = str(pick("kind", "tutorial")).strip()
        if qkind not in _QUEST_KINDS:
            errors.append(f"тип задания: {'|'.join(_QUEST_KINDS)}")
        objectives = _json("objectives", [], list)
        if not objectives:
            errors.append("нужна хотя бы одна цель (objectives)")
        else:
            for idx, objective in enumerate(objectives, 1):
                label = f"objectives[{idx}]"
                if not isinstance(objective, dict):
                    errors.append(f"{label}: объект {{'type', 'count'}}")
                    continue
                if not str(objective.get("type", "")).strip():
                    errors.append(f"{label}.type: обязателен")
                _check_int(
                    objective.get("count", 1), f"{label}.count", 1, 1_000_000,
                    errors, default=1,
                )
        rewards = _json("rewards", {}, dict)
        _validate_quest_rewards(rewards, errors)
        fields |= {
            "description": str(pick("description", "")).strip(),
            "kind": qkind,
            "chain_order": _int("chain_order", 0, 0, 1000),
            "objectives": objectives,
            "rewards": rewards,
        }
    elif kind == "enemy":
        ecat = str(pick("category", "normal")).strip()
        if ecat not in ("normal", "dangerous", "elite", "boss"):
            errors.append("категория: normal|dangerous|elite|boss")
        stats = {
            "hull": _int("hull", 10, 1, 1000000),
            "damage": _int("damage", 5, 1, 1000000),
            "xp": _int("xp", 0, 0, 1000000),
        }
        reputation = _json("reputation", {}, dict)
        _validate_reputation_map(reputation, "reputation", errors)
        abilities = _json("abilities", [], list)
        if abilities:
            for idx, ability in enumerate(abilities, 1):
                if not isinstance(ability, str) or not ability.strip():
                    errors.append(f"abilities[{idx}]: код способности строкой")
                elif len(ability) > 64:
                    errors.append(f"abilities[{idx}]: до 64 символов")
        faction = str(pick("faction", "")).strip()
        if len(faction) > 32:
            errors.append("фракция: код до 32 символов")
        fields |= {
            "faction": faction,  # код; в id — при записи
            "category": ecat,
            "stats": stats,
            "reputation": reputation,
            "abilities": abilities,
            "passives": _json("passives", {}, dict),
            "weaknesses": _json("weaknesses", {}, dict),
        }
    elif kind == "faction":
        fkind = str(pick("kind", "neutral")).strip()
        if fkind not in ("main", "neutral"):
            errors.append("вид фракции: main|neutral")
        bonuses = _json("bonuses", {}, dict)
        for bonus_key, bonus_value in bonuses.items():
            if not str(bonus_key).strip():
                errors.append("бонусы: пустой ключ")
            _check_int(bonus_value, f"bonuses.{bonus_key}", -1000, 1_000_000, errors)
        trader_offers = _json("trader_offers", [], list)
        for idx, offer in enumerate(trader_offers, 1):
            label = f"trader_offers[{idx}]"
            if not isinstance(offer, dict) or not str(offer.get("code", "")).strip():
                errors.append(f'{label}: {{"code","qty","price","min_rep"}}')
                continue
            _check_int(offer.get("qty", 1), f"{label}.qty", 1, 1_000_000, errors, default=1)
            _check_int(offer.get("price", 0), f"{label}.price", 0, 1_000_000_000, errors, default=0)
            _check_int(
                offer.get("min_rep", 0), f"{label}.min_rep", 0, 1_000_000_000,
                errors, default=0,
            )
        fields |= {
            "description": str(pick("description", "")).strip(),
            "kind": fkind,
            "bonuses": bonuses,
            "trader_offers": trader_offers,
        }
    elif kind == "ship":
        faction = str(pick("faction", "")).strip()
        if len(faction) > 32:
            errors.append("фракция: код до 32 символов")
        fields |= {
            "faction": faction,  # код; в id — при записи
            "base_stats": {
                "max_hull": _int("max_hull", 100, 1, 100000),
                "fuel_capacity": _int("fuel_capacity", 50, 0, 100000),
                "attack": _int("attack", 5, 0, 10000),
                "defense": _int("defense", 5, 0, 10000),
            },
            "module_slots": _int("module_slots", 3, 0, 20),
            "description": str(pick("description", "")).strip(),
            "price_quant": _int("price_quant", 0, 0, 100000000),
            "price_eon": _int("price_eon", 0, 0, 1000000),
            "min_reputation": _int("min_reputation", 0, 0, 10000000),
        }
    elif kind == "module":
        mkind = str(pick("kind", "skill")).strip()
        if mkind not in ("ability", "skill"):
            errors.append("тип модуля: ability|skill")
        faction = str(pick("faction", "")).strip()
        if len(faction) > 32:
            errors.append("фракция: код до 32 символов")
        fields |= {
            "description": str(pick("description", "")).strip(),
            "kind": mkind,
            "faction": faction,  # код; в id — при записи
            "params": _json("params", {}, dict),
            "max_per_ship": _int("max_per_ship", 1, 1, 20),
            "in_combat_restrictions": _json("in_combat_restrictions", {}, dict),
        }
    elif kind == "story":
        chapter = _int("chapter", 1, 1, 1000)
        step = _int("step", 1, 1, 1000)
        script = _json("script", {}, dict)
        if not str(script.get("text", "")).strip():
            errors.append("script.text: текст шага обязателен")
        choices = script.get("choices")
        if not isinstance(choices, list) or not choices:
            errors.append("script.choices: нужен непустой список выборов")
        else:
            for cidx, ch in enumerate(choices, 1):
                if not isinstance(ch, dict) or not str(ch.get("text", "")).strip():
                    errors.append(f"script.choices[{cidx}]: текст кнопки обязателен")
        fields |= {"description": str(pick("description", "")).strip(),
                   "chapter": chapter, "step": step, "script": script}
    else:  # recipe
        result_code = str(pick("result_item_code", "")).strip()
        if not result_code:
            errors.append("код предмета результата обязателен")
        elif len(result_code) > 64:
            errors.append("код предмета результата: до 64 символов")
        result_module = str(pick("result_module_code", "")).strip()
        if len(result_module) > 64:
            errors.append("код модуля результата: до 64 символов")
        materials = _json("materials", [], list)
        for idx, mat in enumerate(materials, 1):
            label = f"materials[{idx}]"
            if not isinstance(mat, dict):
                errors.append(f"{label}: объект {{'code', 'qty'}}")
                continue
            mat_code = str(mat.get("code", "")).strip()
            if not mat_code:
                errors.append(f"{label}.code: код предмета обязателен")
            elif len(mat_code) > 64:
                errors.append(f"{label}.code: до 64 символов")
            _check_int(mat.get("qty", 0), f"{label}.qty", 1, 1_000_000, errors)
        fields |= {
            "result_item_code": result_code,
            "result_module_code": result_module or None,
            "result_qty": _int("result_qty", 1, 1, 1000),
            "materials": materials,
            "duration_sec": _int("duration_sec", 60, 0, 604800),
            "cancel_return_pct": _int("cancel_return_pct", 50, 0, 100),
            "requirements": _json("requirements", {}, dict),
        }
    if errors:
        raise DomainError(
            "bad_content", "Ошибка при сохранении. Некорректные значения полей: " + "; ".join(errors)
        )
    return fields

async def _validate_recipe_items(session: AsyncSession, fields: dict[str, Any]) -> None:
    """Предмет результата, модуль результата и материалы рецепта должны существовать."""
    codes = {str(fields["result_item_code"])}
    for material in fields.get("materials", []):
        if isinstance(material, dict):
            codes.add(str(material.get("code", "")))
    codes.discard("")
    existing = set(
        (await session.scalars(sa.select(ItemTemplate.code).where(ItemTemplate.code.in_(codes)))).all()
    )
    missing = sorted(codes - existing)
    result_module = fields.get("result_module_code")
    if result_module:
        module_exists = await session.scalar(
            sa.select(ModuleTemplate.id).where(ModuleTemplate.code == str(result_module))
        )
        if module_exists is None:
            missing.append(f"модуль {result_module}")
    if missing:
        raise DomainError(
            "bad_content",
            "Ошибка при сохранении. Некорректные значения полей: "
            f"предмет не существует: {', '.join(missing)}",
        )


async def create_content(
    session: AsyncSession, admin: AdminUser, kind: str, data: dict[str, Any]
) -> dict[str, Any]:
    model = CONTENT_KINDS.get(kind)
    if model is None:
        raise DomainError("bad_kind", f"Тип контента: {'|'.join(CONTENT_KINDS)}.")
    _require_content_role(admin, kind)
    fields = _validate_content(kind, data, create=True)
    if kind == "recipe":
        await _validate_recipe_items(session, fields)
    faction_code = (
        str(fields.pop("faction", "") or "") if kind in ("ship", "enemy", "module") else ""
    )
    if kind in ("ship", "enemy", "module"):
        fields["faction_id"] = await _resolve_faction(session, faction_code)
    if await session.scalar(sa.select(model).where(model.code == fields["code"])) is not None:
        raise DomainError(
            "bad_content",
            f"Ошибка при сохранении. Некорректные значения полей: «{fields['code']}» уже существует",
        )
    row = model(**fields)
    session.add(row)
    await audit(
        session, admin, "create_content", target_type=kind, target_id=fields["code"],
        after={"name": fields["name"]},
    )
    await session.flush()
    return _content_to_dict(kind, row, faction_code=faction_code)


async def _resolve_faction(session: AsyncSession, faction_code: str) -> Any:
    """Код фракции → id (пусто = без фракции); несуществующая — ошибка валидации."""
    if not faction_code:
        return None
    faction_id = await session.scalar(sa.select(Faction.id).where(Faction.code == faction_code))
    if faction_id is None:
        raise DomainError(
            "bad_content",
            "Ошибка при сохранении. Некорректные значения полей: "
            f"фракция «{faction_code}» не существует",
        )
    return faction_id


async def update_content(
    session: AsyncSession, admin: AdminUser, kind: str, code: str, data: dict[str, Any]
) -> dict[str, Any]:
    model = CONTENT_KINDS.get(kind)
    if model is None:
        raise DomainError("bad_kind", f"Тип контента: {'|'.join(CONTENT_KINDS)}.")
    _require_content_role(admin, kind)
    row = await session.scalar(sa.select(model).where(model.code == code))
    if row is None:
        raise DomainError("not_found", f"Контент «{code}» не найден.")
    faction_code = ""
    if kind in ("ship", "enemy", "module"):
        faction_code = (
            str(
                await session.scalar(
                    sa.select(Faction.code).where(Faction.id == row.faction_id)
                )
                or ""
            )
            if row.faction_id
            else ""
        )
    before = _content_to_dict(kind, row, faction_code=faction_code)
    fields = _validate_content(
        kind, {**data, "code": code}, create=False, current=before
    )
    if kind == "recipe":
        await _validate_recipe_items(session, fields)
    new_faction_code = (
        str(fields.pop("faction", "") or "") if kind in ("ship", "enemy", "module") else ""
    )
    if kind in ("ship", "enemy", "module"):
        fields["faction_id"] = await _resolve_faction(session, new_faction_code)
    for key, value in fields.items():
        if key != "code":
            setattr(row, key, value)
    await audit(
        session, admin, "update_content", target_type=kind, target_id=code,
        before=before, after=_content_to_dict(kind, row, faction_code=new_faction_code),
    )
    await session.flush()
    return _content_to_dict(kind, row, faction_code=new_faction_code)


async def delete_content(
    session: AsyncSession, admin: AdminUser, kind: str, code: str
) -> dict[str, Any]:
    """Удаление: жёсткое, если контент нигде не используется; иначе — архив.

    События/задания/рецепты обычно связаны с историей игроков (FK) — тогда
    status='archived': из игры контент исчезает, история сохраняется. У кораблей,
    фракций и врагов архива нет: занятый объект — понятная ошибка, не 500.
    """
    model = CONTENT_KINDS.get(kind)
    if model is None:
        raise DomainError("bad_kind", f"Тип контента: {'|'.join(CONTENT_KINDS)}.")
    _require_content_role(admin, kind)
    row = await session.scalar(sa.select(model).where(model.code == code))
    if row is None:
        raise DomainError("not_found", f"Контент «{code}» не найден.")
    name = str(row.name)
    before = _content_to_dict(kind, row)
    mode = "hard"
    if kind == "faction":
        players = int(
            await session.scalar(
                sa.select(sa.func.count()).select_from(Character).where(
                    Character.faction_id == row.id
                )
            )
            or 0
        )
        enemies = int(
            await session.scalar(
                sa.select(sa.func.count()).select_from(EnemyTemplate).where(
                    EnemyTemplate.faction_id == row.id
                )
            )
            or 0
        )
        if players or enemies:
            raise DomainError(
                "bad_content",
                "Ошибка: фракция используется "
                f"(игроков: {players}, врагов: {enemies}) — удаление невозможно.",
            )
    if kind == "enemy":
        fights = int(
            await session.scalar(
                sa.select(sa.func.count()).select_from(Battle).where(
                    Battle.enemy_template_id == row.id
                )
            )
            or 0
        )
        if fights:
            raise DomainError(
                "bad_content",
                f"Ошибка: враг участвовал в боях ({fights}) — удаление невозможно.",
            )
    if kind == "ship":
        used = int(
            await session.scalar(
                sa.select(sa.func.count()).select_from(Ship).where(Ship.template_id == row.id)
            )
            or 0
        )
        if used:
            raise DomainError(
                "bad_content",
                f"Ошибка: корабль «{name}» используется игроками ({used}) — удаление невозможно.",
            )
    if kind == "module":
        # ModuleInstance → RESTRICT: жёсткое удаление занятого модуля дало бы 500
        used = int(
            await session.scalar(
                sa.select(sa.func.count()).select_from(ModuleInstance)
                .where(ModuleInstance.template_id == row.id)
            )
            or 0
        )
        if used:
            raise DomainError(
                "bad_content",
                f"Ошибка: модуль «{name}» есть у игроков ({used}) — "
                "удаление невозможно; снимите его с публикации.",
            )
    if kind == "quest":
        # CharacterQuest → CASCADE: жёсткое удаление стёрло бы прогресс игроков
        used = int(
            await session.scalar(
                sa.select(sa.func.count())
                .select_from(CharacterQuest)
                .where(CharacterQuest.quest_id == row.id)
            )
            or 0
        )
        if used:
            mode = "archived"
    if kind == "event":
        # ExpeditionEvent → RESTRICT: история событий игроков не стирается
        used = int(
            await session.scalar(
                sa.select(sa.func.count())
                .select_from(ExpeditionEvent)
                .where(ExpeditionEvent.event_template_id == row.id)
            )
            or 0
        )
        if used:
            mode = "archived"
    if kind == "recipe":
        # CraftJob → RESTRICT: заказы крафта не должны ломаться
        used = int(
            await session.scalar(
                sa.select(sa.func.count())
                .select_from(CraftJob)
                .where(CraftJob.recipe_id == row.id)
            )
            or 0
        )
        if used:
            mode = "archived"
    if mode == "hard":
        try:
            async with session.begin_nested():
                await session.delete(row)
                await session.flush()
        except sa.exc.IntegrityError as exc:
            if kind not in ("event", "recipe", "quest"):
                raise DomainError(
                    "bad_content",
                    f"Ошибка: «{name}» используется в других данных — удаление невозможно.",
                ) from exc
            mode = "archived"
            row = await session.scalar(sa.select(model).where(model.code == code))
            if row is None:  # параллельное удаление — считаем, что цель уже удалена
                raise DomainError("not_found", f"Контент «{code}» не найден.") from exc
            row.status = "archived"
            await session.flush()
    else:
        row.status = "archived"
        await session.flush()
    await audit(
        session, admin, "delete_content", target_type=kind, target_id=code,
        before=before, after={"mode": mode},
    )
    return {"code": code, "mode": mode}


# --- структурированные секции конфигурации (вкладки «Конфигурации») ---------------------

# (key, label, type[int|str|json], min, max)
CONFIG_SECTIONS: dict[str, tuple[str, list[tuple[str, str, str, float | None, float | None]]]] = {
    "character": ("Базовые параметры персонажа", [
        ("inventory.base_size", "Размер инвентаря (слотов)", "int", 1, 1000),
        ("warehouse.base_size", "Размер склада (слотов)", "int", 1, 1000),
        ("names.min_length", "Минимальная длина имени", "int", 1, 64),
        ("names.max_length", "Максимальная длина имени", "int", 1, 64),
        ("subscription.inventory_bonus_pct", "Бонус инвентаря по подписке, %", "int", 0, 500),
        ("subscription.craft_slots_bonus", "Доп. слот крафта по подписке", "int", 0, 10),
        ("ship.patch_duration_sec", "Длительность ремонта («Залатать»), сек", "int", 1, 86400),
        ("progression.reset_item", "Предмет за сброс сборки (код)", "str", None, None),
        ("progression.reset_base_qty", "Кол-во предметов за сброс (база)", "int", 0, 100000),
        ("progression.reset_formula", "Формула роста стоимости сброса", "str", None, None),
        ("module.level_thresholds", "Пороги уровней модулей (JSON-список)", "json", None, None),
        ("sidejob.duration_sec", "Подработка: длительность смены, сек", "int", 60, 604800),
        ("sidejob.kit_min", "Подработка: ремкомплектов от", "int", 0, 100),
        ("sidejob.kit_max", "Подработка: ремкомплектов до", "int", 0, 100),
        ("sidejob.quant_min", "Подработка: квантов от", "int", 0, 100000),
        ("sidejob.quant_max", "Подработка: квантов до", "int", 0, 100000),
    ]),
    "expedition": ("Экспедиции и возвращение", [
        ("expedition.event_cooldown_base_sec", "Пауза между событиями (база), сек", "int", 0, 3600),
        ("expedition.event_cooldown_per_2fuel_sec", "…+ сек за каждые 2 ед. потраченного топлива", "int", 0, 100),
        ("expedition.queue_length", "Длина очереди событий", "int", 1, 100),
        ("expedition.return_delay_sec", "Задержка возвращения в космопорт, сек", "int", 0, 86400),
        ("fuel_empty.malfunctions", "Поломки при пустом баке", "int", 0, 100),
        ("malfunction.negative_chance_pct", "Шанс поломки при негативном исходе события/боя, %", "int", 0, 100),
        ("patch.ambush_chance_pct", "Шанс засады во время «Залатать», %", "int", 0, 100),
        ("messages.status_delay_sec", "Задержка сообщения о состоянии корабля после боя, сек", "int", 0, 60),
        ("messages.event_status_delay_sec", "Пауза перед «Состоянием корабля» после итогов события, сек", "int", 0, 120),
        ("luck.malfunction_base_pct", "Удача < 0: базовый шанс внеплановой поломки, %", "float", 0, 100),
        ("luck.malfunction_per_pct", "…+ % за каждое очко удачи ниже нуля", "float", 0, 100),
        ("luck.malfunction_cap_pct", "…максимум, %", "float", 0, 100),
        ("luck.loot_penalty_per_pct", "Удача < 0: штраф дропа за очко ниже нуля, %", "float", 0, 100),
        ("luck.loot_penalty_cap_pct", "…максимальный штраф дропа, %", "float", 0, 100),
        ("defeat.malfunctions", "Поломки при поражении", "int", 0, 100),
        ("defeat.loss_min_pct", "Потеря добычи при поражении: от, %", "int", 0, 100),
        ("defeat.loss_max_pct", "Потеря добычи при поражении: до, %", "int", 0, 100),
        ("expedition.faction_quest_chance_pct", "Шанс посланника нейтральной фракции, %", "int", 0, 100),
        ("expedition.trader_chance_pct", "Шанс торговца нейтральной фракции, %", "int", 0, 100),
        ("expedition.fuel_cache_low_pct", "Топливный тайник: шанс при топливе <50%, %", "float", 0, 100),
        ("expedition.fuel_cache_critical_pct", "Топливный тайник: шанс при топливе <25%, %", "float", 0, 100),
        ("expedition.fuel_cache_low_below_pct", "Топливный тайник: порог «мало», % запаса", "float", 0, 100),
        ("expedition.fuel_cache_critical_below_pct", "Топливный тайник: порог «критично», % запаса", "float", 0, 100),
        ("danger.low_max", "Опасность «низкая»: до", "int", 1, 10),
        ("danger.high_min", "Опасность «высокая»: от", "int", 1, 10),
        ("expedition.elite_unlock_wins", "Побед до элитных событий", "int", 0, 1000),
        ("neutral.dispute_chance_pct", "Шанс события «Разрешение спора», %", "int", 0, 100),
        ("neutral.help_chance_pct", "Шанс события «Нужна помощь», %", "int", 0, 100),
        ("neutral.relic_chance_pct", "Шанс скупщика реликвий (при наличии осколков), %", "int", 0, 100),
        ("neutral.dispute_rep", "Репутация за поддержку стороны в споре", "int", 0, 100000),
        ("neutral.help_rep_common", "Репутация за помощь: обычная деталь", "int", 0, 100000),
        ("neutral.help_rep_rare", "Репутация за помощь: редкая деталь", "int", 0, 100000),
        ("neutral.help_rep_epic", "Репутация за помощь: эпическая деталь", "int", 0, 100000),
        ("neutral.relic_rep", "Репутация за продажу реликвий скупщику", "int", 0, 100000),
        ("dodge.waves_min", "Уклонение: волн от", "int", 1, 50),
        ("dodge.waves_max", "Уклонение: волн до", "int", 1, 50),
        ("dodge.wait_min_sec", "Уклонение: пауза перед волной от, сек", "int", 1, 300),
        ("dodge.wait_max_sec", "Уклонение: пауза перед волной до, сек", "int", 1, 300),
        ("dodge.window_sec", "Уклонение: окно реакции на сигнал, сек", "int", 1, 60),
        ("dodge.damage_pct", "Уклонение: урон за пропуск волны, % от макс. прочности", "int", 0, 100),
        ("dodge.quant_min", "Уклонение: награда квантов от", "int", 0, 100000),
        ("dodge.quant_max", "Уклонение: награда квантов до", "int", 0, 100000),
        ("search.min_sec", "Поиск: мин. время попытки, сек", "int", 1, 3600),
        ("search.max_sec", "Поиск: макс. время попытки, сек", "int", 1, 3600),
        ("search.react_window_sec", "Поиск: окно реакции, сек", "int", 1, 300),
        ("search.bonus_chance_pct", "Поиск: шанс бонусных попыток, %", "int", 0, 100),
        ("search.bonus_min", "Поиск: бонусных попыток от", "int", 0, 10),
        ("search.bonus_max", "Поиск: бонусных попыток до", "int", 0, 10),
        ("search.quant_min", "Поиск: квантов за находку от", "int", 0, 100000),
        ("search.quant_max", "Поиск: квантов за находку до", "int", 0, 100000),
    ]),
    "reputation": ("Репутация и фракции", [
        ("reputation.start_value", "Стартовая репутация со своей фракцией", "int", -100000, 100000),
        ("faction.join_penalty", "Репутация с остальными игровыми фракциями при вступлении", "int", -100000, 0),
        ("reputation.hatred_below", "Ненависть: репутация ниже", "int", -1000000, 0),
        ("reputation.friendly_from", "Дружелюбие: репутация от", "int", 0, 1000000),
        ("reputation.exalted_from", "Превознесение: репутация от", "int", 0, 10000000),
        ("quests.own_faction_rep", "Репутация со своей фракцией за задание цепочки", "int", 0, 100000),
        ("reputation.weight_scale", "Масштаб влияния репутации на встречи (враги/PvP)", "int", 100, 1000000),
        ("relation.trade_from", "Отношения фракций: Торговля от", "int", 0, 1000000000000),
        ("relation.partnership_from", "Отношения фракций: Партнёрство от", "int", 0, 1000000000000),
        ("relation.trust_from", "Отношения фракций: Доверие от", "int", 0, 1000000000000),
        ("relation.alliance_from", "Отношения фракций: Союзничество от", "int", 0, 1000000000000),
        ("relation.feud_below", "Отношения фракций: Вражда ниже", "int", -1000000000000, 0),
        ("relation.war_below", "Отношения фракций: Война ниже", "int", -1000000000000, 0),
    ]),
    "workshop": ("Мастерская", [
        ("workshop.refuel_price_quant", "Цена заправки, Квантов", "int", 0, 1000000),
        ("workshop.refuel_cooldown_sec", "Кулдаун заправки, сек (подписка ÷2)", "int", 0, 604800),
        ("repair.quant_per_hull", "Ремонт: Квантов за 1 прочности", "int", 0, 100000),
        ("repair.quant_per_malfunction", "Ремонт: Квантов за 1 поломку", "int", 0, 1000000),
        ("ship.upgrade_cost_base", "Прокачка корабля: базовая цена, модульных ядер", "int", 1, 100000000),
        ("ship.upgrade_cost_growth", "Прокачка корабля: рост цены (множитель)", "int", 1, 10),
    ]),
    "combat": ("Бой", [
        ("combat.retreat_chance_pct", "Шанс отступления, %", "int", 0, 100),
        ("combat.retreat_damage_chance_pct", "Шанс урона при отступлении, %", "int", 0, 100),
        ("combat.retreat_damage_amount", "Урон при неудачном отступлении", "int", 0, 1000),
        ("combat.retreat_malfunction_chance_pct", "Шанс поломки при отступлении, %", "int", 0, 100),
        ("combat.damage_spread_pct", "Разброс урона, %", "int", 0, 100),
        ("combat.consumables_per_turn", "Расходников за ход", "int", 0, 10),
        ("combat.chance_low_max", "Шанс «низкий»: до, %", "int", 0, 100),
        ("combat.chance_high_min", "Шанс «высокий»: от, %", "int", 0, 100),
        ("combat.min_hit_pct", "Мин. шанс попадания (пол), %", "int", 0, 100),
        ("combat.crit_chance_base", "Базовый шанс крита, %", "int", 0, 100),
        ("combat.crit_damage_base", "Базовый доп. урон крита, %", "int", 0, 500),
        ("enemy.scale_enabled", "Масштабировать врагов под потенциал (0/1)", "int", 0, 1),
        ("enemy.tier_factor_normal", "Целевой БП врага: обычный, % от БП игрока", "int", 1, 1000),
        ("enemy.tier_factor_dangerous", "Целевой БП врага: опасный, % от БП игрока", "int", 1, 1000),
        ("enemy.tier_factor_elite", "Целевой БП врага: элитный, % от БП игрока", "int", 1, 1000),
        ("enemy.tier_factor_boss", "Целевой БП врага: босс, % от БП игрока", "int", 1, 1000),
        ("combat.victory_quant_min", "Кванты за победу: от", "int", 0, 100000),
        ("combat.victory_quant_max", "Кванты за победу: до", "int", 0, 100000),
        ("combat.eon_reward_chance_pct", "Шанс награды Эонами вместо квантов, %", "int", 0, 100),
        ("combat.eon_reward_min", "Эонов за победу: от", "int", 0, 1000),
        ("combat.eon_reward_max", "Эонов за победу: до", "int", 0, 1000),
        ("combat.allowed_consumables", "Разрешённые расходники (JSON-список)", "json", None, None),
    ]),
    "adaptive": ("Адаптивная сложность", [
        ("adaptive.step_pct", "Шаг смещения сложности, %", "float", 0.1, 100),
        ("adaptive.cap_pct", "Максимум смещения (±), %", "float", 1, 100),
        ("adaptive.recover_kills", "Убийств без смерти на шаг восстановления", "int", 1, 100),
        ("adaptive.empower_kills", "Убийств без смерти на шаг усиления", "int", 1, 100),
    ]),
    "tips": ("Подсказки", [
        ("tips.enabled", "Показывать подсказки (0/1)", "int", 0, 1),
        ("tips.delay_sec", "Задержка сообщения-подсказки, сек", "int", 0, 300),
        ("tips.list", "Подсказки (JSON-список строк)", "json", None, None),
    ]),
    "travel": ("Путешествие", [
        ("travel.texts", "Тексты экрана путешествия (JSON-список строк)", "json", None, None),
    ]),
    "pvp": ("PvP", [
        ("pvp.chance_pct", "Шанс PvP-перехвата в экспедиции, %", "int", 0, 100),
        ("pvp.bp_spread_pct", "Разброс боевого потенциала соперника, ±%", "int", 1, 100),
        ("pvp.quant_steal_pct", "Доля квантов победителя от кошелька проигравшего, %", "int", 0, 100),
        ("pvp.quant_steal_max", "Максимум квантов за перехват", "int", 0, 1000000),
        ("pvp.candidates", "Кандидатов на подбор за раз", "int", 1, 100),
        ("pvp.win_rep_own", "Репутация со своей фракцией за PvP-победу", "int", 0, 100000),
        ("pvp.win_rep_enemy", "Репутация с фракцией соперника за PvP-победу", "int", -100000, 0),
    ]),
    "pvp_rt": ("PvP онлайн (реальный)", [
        ("pvp_rt.turn_sec", "Таймер хода, сек (просрочка = поражение)", "int", 10, 3600),
        ("pvp_rt.online_sec", "Онлайн: активность за, сек", "int", 30, 3600),
        ("pvp_rt.challenge_timeout_sec", "Время ответа на вызов, сек", "int", 10, 3600),
        ("pvp_rt.arena_bp_spread_pct", "Арена: разброс боевого потенциала, ±%", "int", 1, 100),
        ("bounty.top_n", "Охота за меткой: топ-N рейтинга носит метку", "int", 3, 50),
        ("bounty.bonus_quant", "Охота за меткой: бонус за победу, квантов", "int", 0, 10000),
        ("season.length_weeks", "Сезон PvP: длительность, недель", "int", 1, 12),
        ("chat.azimuth", "Чат Вольной Лиги: peer_id VK (2000000000+N)", "str", None, None),
        ("chat.helion", "Чат Конкордата: peer_id VK (2000000000+N)", "str", None, None),
        ("chat.cinder", "Чат Пепельного Предела: peer_id VK (2000000000+N)", "str", None, None),
        ("chat.lumen", "Чат Синода Эонов: peer_id VK (2000000000+N)", "str", None, None),
    ]),
    "weekly": ("Недельный цикл (босс и мутаторы)", [
        ("nboss.max_rounds", "Босс флотилии: лимит раундов боя", "int", 3, 50),
        ("nboss.energy_max", "Босс флотилии: базовая энергия атак", "int", 1, 20),
        ("nboss.energy_recharge_sec", "Босс флотилии: восстановление 1⚡, сек", "int", 300, 86400),
        ("nboss.attacks_per_week", "Босс флотилии: расчёт атак игрока за неделю (HP)", "int", 7, 200),
        ("nboss.hp_min", "Босс флотилии: минимальный HP", "int", 10000, 100000000),
        ("nboss.hp_factor", "Босс флотилии: множитель HP", "float", 1, 100),
        ("nboss.sys_base_cost", "Вклад босса: базовая стоимость уровня объекта", "int", 5, 100000),
        ("nboss.sys_growth", "Вклад босса: рост цены уровня (геом. прогрессия)", "float", 1.05, 5),
        ("nboss.reward_per_100dmg", "Босс флотилии: квантов за 100 урона в бою", "int", 0, 1000),
        ("nboss.reward_per_round", "Босс флотилии: квантов за раунд выживания", "int", 0, 1000),
        ("nboss.cores_per_point", "Босс: ядер за очко вклада (база до порога)", "float", 0, 10),
        ("nboss.cores_threshold", "Босс: порог снижения коэффициента ядер", "int", 10, 100000),
        ("nboss.cores_per_point_reduced", "Босс: ядер за очко после порога", "float", 0, 10),
        ("nboss.rank_bonus_cores", "Босс: ядра топ-3/10/25 (JSON)", "json", None, None),
        ("nboss.rank_limits", "Босс: лимиты топов [3, 10, 25] (JSON)", "json", None, None),
        ("threat.session_sec", "Космоугроза: длительность сессии, сек", "int", 300, 86400),
        ("threat.hp_min", "Космоугроза: минимальная прочность организма", "int", 1000, 100000000),
        ("threat.hp_factor", "Космоугроза: HP = потенциал фракции × N", "float", 1, 100),
        ("threat.hull_factor", "Космоугроза: корпус флотилии = потенциал × N", "float", 1, 20),
        ("threat.daily_reward_per_session", "Космоугроза: квантов за сессию участия в день", "int", 0, 5000),
        ("threat.debuff_quant_mult", "Космоугроза: множитель добычи квантов после поражения", "float", 0.1, 1),
        ("threat.debuff_repair_mult", "Космоугроза: множитель стоимости ремонта после поражения", "float", 1, 5),
        ("shipsys.rep_per_level", "Системы корабля: репутация за уровень улучшения", "int", 0, 100000),
        ("shipsys.minutes_per_level", "Системы корабля: минуты крафта на уровень", "int", 1, 600),
        ("shipsys.rush_eon_per_level", "Системы корабля: Эонов за ускорение (за уровень)", "int", 0, 500),
        ("trader.markup_pct", "Скупщик: наценка к рыночной цене, %", "float", 0, 50),
        ("trader.max_qty", "Скупщик: максимум выкупа товаров за встречу", "int", 1, 100),
        ("trader.min_deals", "Скупщик: минимум сделок за 7 дней для цены рынка", "int", 0, 100),
        ("trader.clamp_pct", "Скупщик: рамки цены ±% от базовой", "float", 1, 100),
        ("trader.goods_rep", "Скупщик: репутация за выкуп торгового товара", "int", 0, 5000),
        ("chat.moderators", "Чаты фракций: vk id модераторов через запятую", "str", None, None),
        ("station.shift_hours", "Станция: длительность смены, часов", "float", 1, 12),
        ("station.max_shift_hours", "Станция: максимум часов за смену", "float", 1, 24),
        ("station.hours_per_player", "Станция: цель в часах на игрока фракции", "float", 0.5, 100),
        ("station.cores_base", "Станция: ядра гарантированно всем", "int", 0, 1000),
        ("station.cores_per_hour", "Станция: ядра за час вклада", "float", 0, 100),
        ("station.quant_per_hour", "Станция: кванты за час вклада", "int", 0, 100000),
        ("station.veteran_hours", "Станция: ветеран стройки: порог часов", "float", 1, 100),
        ("station.veteran_item", "Станция: предмет ветерана (код)", "str", None, None),
        ("station.veteran_item_qty", "Станция: количество предмета ветерана", "int", 1, 100),
        ("mutators.enabled", "Мутаторы недели: включены (true/false)", "str", None, None),
    ]),
    "war": ("Война фракций", [
        ("war.relation_threshold", "Порог отношений для перехода к войне", "int", -1000000, 0),
        ("war.tension_max_days", "Стадия напряжения: макс. дней", "float", 0.1, 365),
        ("war.prep_days", "Стадия подготовки: дней", "float", 0.1, 365),
        ("war.war_days", "Стадия войны: дней", "float", 0.1, 365),
        ("war.relation_recovery_per_day", "Восстановление отношений вне цикла, в день", "int", 0, 100000),
        ("war.prep_goal_points", "Цель снабжения фракции, очков", "int", 1000, 100000000),
        ("war.prep_buff_per_milestone", "Бафф за веху снабжения (25/50/75/100%), %", "float", 0, 100),
        ("war.overflow_rate", "Перелив снабжения сверх цели в очки войны, коэфф.", "float", 0, 1),
        ("war.provocation_relation", "Удар по отношениям за провокацию", "int", -100000, 0),
        ("war.provocation_chance_pct", "Шанс ивента провокации, %", "float", 0, 100),
        ("war.points_normal", "Очки за бой: normal", "int", 0, 100000),
        ("war.points_dangerous", "Очки за бой: dangerous", "int", 0, 100000),
        ("war.points_elite", "Очки за бой: elite", "int", 0, 100000),
        ("war.points_boss", "Очки за бой: boss", "int", 0, 100000),
        ("war.points_dodge", "Очки за облёт астероидного роя", "int", 0, 100000),
        ("war.points_search", "Очки за успешный поиск", "int", 0, 100000),
        ("war.points_flagship_kill", "Бонус за уничтожение флагмана", "int", 0, 1000000),
        ("war.underdog_bonus_cap", "Underdog-бонус меньшей фракции, макс. %", "float", 0, 100),
        ("war.winner_buff_pct", "Бафф победителя, %", "float", 0, 100),
        ("war.loser_buff_pct", "Бафф проигравшего, %", "float", 0, 100),
        ("war.buff_days", "Срок баффа после войны, дней", "int", 1, 365),
        ("war.tier2_eons", "Эоны за вклад ≥ 2000", "int", 0, 100000),
        ("war.tier3_eons", "Эоны за вклад ≥ 5000", "int", 0, 100000),
        ("war.top10_eons", "Эоны топ-10 победителей", "int", 0, 100000),
        ("war.donate_points_common", "Сдача: очки за обычный предмет", "int", 0, 100000),
        ("war.donate_points_rare", "Сдача: очки за редкий предмет", "int", 0, 100000),
        ("war.donate_points_epic", "Сдача: очки за эпический предмет", "int", 0, 100000),
        ("war.donate_points_unique", "Сдача: очки за уникальный предмет", "int", 0, 100000),
        ("war.legacy_enabled", "Старый цикл войны (legacy): включён (true/false)", "str", None, None),
        ("war2.daily_cap", "Фронт: дневной потолок сырого вклада", "int", 1, 1000000),
        ("war2.quant_per_point", "Фронт: квантов за сырое очко", "int", 0, 1000),
        ("war2.daily_bonus_quant", "Фронт: бонус дневной планки, квантов", "int", 0, 1000000),
        ("war2.points.ration", "Фронт: очки за пищевой концентрат", "int", 0, 100000),
        ("war2.points.ammo", "Фронт: очки за патронный ящик", "int", 0, 100000),
        ("war2.points.fuel", "Фронт: очки за топливный контейнер", "int", 0, 100000),
        ("war2.points.pve", "Фронт: очки за победу над патрулем", "int", 0, 100000),
        ("war2.points.pvp", "Фронт: очки за PvP-победу (scout/fire)", "int", 0, 100000),
        ("war2.points.pvp_supply", "Фронт: очки за PvP-победу (supply)", "int", 0, 100000),
        ("war2.pve_inject_pct", "Фронт: шанс патруля противника в экспедиции, %", "float", 0, 100),
        ("war2.supply_mult_supply", "Фронт: вес сдачи в снабжении", "float", 0, 10),
        ("war2.supply_mult_scout", "Фронт: вес сдачи в разведке", "float", 0, 10),
        ("war2.supply_mult_fire", "Фронт: вес сдачи в огне фронта", "float", 0, 10),
        ("war2.week_min_points", "Фронт: порог недельной награды, очков", "int", 1, 1000000),
        ("war2.winner_cores", "Фронт: ядра победившей стороны", "int", 0, 100000),
        ("war2.winner_quant", "Фронт: кванты победившей стороны", "int", 0, 10000000),
        ("war2.loser_cores", "Фронт: ядра проигравшей стороны", "int", 0, 100000),
        ("war2.loser_quant", "Фронт: кванты проигравшей стороны", "int", 0, 10000000),
        ("war2.top_eons", "Фронт: Эоны топ-1 фракции", "int", 0, 100000),
        ("war2.top_cores", "Фронт: ядра топ-1 фракции", "int", 0, 100000),
    ]),
    "economy": ("Экономика и рынок", [
        ("eon.rub_rate", "Курс: 1 Эон = N руб.", "int", 1, 1000),
        ("market.reference_price_quant", "Референс-цена Эона, квантов", "int", 1, 1000000),
        ("market.max_deviation_pct", "Макс. отклонение цены ордера, %", "int", 0, 100),
        ("market.order_min_eon", "Минимальный ордер, Эонов", "int", 1, 1000000),
        ("market.order_max_eon", "Максимальный ордер, Эонов", "int", 1, 1000000),
        ("market.exchange_spread_pct", "Спред мгновенного обмена, %", "int", 0, 100),
        ("market.exchange_drift_pct", "Дрейф курса за сделку, % от базовой цены", "int", 0, 100),
        ("auction.commission_pct", "Комиссия аукциона, %", "int", 0, 100),
        ("auction.duration_sec", "Длительность лота, сек", "int", 60, 604800),
        ("auction.max_lots", "Макс. лотов у игрока", "int", 1, 100),
        ("auction.max_lots_subscriber", "Макс. лотов (подписка)", "int", 1, 100),
        ("auction.cancel_return_sec", "Возврат снятого лота через, сек", "int", 0, 86400),
        ("transfer.commission_pct", "Комиссия перевода, %", "int", 0, 100),
        ("transfer.max_quant", "Макс. перевод, квантов", "int", 1, 100000000),
        ("transfer.confirm_threshold_quant", "Порог подтверждения перевода, квантов", "int", 0, 100000000),
        ("transfer.offer_ttl_sec", "Срок жизни заявки на перевод, сек", "int", 60, 604800),
    ]),
}

FACTION_BONUS_LABELS = {
    "trade_fee_discount_pct": "скидка на комиссию торговли, %",
    "hull_bonus_pct": "бонус прочности корпуса, %",
    "loot_bonus_pct": "бонус добычи, %",
    "xp_bonus_pct": "бонус опыта, %",
}

# пары «от/до»: (меньшее, большее, строгое_неравенство)
_SECTION_PAIRS: dict[str, list[tuple[str, str, bool]]] = {
    "character": [("names.min_length", "names.max_length", False)],
    "expedition": [
        ("defeat.loss_min_pct", "defeat.loss_max_pct", False),
        ("danger.low_max", "danger.high_min", True),
    ],
    "combat": [("combat.chance_low_max", "combat.chance_high_min", True)],
    "economy": [("market.order_min_eon", "market.order_max_eon", False)],
}


def _coerce_config_value(
    key: str, label: str, ftype: str, lo: float | None, hi: float | None, raw: Any
) -> Any:
    import json as _json

    if ftype == "int":
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError):
            raise DomainError("bad_config", f"«{label}»: целое число") from None
        if (lo is not None and value < lo) or (hi is not None and value > hi):
            raise DomainError("bad_config", f"«{label}»: от {lo} до {hi}")
        return value
    if ftype == "float":
        try:
            fvalue = float(str(raw).strip())
        except (TypeError, ValueError):
            raise DomainError("bad_config", f"«{label}»: число") from None
        if (lo is not None and fvalue < lo) or (hi is not None and fvalue > hi):
            raise DomainError("bad_config", f"«{label}»: от {lo} до {hi}")
        return fvalue
    if ftype == "json":
        if isinstance(raw, str):
            try:
                return _json.loads(raw)
            except ValueError:
                raise DomainError("bad_config", f"«{label}»: некорректный JSON") from None
        return raw
    text = str(raw).strip()
    if not text:
        raise DomainError("bad_config", f"«{label}»: не заполнено")
    return text


async def _faction_section_fields(session: AsyncSession) -> list[dict[str, Any]]:
    factions = (await session.scalars(sa.select(Faction).order_by(Faction.code))).all()
    fields: list[dict[str, Any]] = []
    for faction in factions:
        for key in sorted(faction.bonuses or {}):
            fields.append(
                {
                    "key": f"{faction.code}.{key}",
                    "label": f"{faction.name}: {FACTION_BONUS_LABELS.get(key, key)}",
                    "type": "int",
                    "min": -100,
                    "max": 1000,
                    "value": faction.bonuses[key],
                }
            )
    return fields


async def get_config_sections(session: AsyncSession, admin: AdminUser) -> dict[str, Any]:
    """Секции конфигурации с текущими значениями (вкладки «Конфигурации»)."""
    require_role(admin, "admin")
    sections: list[dict[str, Any]] = []
    for sid, (title, specs) in CONFIG_SECTIONS.items():
        fields = []
        for key, label, ftype, lo, hi in specs:
            fields.append(
                {
                    "key": key, "label": label, "type": ftype, "min": lo, "max": hi,
                    "value": await stores.get_param(session, key),
                }
            )
        sections.append({"id": sid, "title": title, "fields": fields})
    sections.append(
        {"id": "factions", "title": "Прибавки фракций", "fields": await _faction_section_fields(session)}
    )
    return {"sections": sections}


async def save_config_section(
    session: AsyncSession, admin: AdminUser, section_id: str, values: dict[str, Any]
) -> dict[str, Any]:
    """Сохранение вкладки целиком: валидация всех полей, затем запись (hot reload)."""
    require_role(admin, "admin")
    if section_id == "factions":
        return await _save_faction_section(session, admin, values)
    spec = CONFIG_SECTIONS.get(section_id)
    if spec is None:
        raise DomainError("bad_section", "Неизвестная вкладка конфигурации.")
    _, fields = spec
    coerced: dict[str, Any] = {}
    for key, label, ftype, lo, hi in fields:
        if key in values:
            raw = values[key]
        else:
            # Частичное сохранение: пропущенное поле оставляем как есть.
            current = await stores.get_param(session, key)
            if current is None:
                raise DomainError("bad_config", f"«{label}»: не заполнено")
            raw = current
        coerced[key] = _coerce_config_value(key, label, ftype, lo, hi, raw)
    for a, b, strict in _SECTION_PAIRS.get(section_id, []):
        if strict and not coerced[a] < coerced[b]:
            raise DomainError("bad_config", f"«{a}» должно быть строго меньше «{b}»")
        if not strict and coerced[a] > coerced[b]:
            raise DomainError("bad_config", f"«{a}» должно быть не больше «{b}»")
    for key, value in coerced.items():
        await set_config(session, admin, key, value)
    await session.flush()
    return await get_config_sections(session, admin)


async def _save_faction_section(
    session: AsyncSession, admin: AdminUser, values: dict[str, Any]
) -> dict[str, Any]:
    factions = {
        f.code: f for f in (await session.scalars(sa.select(Faction))).all()
    }
    changes: dict[str, Any] = {}
    for compound, raw in values.items():
        code, _, bonus_key = compound.partition(".")
        faction = factions.get(code)
        if faction is None or not bonus_key or bonus_key not in (faction.bonuses or {}):
            raise DomainError("bad_config", f"Неизвестная прибавка: {compound}")
        try:
            value = int(str(raw).strip())
        except (TypeError, ValueError):
            raise DomainError("bad_config", f"«{compound}»: целое число") from None
        if not -100 <= value <= 1000:
            raise DomainError("bad_config", f"«{compound}»: от -100 до 1000")
        if faction.bonuses[bonus_key] != value:
            changes[compound] = {"before": faction.bonuses[bonus_key], "after": value}
        faction.bonuses = {**faction.bonuses, bonus_key: value}
    if changes:
        await audit(
            session, admin, "set_config_section", target_type="factions",
            target_id="factions", after=changes,
        )
    await session.flush()
    return await get_config_sections(session, admin)


# --- аналитика (MVP) -------------------------------------------------------------------

# МСК без перехода на летнее время (UTC+3) — для журнала аудита в админ-панели
_MSK = timedelta(hours=3)
_STARTED_MONO = time.monotonic()  # аптайм процесса, поднявшего модуль

_AUDIT_ACTION_LABELS = {
    "set_config": "изменил конфиг",
    "ban_account": "забанил аккаунт",
    "unban_account": "разбанил аккаунт",
    "apply_effect": "наложил эффект",
    "set_content_status": "сменил статус контента",
    "create_admin": "создал администратора",
    "create_item": "создал предмет",
    "update_item": "изменил предмет",
    "create_content": "создал контент",
    "update_content": "изменил контент",
    "delete_content": "удалил контент",
    "health_check": "проверил работоспособность",
    "set_health_schedule": "настроил расписание проверок",
    "set_config_section": "изменил прибавки фракций",
}


def _rss_mb() -> float | None:
    """Память процесса (RSS/рабочий набор), МБ. stdlib: psapi (Windows) / resource (POSIX)."""
    try:
        import ctypes
        import ctypes.wintypes as wt

        class _PMC(ctypes.Structure):
            _fields_ = [
                ("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = _PMC()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.windll.kernel32
        kernel32.GetCurrentProcess.restype = wt.HANDLE  # иначе хендл режется до int
        psapi = ctypes.windll.psapi
        psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD]
        psapi.GetProcessMemoryInfo.restype = wt.BOOL
        if psapi.GetProcessMemoryInfo(
            kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
        ):
            return round(float(counters.WorkingSetSize) / 1024 / 1024, 1)
    except (AttributeError, OSError):
        try:
            import resource

            usage = resource.getrusage(resource.RUSAGE_SELF)  # type: ignore[attr-defined]
            return round(float(usage.ru_maxrss) / 1024, 1)
        except Exception:  # noqa: BLE001 — метрика опциональна
            return None
    return None


async def server_load(session: AsyncSession, admin: AdminUser) -> dict[str, Any]:
    """Нагрузка на сервер: CPU/память процесса API + состояние БД и очередей."""
    import asyncio
    import os

    require_role(admin, "admin")
    t0 = os.times()
    await asyncio.sleep(0.2)  # окно замера CPU
    t1 = os.times()
    cpu_pct = round(((t1.user - t0.user) + (t1.system - t0.system)) / 0.2 * 100)

    db_size = int(await session.scalar(sa.text("SELECT pg_database_size(current_database())")) or 0)
    db_conns = int(
        await session.scalar(
            sa.text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")
        )
        or 0
    )
    from app.models import Outbox, Timer

    timers_pending = int(
        await session.scalar(
            sa.select(sa.func.count()).select_from(Timer).where(Timer.status == "pending")
        )
        or 0
    )
    outbox_pending = int(
        await session.scalar(
            sa.select(sa.func.count()).select_from(Outbox).where(Outbox.status == "pending")
        )
        or 0
    )
    outbox_failed = int(
        await session.scalar(
            sa.select(sa.func.count()).select_from(Outbox).where(Outbox.status == "failed")
        )
        or 0
    )
    return {
        "cpu_percent": cpu_pct,
        "cpu_cores": os.cpu_count() or 1,
        "memory_mb": _rss_mb(),
        "uptime_sec": int(time.monotonic() - _STARTED_MONO),
        "db_size_mb": round(db_size / 1024 / 1024, 1),
        "db_connections": db_conns,
        "timers_pending": timers_pending,
        "outbox_pending": outbox_pending,
        "outbox_failed": outbox_failed,
    }


def _audit_summary(row: AuditLog) -> str:
    """Одна строка о сути изменения: действие + цель + краткая деталь.

    Подробности не нужны (ТЗ заказчика): для конфига — новое значение, для
    правок сущностей — список изменённых полей, для создания — имя объекта.
    """
    import json

    label = _AUDIT_ACTION_LABELS.get(row.action, row.action)
    target = f" {row.target_id}" if row.target_id else ""
    detail = ""
    if row.action == "set_config" and row.after is not None:
        value = json.dumps(row.after.get("value"), ensure_ascii=False, default=str)[:40]
        detail = f" → {value}"
    elif row.after is not None and row.before is not None:
        changed = [k for k, v in row.after.items() if row.before.get(k) != v]
        if changed:
            detail = " — поля: " + ", ".join(changed[:6])
    elif row.after is not None and row.after.get("name"):
        detail = f" — «{row.after['name']}»"
    elif row.after is not None and row.after.get("effect"):
        detail = f" — {row.after['effect']}"
    return f"{label}{target}{detail}"


async def audit_log_view(
    session: AsyncSession, admin: AdminUser, *, limit: int = 50
) -> dict[str, Any]:
    """Журнал аудита для админ-панели: время МСК, ключ, суть изменения."""
    require_role(admin, "admin")
    rows = (
        await session.scalars(sa.select(AuditLog).order_by(AuditLog.id.desc()).limit(limit))
    ).all()
    return {
        "entries": [
            {
                "time_msk": (row.at + _MSK).strftime("%d.%m.%Y %H:%M:%S"),
                "actor": f"{row.actor_id} ({row.actor_role})",
                "summary": _audit_summary(row),
            }
            for row in rows
        ]
    }


async def whoami(admin: AdminUser) -> dict[str, Any]:
    """Информация о ключе — для UI (показ роли и доступных разделов)."""
    return {"login": admin.login, "role": admin.role}


async def lookup_character(
    session: AsyncSession, admin: AdminUser, name: str
) -> list[dict[str, Any]]:
    """Поиск персонажей по имени: точное совпадение или подстрока (до 20)."""
    from core.names import normalize_name

    require_role(admin, "admin", "moderator")
    query = normalize_name(name).lower()
    if not query:
        raise DomainError("bad_query", "Введите имя персонажа для поиска.")
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = (
        await session.scalars(
            sa.select(Character)
            .where(
                Character.name_normalized.ilike(f"%{escaped}%", escape="\\"),
                Character.status == "active",
            )
            .order_by(Character.name)
            .limit(20)
        )
    ).all()
    return [
        {
            "character_id": str(c.id),
            "account_id": str(c.account_id),
            "name": c.name,
        }
        for c in rows
    ]


async def list_effects(session: AsyncSession, admin: AdminUser) -> list[dict[str, Any]]:
    """Белый список эффектов (для формы наложения)."""
    require_role(admin, "admin", "moderator")
    templates = (
        await session.scalars(sa.select(EffectTemplate).order_by(EffectTemplate.code))
    ).all()
    return [{"code": t.code, "scope": t.scope} for t in templates]


async def analytics(session: AsyncSession, admin: AdminUser) -> dict[str, Any]:
    require_role(admin, "admin")
    now = datetime.now(UTC)
    day_ago = now - timedelta(days=1)
    total_characters = int(
        await session.scalar(sa.select(sa.func.count()).select_from(Character)) or 0
    )
    expeditions_today = int(
        await session.scalar(
            sa.select(sa.func.count()).select_from(Expedition).where(
                Expedition.created_at >= day_ago
            )
        )
        or 0
    )
    battles_today = int(
        await session.scalar(
            sa.select(sa.func.count()).select_from(Battle).where(
                Battle.created_at >= day_ago
            )
        )
        or 0
    )
    market_volume = int(
        await session.scalar(
            sa.select(sa.func.coalesce(sa.func.sum(WalletLedger.delta), 0)).where(
                WalletLedger.reason.in_(["auction_sale", "eon_sell"]),
                WalletLedger.created_at >= day_ago,
            )
        )
        or 0
    )
    # воронка обучения: сколько персонажей завершили каждое задание
    funnel_rows = (
        await session.execute(
            sa.select(QuestTemplate.code, QuestTemplate.name, sa.func.count())
            .join(CharacterQuest, CharacterQuest.quest_id == QuestTemplate.id)
            .where(CharacterQuest.status == "completed")
            .group_by(QuestTemplate.code, QuestTemplate.name, QuestTemplate.chain_order)
            .order_by(QuestTemplate.chain_order)
        )
    ).all()
    return {
        "total_characters": total_characters,
        "expeditions_today": expeditions_today,
        "battles_today": battles_today,
        "market_volume_quant_today": market_volume,
        "tutorial_funnel": [
            {"code": code, "name": name, "completed": count}
            for code, name, count in funnel_rows
        ],
    }
