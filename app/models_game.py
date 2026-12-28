"""Игровые модели этапа 1: аккаунты, персонажи, фракции, корабли, инвентарь.

Модель данных: docs/02-data-model.md (разделы 2–5).
"""
import uuid
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy import (
    BigInteger,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.mutable import MutableDict, MutableList
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base, TimestampMixin, new_uuid

# JSONB, отслеживающий изменения по месту (state["k"]=v) — иначе мутеры теряются.
MutDict = MutableDict.as_mutable(JSONB)
MutList = MutableList.as_mutable(JSONB)


class Account(Base, TimestampMixin):
    """Единый игровой аккаунт (прогресс не привязан к платформе — ТЗ)."""

    __tablename__ = "accounts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|banned
    ban_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ban_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    banned_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # онбординг до создания персонажа: {"step": intro|intro2|join, "faction": code}
    onboarding: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    # рефералка (0081): {"invited_by": код, "rewarded": true} — один реферал на аккаунт
    referral: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)


class AccountIdentity(Base, TimestampMixin):
    """Привязка платформы (VK/Telegram/console) к аккаунту."""

    __tablename__ = "account_identities"
    __table_args__ = (UniqueConstraint("platform", "platform_user_id", name="uq_identity"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    platform: Mapped[str] = mapped_column(String(16), nullable=False)  # vk|telegram|console
    platform_user_id: Mapped[str] = mapped_column(String(64), nullable=False)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    link_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)


class Faction(Base, TimestampMixin):
    __tablename__ = "factions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    # main — игровые (игроки могут вступать), neutral — только репутация/торговля
    kind: Mapped[str] = mapped_column(String(16), default="main")
    bonuses: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    # товары торговца (нейтральные фракции): [{code, qty, price, min_rep}]
    trader_offers: Mapped[list[Any]] = mapped_column(MutList, default=list)
    # {"ship_template": code, "items": [{"code": ..., "qty": ...}]}
    start_resources: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)


class Character(Base, TimestampMixin):
    """Имя может повторяться (ТЗ); уникален id. Удаление игроком не предусмотрено."""

    __tablename__ = "characters"
    __table_args__ = (
        Index("ix_characters_account_active", "account_id", unique=True, postgresql_where=sa.text("status = 'active'")),
        Index("ix_characters_name_norm", "name_normalized"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    name_normalized: Mapped[str] = mapped_column(String(64), nullable=False)
    faction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="RESTRICT"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|blocked
    tutorial_state: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    craft_slots: Mapped[int] = mapped_column(default=1)
    inventory_size: Mapped[int] = mapped_column(default=30)  # ТЗ: база 30, +50% подписка
    warehouse_size: Mapped[int] = mapped_column(default=20)
    faction_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    xp_pool: Mapped[int] = mapped_column(BigInteger, default=0)
    build_resets: Mapped[int] = mapped_column(default=0)  # число сбросов сборки (стоимость растёт)
    lang: Mapped[str] = mapped_column(String(8), default="ru")  # i18n: пока активен только ru
    hall: Mapped[str] = mapped_column(String(16), default="main")  # зал космопорта: main|workshop|hq
    hall_page: Mapped[int] = mapped_column(default=0)  # страница кнопок зала (пагинация «Далее ▶»)
    # отслеживаемое задание (код): прогресс приходит в чат при каждом изменении
    tracked_quest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # удача: сдвигает исходы событий к позитивным и даёт шанс крит-крафта (ТЗ)
    luck: Mapped[int] = mapped_column(default=1)  # базовая удача (старт = 1, ТЗ)
    # сколько раз удача уже повышалась из событий — вероятность следующего роста /3 (ТЗ)
    luck_gains: Mapped[int] = mapped_column(default=0)
    # адаптивная сложность (ТЗ): смещение % [-cap, +cap]; <0 — помощь после гибелей,
    # >0 — усиление врагов за серию побед; множит статы врагов и шанс лута
    adaptive_pct: Mapped[float] = mapped_column(Float, default=0)
    # убийства без смерти (серия для шагов адаптивной сложности)
    kill_streak: Mapped[int] = mapped_column(default=0)
    # ежедневные задания (ТЗ): {"date": "YYYY-MM-DD", "quests": [...]} — см. app/dailies
    daily_state: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    # PvP-рейтинг капитанов (ТЗ): Elo-lite, старт 1000
    pvp_rating: Mapped[int] = mapped_column(default=1000)
    pvp_wins: Mapped[int] = mapped_column(default=0)
    pvp_losses: Mapped[int] = mapped_column(default=0)
    # последняя заправка в Мастерской (кулдаун; с подпиской — вдвое короче)
    last_refuel_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # подработка в Штабе (ТЗ): до этого момента идёт смена; NULL — свободен
    side_job_ends_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # реальное PvP: последняя активность (онлайн-статус), очередь арены, входящий вызов
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # строительство станции (0083): {"started_at": iso, "ends_at": iso, "shift_sec": n}
    construction: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    # постоянные перки за Эоны (0084): {"optimizer": 3, "scavenger": 1, ...}
    perks: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    # экипированный титул-патрон (0085): виден в PvP и событиях, не в рейтингах
    active_title: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # патруль границы на стадии напряжения (0088): кулдаун между выходами
    last_patrol_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # разведка недели (0090): {"week": iso, "goals": [{code, progress, done}], "claimed": [1,2,3]}
    weekly: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    # сюжет (0090): номер текущей главы и состояние шага
    story_chapter: Mapped[int] = mapped_column(nullable=False, default=0)
    story_state: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    # состояние ввода количества во «Вкладе» босса (0092): {"system": code}
    contrib_state: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    # сезоны PvP (0080): номер сезона после последнего сжатия рейтинга
    pvp_season: Mapped[int] = mapped_column(nullable=False, default=0)
    # рейтинг на момент смены сезона — для наград по итогам
    pvp_prev_rating: Mapped[int | None] = mapped_column(nullable=True)
    arena_queued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    challenge_pending: Mapped[dict[str, Any] | None] = mapped_column(
        MutDict, nullable=True
    )


class Reputation(Base):
    """Индивидуальная репутация отделена от отношений фракций (ТЗ).

    Одна активная репутация на персонажа (частичный уникальный индекс).
    При смене фракции старая сохраняется is_active=false, новая — отрицательный старт.
    """

    __tablename__ = "reputations"
    __table_args__ = (
        Index(
            "uq_reputation_active",
            "character_id",
            unique=True,
            postgresql_where=sa.text("is_active"),
        ),
    )

    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    faction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), primary_key=True
    )
    value: Mapped[int] = mapped_column(default=0)
    is_active: Mapped[bool] = mapped_column(default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class FactionRelation(Base, TimestampMixin):
    """Отношения между основными фракциями (основа глобальной войны фракций).

    Одна строка на неупорядоченную пару; изменения — от действий игроков
    (дельта личной репутации игрока транслируется в отношения его фракции).
    """

    __tablename__ = "faction_relations"
    __table_args__ = (
        UniqueConstraint("faction_a_id", "faction_b_id", name="uq_faction_relation_pair"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    faction_a_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), nullable=False
    )
    faction_b_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), nullable=False
    )
    value: Mapped[int] = mapped_column(BigInteger, default=0)


class CharacterTitle(Base):
    """Особые звания за достижения — сохраняются при смене фракции (ТЗ)."""

    __tablename__ = "character_titles"

    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    title_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    granted_by: Mapped[str | None] = mapped_column(String(64), nullable=True)  # null = система


class ShipTemplate(Base, TimestampMixin):
    __tablename__ = "ship_templates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    faction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("factions.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")  # «особенности» корабля (ТЗ)
    base_stats: Mapped[dict[str, Any]] = mapped_column(
        MutDict, default=dict
    )  # max_hull, fuel_capacity, attack, defense (+accuracy/evasion/crit_*)
    module_slots: Mapped[int] = mapped_column(default=3)
    # продажа в магазине (ТЗ): цена 0/0 — не продаётся; гейт по репутации с фракцией
    price_quant: Mapped[int] = mapped_column(BigInteger, default=0)
    price_eon: Mapped[int] = mapped_column(default=0)
    min_reputation: Mapped[int] = mapped_column(default=0)


class Ship(Base, TimestampMixin):
    """Корабль не уничтожается окончательно (ТЗ). Макс. прочность = f(base, поломки) — вычисляется."""

    __tablename__ = "ships"

    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ship_templates.id", ondelete="RESTRICT"), nullable=False
    )
    base_max_hull: Mapped[int] = mapped_column(nullable=False)
    current_hull: Mapped[int] = mapped_column(nullable=False)
    malfunctions: Mapped[int] = mapped_column(nullable=False, default=0)
    fuel: Mapped[int] = mapped_column(nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(16), default="dock")  # dock|expedition|returning|battle
    # прокачка за кванты (ТЗ заказчика): +1 к характеристике за уровень, цена ×2
    might_upgrades: Mapped[int] = mapped_column(nullable=False, default=0)
    hull_upgrades: Mapped[int] = mapped_column(nullable=False, default=0)
    # класс корпуса + системы (0095): корпуса классов вместо витрины шаблонов,
    # уровни систем — might/weapons, hull/armor + engine/nav
    class_code: Mapped[str] = mapped_column(String(16), nullable=False, default="scout")
    engine_upgrades: Mapped[int] = mapped_column(nullable=False, default=0)
    nav_upgrades: Mapped[int] = mapped_column(nullable=False, default=0)


class ItemTemplate(Base, TimestampMixin):
    """Флаги sellable/tradable независимы (ТЗ); потеря при поражении — по флагу."""

    __tablename__ = "item_templates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(
        String(32), default="resource"
    )  # resource|consumable|module|repair_kit|special
    rarity: Mapped[str] = mapped_column(String(16), default="common")  # common|rare|epic|unique
    stack_limit: Mapped[int] = mapped_column(default=1)  # индивидуальный лимит стека (ТЗ)
    is_unique: Mapped[bool] = mapped_column(default=False)  # нельзя получить повторно/продать
    sellable: Mapped[bool] = mapped_column(default=True)
    tradable: Mapped[bool] = mapped_column(default=True)
    losable_on_defeat: Mapped[bool] = mapped_column(default=False)
    # бонусный дроп после события экспедиции (админ-панель): шанс % (дробный), 0 = не выпадает
    drop_weight: Mapped[float] = mapped_column(Float, default=0)
    # дроп при победе в бою (админ-панель): шанс % (дробный), 0 = не выпадает;
    # количество — общий диапазон drop_qty_min/max
    battle_drop_weight: Mapped[float] = mapped_column(Float, default=0)
    drop_qty_min: Mapped[int] = mapped_column(default=1)
    drop_qty_max: Mapped[int] = mapped_column(default=1)
    params: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)  # {"heal": 15} и т.п.


class Inventory(Base, TimestampMixin):
    """kind: ship (инвентарь) | warehouse (склад космопорта) | waiting (безлимитный, ТЗ)."""

    __tablename__ = "inventories"
    __table_args__ = (UniqueConstraint("character_id", "kind", name="uq_inventory_kind"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    size_limit: Mapped[int | None] = mapped_column(nullable=True)  # NULL = безлимит (waiting)


class InventoryItem(Base, TimestampMixin):
    __tablename__ = "inventory_items"
    __table_args__ = (Index("ix_inv_items_inventory", "inventory_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    inventory_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("inventories.id", ondelete="CASCADE"), nullable=False
    )
    item_template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("item_templates.id", ondelete="RESTRICT"), nullable=False
    )
    qty: Mapped[int] = mapped_column(nullable=False, default=1)  # уникальные: qty=1
    module_instance_id: Mapped[uuid.UUID | None] = mapped_column(nullable=True)  # этап 5
    acquired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ModerationName(Base):
    """Журнал проверки имён персонажей (ТЗ: оскорбления, запрещённые символы, имитация админов)."""

    __tablename__ = "moderation_names"

    id: Mapped[int] = mapped_column(BigInteger, sa.Identity(), primary_key=True)
    character_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("characters.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    verdict: Mapped[str] = mapped_column(String(16), nullable=False)  # allowed|rejected
    rule_hit: Mapped[str | None] = mapped_column(String(32), nullable=True)
    moderator_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EventTemplate(Base, TimestampMixin):
    """Событие экспедиции. script — JSON: choices/variants с outcome
    (граф узлов для будущего конструктора механик — docs/01-architecture.md §5.2)."""

    __tablename__ = "event_templates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(16))  # interactive|automatic
    fuel_cost: Mapped[int] = mapped_column(default=1)
    danger_min: Mapped[int] = mapped_column(default=1)
    danger_max: Mapped[int] = mapped_column(default=1)
    conditions: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    script: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    is_unique_per_expedition: Mapped[bool] = mapped_column(default=False)
    can_refuse: Mapped[bool] = mapped_column(default=True)
    status: Mapped[str] = mapped_column(String(16), default="published")


class EventTable(Base, TimestampMixin):
    __tablename__ = "event_tables"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(128))


class EventTableEntry(Base):
    __tablename__ = "event_table_entries"

    table_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("event_tables.id", ondelete="CASCADE"), primary_key=True
    )
    event_template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("event_templates.id", ondelete="CASCADE"), primary_key=True
    )
    weight: Mapped[int] = mapped_column(default=10)
    conditions: Mapped[dict[str, Any] | None] = mapped_column(MutDict, nullable=True)


class Expedition(Base, TimestampMixin):
    """Экспедиция бесконечна по структуре (ТЗ): очередь пополняется по мере прохождения.

    Офлайн не тикает — прогресс только по командам игрока (нет фонового тикера).
    """

    __tablename__ = "expeditions"
    __table_args__ = (
        Index(
            "uq_expedition_ongoing",
            "character_id",
            unique=True,
            postgresql_where=sa.text("status IN ('active', 'returning')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(16), default="active"
    )  # active|returning|completed|aborted_defeat|aborted_fuel
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    fuel_at_start: Mapped[int] = mapped_column(default=0)
    fuel_remaining: Mapped[int] = mapped_column(default=0)
    depth: Mapped[int] = mapped_column(default=0)
    event_queue: Mapped[list[Any]] = mapped_column(MutList, default=list)  # [коды шаблонов]
    queue_pos: Mapped[int] = mapped_column(default=0)  # индекс следующего к созданию события
    return_reason: Mapped[str | None] = mapped_column(
        String(16), nullable=True
    )  # voluntary|fuel_empty|defeat
    return_eta: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    arrived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # кулдаун между событиями: go раньше next_event_at отклоняется (ТЗ: 10с +1с за каждые 2 топлива)
    next_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # служебные флаги экспедиции (беженец в трюме и т.п.) — читаются/пишутся событиями
    state: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    # «Залатать корабль»: до patch_eta идёт ремонт (таймер, реальное время)
    patch_eta: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ExpeditionEvent(Base, TimestampMixin):
    """Экспозиция события в экспедиции. Завершённое закрыто окончательно (ТЗ)."""

    __tablename__ = "expedition_events"
    __table_args__ = (
        UniqueConstraint("expedition_id", "seq", name="uq_exp_event_seq"),
        Index("ix_exp_events_expedition", "expedition_id", "seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    expedition_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("expeditions.id", ondelete="CASCADE"), nullable=False
    )
    event_template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("event_templates.id", ondelete="RESTRICT"), nullable=False
    )
    seq: Mapped[int] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="offered")  # offered|resolved|declined
    snapshot: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)  # снапшот шаблона
    resolution: Mapped[dict[str, Any] | None] = mapped_column(MutDict, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class EnemyAbility(Base, TimestampMixin):
    """Активные способности противников (простая логика в MVP)."""

    __tablename__ = "enemy_abilities"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    params: Mapped[dict[str, Any]] = mapped_column(
        MutDict, default=dict
    )  # damage_mult, cooldown, chance


class LootTable(Base, TimestampMixin):
    __tablename__ = "loot_tables"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)


class LootEntry(Base):
    __tablename__ = "loot_entries"
    __table_args__ = (Index("ix_loot_entries_table", "table_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    table_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("loot_tables.id", ondelete="CASCADE"), nullable=False
    )
    item_template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("item_templates.id", ondelete="CASCADE"), nullable=False
    )
    weight: Mapped[int] = mapped_column(default=10)
    qty_min: Mapped[int] = mapped_column(default=1)
    qty_max: Mapped[int] = mapped_column(default=1)
    chance: Mapped[float] = mapped_column(default=1.0)


class EnemyTemplate(Base, TimestampMixin):
    """Характеристики одинаковы для всех фракций (ТЗ).

    Пассивы и слабости — только у elite/boss (ТЗ); в MVP проверяется сид-контентом,
    ограничение на уровне контент-процесса (админ-UI, этап 9).
    """

    __tablename__ = "enemy_templates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    category: Mapped[str] = mapped_column(String(16))  # normal|dangerous|elite|boss
    name: Mapped[str] = mapped_column(String(128))
    stats: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)  # hull, damage, xp
    abilities: Mapped[list[Any]] = mapped_column(MutList, default=list)  # коды enemy_abilities
    # фракция врага и репутация за победу над ним: {"pirates": -50, ...}
    faction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("factions.id", ondelete="SET NULL"), nullable=True
    )
    reputation: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    passives: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    weaknesses: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    loot_table_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("loot_tables.id", ondelete="SET NULL"), nullable=True
    )
    behavior: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="published")


class Battle(Base, TimestampMixin):
    """Пошаговой бой: state machine в JSONB; ход противника НЕ исполняется автоматически
    при бездействии игрока (ТЗ) — таймеров в бою нет."""

    __tablename__ = "battles"
    __table_args__ = (
        Index(
            "uq_battle_active",
            "character_id",
            unique=True,
            postgresql_where=sa.text("status = 'active'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    expedition_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("expeditions.id", ondelete="SET NULL"), nullable=True
    )
    enemy_template_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("enemy_templates.id", ondelete="RESTRICT"), nullable=True
    )  # NULL — PvP-бой: противник целиком в enemy_snapshot (ТЗ)
    enemy_snapshot: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    player_snapshot: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    state: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)  # enemy_hull, turn_no, cooldowns, consumables_used_turn
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|won|lost|retreated
    retreat_used: Mapped[bool] = mapped_column(default=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class BattleTurn(Base):
    """Журнал ходов: краткий итог + подробный лог (ТЗ). Append-only."""

    __tablename__ = "battle_turns"
    __table_args__ = (Index("ix_battle_turns_battle", "battle_id", "turn_no"),)

    id: Mapped[int] = mapped_column(BigInteger, sa.Identity(), primary_key=True)
    battle_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("battles.id", ondelete="CASCADE"), nullable=False
    )
    turn_no: Mapped[int] = mapped_column(nullable=False)
    actor: Mapped[str] = mapped_column(String(16))  # player|enemy
    action: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    summary: Mapped[str] = mapped_column(Text, default="")
    log: Mapped[list[Any]] = mapped_column(MutList, default=list)


class ModuleTemplate(Base, TimestampMixin):
    """Устанавливаемый на корабль модуль: способности активные, навыки пассивные (ТЗ).

    Полученный модуль сразу доступен к установке, изучение не требуется (ТЗ).
    """

    __tablename__ = "module_templates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(16))  # ability|skill
    faction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("factions.id", ondelete="SET NULL"), nullable=True
    )
    params: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    max_per_ship: Mapped[int] = mapped_column(default=1)  # настройка модуля (ТЗ)
    in_combat_restrictions: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="published")


class ModuleInstance(Base, TimestampMixin):
    """Экземпляр модуля у персонажа. Снятие не теряет прогресс (ТЗ)."""

    __tablename__ = "module_instances"
    __table_args__ = (
        Index("ix_module_instances_char", "character_id"),
        Index("ix_module_instances_slot", "character_id", "installed_slot"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("module_templates.id", ondelete="RESTRICT"), nullable=False
    )
    cores_invested: Mapped[int] = mapped_column(default=0)  # вложенные «модульные ядра»
    installed_slot: Mapped[int | None] = mapped_column(nullable=True)  # NULL = в инвентаре


class RecipeTemplate(Base, TimestampMixin):
    """Рецепт крафта. materials — [{"code", "qty"}] по кодам предметов."""

    __tablename__ = "recipe_templates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(128))
    result_item_code: Mapped[str] = mapped_column(String(64), nullable=False)
    # крафт модуля (ТЗ): результат — ModuleInstance, а не предмет инвентаря
    result_module_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # крафт временного бонуса (ТЗ): эффект применяется СРАЗУ после крафта
    # {"stat", "value", "group": "attack"|"defense", "duration_sec"}
    result_buff: Mapped[dict[str, Any] | None] = mapped_column(MutDict, nullable=True)
    result_qty: Mapped[int] = mapped_column(default=1)
    materials: Mapped[list[Any]] = mapped_column(MutList, default=list)
    duration_sec: Mapped[int] = mapped_column(default=60)
    cancel_return_pct: Mapped[int] = mapped_column(default=50)
    requirements: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="published")


class CraftJob(Base, TimestampMixin):
    """Заказ крафта. Таймер идёт в реальном времени, даже офлайн (ТЗ)."""

    __tablename__ = "craft_jobs"
    __table_args__ = (
        Index("ix_craft_jobs_char", "character_id", "status"),
        Index("ix_craft_jobs_due", "status", "finishes_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    recipe_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("recipe_templates.id", ondelete="RESTRICT"), nullable=False
    )
    qty: Mapped[int] = mapped_column(default=1)  # изделий в заказе (крафт ×N)
    crit: Mapped[bool] = mapped_column(default=False)  # удачный крафт: результат ×2
    slot_no: Mapped[int] = mapped_column(default=1)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finishes_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running|done|cancelled


# --- экономика (этап 7) ------------------------------------------------------------


class Wallet(Base):
    """Кошелёк: balance (доступно) + reserved (зарезервировано под сделки). Триний — предмет."""

    __tablename__ = "wallets"
    __table_args__ = (sa.PrimaryKeyConstraint("character_id", "currency", name="pk_wallets"),)

    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    currency: Mapped[str] = mapped_column(String(8), nullable=False)  # eon|quant
    balance: Mapped[int] = mapped_column(BigInteger, default=0)
    reserved: Mapped[int] = mapped_column(BigInteger, default=0)


class WalletLedger(Base, TimestampMixin):
    """Append-only журнал движений — единственный путь изменения кошелька (ТЗ)."""

    __tablename__ = "wallet_ledger"
    __table_args__ = (
        sa.UniqueConstraint("idempotency_key", name="uq_ledger_idem"),
        Index("ix_ledger_char", "character_id", "currency", "id"),
        Index("ix_ledger_ref", "ref_type", "ref_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, sa.Identity(), primary_key=True)
    character_id: Mapped[uuid.UUID] = mapped_column(nullable=False)
    currency: Mapped[str] = mapped_column(String(8), nullable=False)
    delta: Mapped[int] = mapped_column(BigInteger, nullable=False)
    balance_after: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reason: Mapped[str] = mapped_column(String(64), nullable=False)
    ref_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ref_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    actor: Mapped[str] = mapped_column(String(64), default="system")


class Transfer(Base, TimestampMixin):
    """Прямая передача (только космопорт — ТЗ). Ценные — с подтверждением получателя."""

    __tablename__ = "transfers"
    __table_args__ = (
        Index("ix_transfers_to", "to_id", "status"),
        Index("ix_transfers_expiry", "status", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    from_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    to_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    payload: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    status: Mapped[str] = mapped_column(
        String(24), default="pending_confirmation"
    )  # pending_confirmation|active|completed|expired|rejected|cancelled
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuctionLot(Base, TimestampMixin):
    __tablename__ = "auction_lots"
    __table_args__ = (Index("ix_lots_active", "status", "expires_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    seller_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    item_code: Mapped[str] = mapped_column(String(64), nullable=False)
    qty: Mapped[int] = mapped_column(default=1)
    min_price_quant: Mapped[int] = mapped_column(BigInteger, nullable=False)
    buyout_quant: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    top_bid: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    top_bidder_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("characters.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(24), default="active"
    )  # active|sold|expired|cancelled_pending_return
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # маркет с фикс-ценой (ТЗ): цена за единицу; NULL — классический лот со ставками
    unit_price_quant: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # журнал продаж для статистики за 24ч: время последней продажи, сумма и объём
    sold_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sold_price_total: Mapped[int] = mapped_column(BigInteger, default=0)
    sold_qty: Mapped[int] = mapped_column(default=0)


class AuctionBid(Base):
    __tablename__ = "auction_bids"

    id: Mapped[int] = mapped_column(BigInteger, sa.Identity(), primary_key=True)
    lot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("auction_lots.id", ondelete="CASCADE"), nullable=False
    )
    bidder_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    active: Mapped[bool] = mapped_column(default=True)


class EonMarketOrder(Base, TimestampMixin):
    """Ордерная книга внутреннего рынка Эонов (спред/курс — config, защита отклонением)."""

    __tablename__ = "eon_market_orders"
    __table_args__ = (Index("ix_eon_orders", "status", "side", "price_quant"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    side: Mapped[str] = mapped_column(String(8), nullable=False)  # buy|sell
    amount_eon: Mapped[int] = mapped_column(BigInteger, nullable=False)
    filled_eon: Mapped[int] = mapped_column(BigInteger, default=0)
    price_quant: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), default="open"
    )  # open|partial|matched|cancelled


class EonRateHistory(Base, TimestampMixin):
    """История курса внутреннего обмена Эонов/Квантов (для дашборда за 24 часа).

    Точка пишется при каждой сделке мгновенного обмена (exchange_eon), side —
    направление сделки (buy|sell Эонов пользователем), rate_quant — курс ДО
    применения спреда (market.reference_price_quant на момент сделки).
    """

    __tablename__ = "eon_rate_history"
    __table_args__ = (Index("ix_eon_rate_history_created", "created_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    rate_quant: Mapped[int] = mapped_column(BigInteger, nullable=False)
    side: Mapped[str] = mapped_column(String(8), nullable=False)  # buy|sell


class ShopOffer(Base):
    __tablename__ = "shop_offers"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(16))  # pack|subscription
    price_eon: Mapped[int] = mapped_column(BigInteger, nullable=False)
    price_rub: Mapped[int | None] = mapped_column(BigInteger, nullable=True)  # для pack (1 Эон = 1 ₽)
    payload: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="published")


class Purchase(Base, TimestampMixin):
    """Платёж. Идемпотентность webhook — UNIQUE(provider, provider_payment_id) (ТЗ)."""

    __tablename__ = "purchases"
    __table_args__ = (sa.UniqueConstraint("provider", "provider_payment_id", name="uq_payment"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    offer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shop_offers.id", ondelete="RESTRICT"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), default="mock")
    provider_payment_id: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), default="pending"
    )  # pending|paid|refunded|failed
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Subscription(Base, TimestampMixin):
    __tablename__ = "subscriptions"
    __table_args__ = (Index("ix_subscriptions_char", "character_id", "status"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)  # sub_7|sub_30
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active")
    source_purchase_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("purchases.id", ondelete="SET NULL"), nullable=True
    )


# --- задания и фракционные события (этап 8) -----------------------------------------


class QuestTemplate(Base, TimestampMixin):
    """Задание цепочки (обучение/сюжет). Первое сюжетное обязательно (ТЗ)."""

    __tablename__ = "quest_templates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    faction_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("factions.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(16), default="tutorial")
    chain_order: Mapped[int] = mapped_column(default=0)
    objectives: Mapped[list[Any]] = mapped_column(MutList, default=list)
    rewards: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="published")


class CharacterQuest(Base):
    __tablename__ = "character_quests"

    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    quest_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("quest_templates.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|completed
    progress: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)  # {"0": count}
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PvpBattle(Base, TimestampMixin):
    """Реальный PvP между двумя онлайн-игроками (ТЗ): ходы по очереди, таймер хода,
    ставка квантами. Состояние — общее: прочность обоих кораблей в строке боя."""

    __tablename__ = "pvp_battles"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    attacker_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE")
    )
    defender_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(16), default="active")  # active|finished
    attacker_hull: Mapped[int] = mapped_column(nullable=False)
    defender_hull: Mapped[int] = mapped_column(nullable=False)
    attacker_max_hull: Mapped[int] = mapped_column(nullable=False)
    defender_max_hull: Mapped[int] = mapped_column(nullable=False)
    turn: Mapped[str] = mapped_column(String(8), nullable=False)  # attacker|defender
    source: Mapped[str] = mapped_column(String(16), default="arena")  # arena|challenge|intercept
    turn_deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    winner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("characters.id", ondelete="SET NULL"), nullable=True
    )
    stake_amount: Mapped[int] = mapped_column(default=0)  # выигрыш победителя
    effects: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    log: Mapped[list[Any]] = mapped_column(MutList, default=list)  # [{turn, actor, text}]
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class FactionWar(Base, TimestampMixin):
    """Цикл войны фракций (ТЗ: docs/04-faction-war.md): напряжение → подготовка →
    война → завершение. Одна активная (не finished) запись за раз."""

    __tablename__ = "faction_wars"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    cycle_no: Mapped[int] = mapped_column(nullable=False, unique=True)
    faction_a_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), nullable=False
    )
    faction_b_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), nullable=False
    )
    stage: Mapped[str] = mapped_column(String(16), default="tension")
    prep_a: Mapped[int] = mapped_column(nullable=False, default=0)
    prep_b: Mapped[int] = mapped_column(nullable=False, default=0)
    score_a: Mapped[int] = mapped_column(nullable=False, default=0)
    score_b: Mapped[int] = mapped_column(nullable=False, default=0)
    buff_a: Mapped[float] = mapped_column(nullable=False, default=0)
    buff_b: Mapped[float] = mapped_column(nullable=False, default=0)
    winner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("factions.id", ondelete="SET NULL"), nullable=True
    )
    flagship_a_done: Mapped[bool] = mapped_column(nullable=False, default=False)
    flagship_b_done: Mapped[bool] = mapped_column(nullable=False, default=False)
    starts_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    phase_ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class FactionWarParticipant(Base):
    """Вклад игрока в цикл войны; награды выдаются атомарно по флагу."""

    __tablename__ = "faction_war_participants"

    war_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("faction_wars.id", ondelete="CASCADE"), primary_key=True
    )
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    faction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), nullable=False
    )
    donation_points: Mapped[int] = mapped_column(nullable=False, default=0)
    operation_points: Mapped[int] = mapped_column(nullable=False, default=0)
    pvp_points: Mapped[int] = mapped_column(nullable=False, default=0)
    rewards_granted: Mapped[bool] = mapped_column(nullable=False, default=False)


class FactionEvent(Base, TimestampMixin):
    """Общая цель фракций с индивидуальным вкладом (ТЗ). Запуск: schedule/вручную."""

    __tablename__ = "faction_events"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(128))
    config: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), default="scheduled"
    )  # scheduled|active|finished|cancelled
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class FactionEventParticipant(Base):
    __tablename__ = "faction_event_participants"

    event_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("faction_events.id", ondelete="CASCADE"), primary_key=True
    )
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    contribution: Mapped[int] = mapped_column(default=0)
    rewards_granted: Mapped[bool] = mapped_column(default=False)


# --- админ-панель (этап 9) -----------------------------------------------------------


class StoryStep(Base, TimestampMixin):
    """Шаг сюжетной главы (0090). script: {"text", "choices": [{key, text,
    battle?, grants?, quant?}]}. Редактируется в админке (kind «story»)."""

    __tablename__ = "story_steps"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    chapter: Mapped[int] = mapped_column(nullable=False)
    step: Mapped[int] = mapped_column(nullable=False)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str] = mapped_column(Text, default="")
    script: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="published")


class FactionBoss(Base):
    """Еженедельный босс фракции (0080): общий пул HP, урон всей фракцией."""

    __tablename__ = "faction_bosses"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    faction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), nullable=False
    )
    week: Mapped[str] = mapped_column(String(10), nullable=False)  # ГГГГ-Www
    hp_total: Mapped[int] = mapped_column(nullable=False)
    hp_left: Mapped[int] = mapped_column(nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class FactionBossHit(Base):
    """Энергия и счётчик атак капитана на босса недели.

    Урон/вехи хранятся в event_contributions (движок вклада, 0091) —
    event_key = "boss:<неделя>:<фракция>".
    """

    __tablename__ = "faction_boss_hits"

    boss_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("faction_bosses.id", ondelete="CASCADE"), primary_key=True
    )
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    hits: Mapped[int] = mapped_column(nullable=False, default=0)
    damage: Mapped[int] = mapped_column(nullable=False, default=0)
    claimed: Mapped[list[Any]] = mapped_column(MutList, default=list)
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # энергия атак (0091): запас boss.energy_max, восстановление boss.energy_recharge_sec
    energy: Mapped[int] = mapped_column(nullable=False, default=5)
    energy_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class EventContribution(Base):
    """Универсальный леджер вклада игроков в события (0091).

    Один скелет для босса, войны и будущих ивентов: event_key задаёт событие,
    points — накопленный вклад, actions — число действий, claimed — индексы
    выданных личных вех.
    """

    __tablename__ = "event_contributions"

    event_key: Mapped[str] = mapped_column(String(96), primary_key=True)
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    points: Mapped[int] = mapped_column(nullable=False, default=0)
    actions: Mapped[int] = mapped_column(nullable=False, default=0)
    claimed: Mapped[list[Any]] = mapped_column(MutList, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class FactionNeutralRelation(Base):
    """Общая копилка репутации основной фракции ↔ нейтральная (0092).

    Дельты личной репутации игроков основных фракций у нейтральных фракций
    суммируются сюда; по наихудшей паре каждую среду выбирается босс.
    """

    __tablename__ = "faction_neutral_relations"

    faction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), primary_key=True
    )
    neutral_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), primary_key=True
    )
    value: Mapped[int] = mapped_column(nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class NeutralBoss(Base):
    """Босс нейтральной фракции цикла среда→вторник (0092).

    Появляется лениво при первом обращении; нейтральная фракция — с
    наихудшими отношениями из faction_neutral_relations. HP и урон считаются
    от состава фракции (одинаковая сложность при любом числе игроков).
    """

    __tablename__ = "neutral_bosses"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    faction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), nullable=False
    )
    cycle: Mapped[str] = mapped_column(String(10), nullable=False)  # ГГГГ-Www
    neutral_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), nullable=False
    )
    hp_total: Mapped[int] = mapped_column(nullable=False)
    hp_left: Mapped[int] = mapped_column(nullable=False)
    # базовый урон до ослабления (≈ половина среднего корпуса игроков — смерть за 2 хода)
    base_damage: Mapped[int] = mapped_column(nullable=False, default=50)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class BossSystem(Base):
    """Объект вклада босса (0092): накопленные очки ресурсов.

    Уровень выводится из очков: стоимость уровней растёт в геометрической
    прогрессии (cost = base·growth^lvl), поэтому ослабить босса «в ноль»
    невозможно.
    """

    __tablename__ = "boss_systems"

    boss_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("neutral_bosses.id", ondelete="CASCADE"), primary_key=True
    )
    system_code: Mapped[str] = mapped_column(String(16), primary_key=True)
    points: Mapped[int] = mapped_column(nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class NeutralBossPlayer(Base):
    """Энергия атак капитана на нейтрального босса (0092).

    Запас = nboss.energy_max + уровень «реакторов» (общий для фракции);
    восстановление — nboss.energy_recharge_sec на единицу.
    """

    __tablename__ = "neutral_boss_players"

    boss_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("neutral_bosses.id", ondelete="CASCADE"), primary_key=True
    )
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    energy: Mapped[int] = mapped_column(nullable=False, default=3)
    energy_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    hits: Mapped[int] = mapped_column(nullable=False, default=0)


class CosmicThreat(Base):
    """Космоугроза недели фракции (0093): сессии по 30 минут, общий корпус."""

    __tablename__ = "cosmic_threats"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    faction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), nullable=False
    )
    week: Mapped[str] = mapped_column(String(10), nullable=False)  # ГГГГ-Www
    type_code: Mapped[str] = mapped_column(String(16), nullable=False)
    hp_total: Mapped[int] = mapped_column(nullable=False)
    hp_left: Mapped[int] = mapped_column(nullable=False)
    # корпус объединённой флотилии фракции (лечится действиями игроков)
    hull_total: Mapped[int] = mapped_column(nullable=False)
    hull_left: Mapped[int] = mapped_column(nullable=False)
    base_damage: Mapped[int] = mapped_column(nullable=False, default=10)
    last_session: Mapped[int] = mapped_column(nullable=False, default=-1)
    # {"<день>": {"<char_id>": число_сессий_с_участием}} — ежедневные награды
    day_stats: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    rewarded_days: Mapped[list[Any]] = mapped_column(MutList, default=list)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="active")
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    debuff_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class CosmicThreatAction(Base):
    """Действие капитана в сессии угрозы (0093): одно на сессию, повтор заменяет."""

    __tablename__ = "cosmic_threat_actions"

    threat_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cosmic_threats.id", ondelete="CASCADE"), primary_key=True
    )
    session_idx: Mapped[int] = mapped_column(primary_key=True)
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    power: Mapped[int] = mapped_column(nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class FactionStation(Base):
    """Еженедельная станция фракции (0083): цель в человеко-часах от числа игроков."""

    __tablename__ = "faction_stations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    faction_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("factions.id", ondelete="CASCADE"), nullable=False
    )
    week: Mapped[str] = mapped_column(String(10), nullable=False)
    hours_total: Mapped[float] = mapped_column(nullable=False)
    hours_done: Mapped[float] = mapped_column(nullable=False, default=0.0)
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class FactionStationWork(Base):
    """Личный вклад часами в станцию фракции."""

    __tablename__ = "faction_station_work"

    station_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("faction_stations.id", ondelete="CASCADE"), primary_key=True
    )
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), primary_key=True
    )
    hours: Mapped[float] = mapped_column(nullable=False, default=0.0)
    rewards_granted: Mapped[bool] = mapped_column(nullable=False, default=False)


class AdminUser(Base, TimestampMixin):
    """Роли (ТЗ): admin — всё; moderator — баны/эффекты/просмотр; content_manager — своя зона."""

    __tablename__ = "admin_users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    login: Mapped[str] = mapped_column(String(64), unique=True)
    api_key_hash: Mapped[str] = mapped_column(String(128))
    role: Mapped[str] = mapped_column(String(32))  # admin|moderator|content_manager
    status: Mapped[str] = mapped_column(String(16), default="active")
    created_by: Mapped[str | None] = mapped_column(String(64), nullable=True)


class EffectTemplate(Base, TimestampMixin):
    """Белый список эффектов — модератор применяет только их (ТЗ)."""

    __tablename__ = "effect_templates"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    code: Mapped[str] = mapped_column(String(64), unique=True)
    scope: Mapped[str] = mapped_column(String(16), default="character")
    params_schema: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    duration_default_sec: Mapped[int | None] = mapped_column(nullable=True)


class CharacterEffect(Base, TimestampMixin):
    __tablename__ = "character_effects"
    __table_args__ = (Index("ix_character_effects_char", "character_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    effect_template_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("effect_templates.id", ondelete="RESTRICT"), nullable=False
    )
    source_type: Mapped[str] = mapped_column(String(16), default="moderator")
    source_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    params: Mapped[dict[str, Any]] = mapped_column(MutDict, default=dict)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# --- платёжный контур (0010) ---------------------------------------------------------


class PaymentOrder(Base, TimestampMixin):
    """Заказ у провайдера. amount_rub и eons зафиксированы при создании.

    UNIQUE(provider, provider_order_id) — защита от повторного начисления (ТЗ):
    повтор webhook с тем же провайдерским ID технически не создаст второй заказ.
    """

    __tablename__ = "payment_orders"
    __table_args__ = (
        sa.UniqueConstraint("provider", "provider_order_id", name="uq_provider_order"),
        sa.UniqueConstraint("idempotency_key", name="uq_payment_idem"),
        Index("ix_payment_orders_char", "character_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=new_uuid)
    character_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("characters.id", ondelete="CASCADE"), nullable=False
    )
    offer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("shop_offers.id", ondelete="RESTRICT"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_order_id: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_rub: Mapped[int] = mapped_column(BigInteger, nullable=False)
    eons: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default="created"
    )  # created|pending|paid|failed|cancelled|refunded|refund_pending_balance
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    pay_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refunded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PaymentTransaction(Base):
    """Журнал транзакций: append-only, каждый переход состояния и движение средств (ТЗ)."""

    __tablename__ = "payment_transactions"
    __table_args__ = (Index("ix_payment_tx_order", "order_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, sa.Identity(), primary_key=True)
    order_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("payment_orders.id", ondelete="CASCADE"), nullable=False
    )
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    amount_rub: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    eons: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    actor: Mapped[str] = mapped_column(String(32), default="system")
    payload: Mapped[dict[str, Any] | None] = mapped_column(MutDict, nullable=True)


__all__ = [
    "Account",
    "AccountIdentity",
    "AdminUser",
    "AuctionBid",
    "AuctionLot",
    "Battle",
    "BattleTurn",
    "BossSystem",
    "Character",
    "CharacterEffect",
    "CharacterQuest",
    "EffectTemplate",
    "CraftJob",
    "CosmicThreat",
    "CosmicThreatAction",
    "EonMarketOrder",
    "EonRateHistory",
    "FactionEvent",
    "FactionEventParticipant",
    "FactionNeutralRelation",
    "NeutralBoss",
    "NeutralBossPlayer",
    "Purchase",
    "QuestTemplate",
    "ShopOffer",
    "Subscription",
    "Transfer",
    "Wallet",
    "WalletLedger",
    "CharacterTitle",
    "EnemyAbility",
    "EnemyTemplate",
    "EventTable",
    "EventTableEntry",
    "EventTemplate",
    "Expedition",
    "ExpeditionEvent",
    "Faction",
    "Inventory",
    "InventoryItem",
    "ItemTemplate",
    "LootEntry",
    "LootTable",
    "ModerationName",
    "PaymentOrder",
    "PaymentTransaction",
    "ModuleInstance",
    "ModuleTemplate",
    "RecipeTemplate",
    "Reputation",
    "Ship",
    "ShipTemplate",
]
