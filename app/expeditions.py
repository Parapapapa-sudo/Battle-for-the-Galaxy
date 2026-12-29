"""Use cases этапа 3: космопорт, топливо, экспедиции, события, возвращение.

ТЗ-критерии:
- экспедиция бесконечна по структуре, ограничена топливом; топливо тратится на события;
- три сценария возвращения: voluntary (добровольное, без штрафа, топливо сохраняется),
  fuel_empty (автовозврат + поломки), defeat (потеря доли добычи, поломки);
- офлайн экспедиция не тикает — прогресс только по командам игрока;
- таймеры (прибытие) работают в реальном времени через таблицу timers + worker;
- уникальные события ≤1 за экспедицию; завершённое событие закрыто окончательно;
- игрок видит приблизительную опасность, точная скрыта.
"""
import random
import uuid
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, stores
from app import luck as luck_app
from app.locale import t
from app.models import Timer
from app.models_game import (
    Battle,
    Character,
    EnemyTemplate,
    EventTableEntry,
    EventTemplate,
    Expedition,
    ExpeditionEvent,
    ItemTemplate,
    Reputation,
    Ship,
)
from core.errors import DomainError
from core.expeditions import QueueEntry, danger_label, pick_variant, roll_queue
from core.hull import max_hull

# --- загрузка -----------------------------------------------------------------


async def get_ongoing_expedition(
    session: AsyncSession, character_id: uuid.UUID
) -> Expedition | None:
    return await session.scalar(
        sa.select(Expedition).where(
            Expedition.character_id == character_id,
            Expedition.status.in_(["active", "returning"]),
        )
    )


async def get_ship(session: AsyncSession, character_id: uuid.UUID) -> Ship:
    ship = await session.get(Ship, character_id)
    if ship is None:
        raise DomainError("no_ship", "Корабль не найден.")
    return ship


def _battle_enemy_codes(script: dict[str, Any] | None) -> set[str]:
    """Коды врагов, которых может запустить событие (choices/variants → outcome.battle)."""
    codes: set[str] = set()
    if not script:
        return codes

    def from_outcome(outcome: dict[str, Any] | None) -> None:
        if not isinstance(outcome, dict):
            return
        for spec_key in ("battle", "evade"):
            spec = outcome.get(spec_key)
            if not isinstance(spec, dict):
                continue
            if spec.get("enemy"):
                codes.add(str(spec["enemy"]))
            for code in spec.get("enemies") or []:
                codes.add(str(code))

    for choice in script.get("choices") or []:
        from_outcome(choice.get("outcome"))
        for variant in choice.get("variants") or []:
            from_outcome(variant)
    for variant in script.get("variants") or []:
        from_outcome(variant)
    return codes


async def _table_entries(
    session: AsyncSession, character: Character
) -> list[QueueEntry]:
    """Очередь событий с гейтингом ранней сложности.

    Элитные/боссовые противники не попадают в очередь новичку: порог — число
    побед (config expedition.elite_unlock_wins). Гейт только на выдачу событий;
    прямой вызов боя (админ/тесты) не ограничивается.
    """
    rows = (
        await session.execute(
            sa.select(
                EventTemplate.code,
                EventTemplate.is_unique_per_expedition,
                EventTableEntry.weight,
                EventTemplate.script,
            )
            .join(EventTableEntry, EventTableEntry.event_template_id == EventTemplate.id)
            .where(EventTemplate.status == "published")
            .order_by(EventTemplate.code)
        )
    ).all()
    enemy_codes: set[str] = set()
    for row in rows:
        enemy_codes |= _battle_enemy_codes(row.script)
    if enemy_codes:
        info = {
            str(code): (category, faction_id)
            for code, category, faction_id in (
                await session.execute(
                    sa.select(
                        EnemyTemplate.code, EnemyTemplate.category, EnemyTemplate.faction_id
                    ).where(EnemyTemplate.code.in_(list(enemy_codes)))
                )
            ).all()
        }
        # противника своей фракции встретить нельзя (ТЗ): событие, где ВСЕ враги —
        # союзники игрока, не попадает в его очередь
        rows = [
            row
            for row in rows
            if not (
                (codes := _battle_enemy_codes(row.script))
                and all(
                    info.get(code, (None, None))[1] == character.faction_id
                    for code in codes
                )
            )
        ]
        gated = {
            str(row.code)
            for row in rows
            if any(
                info.get(code, (None, None))[0] in ("elite", "boss")
                for code in _battle_enemy_codes(row.script)
            )
        }
        if gated:
            threshold = int(
                await stores.get_param(session, "expedition.elite_unlock_wins", 3)
            )
            wins = int(
                await session.scalar(
                    sa.select(sa.func.count())
                    .select_from(Battle)
                    .where(
                        Battle.character_id == character.id,
                        Battle.status == "won",
                    )
                )
                or 0
            )
            if wins < threshold:
                rows = [row for row in rows if str(row.code) not in gated]
    return [
        QueueEntry(code=r.code, weight=r.weight, is_unique=r.is_unique_per_expedition) for r in rows
    ]


# --- отправка -----------------------------------------------------------------


async def launch_expedition(session: AsyncSession, character: Character) -> Expedition:
    if await get_ongoing_expedition(session, character.id) is not None:
        raise DomainError("expedition_ongoing", "Экспедиция уже идёт.")
    from app import sidejob as sidejob_app

    if sidejob_app.is_active(character):
        raise DomainError(
            "sidejob_active", "Вы на подработке — дождитесь конца смены или прервите её."
        )
    from app import station as station_app

    if station_app.is_working(character):
        raise DomainError(
            "station_working",
            "Вы на стройке станции — дождитесь конца смены или прервите её («стройка отмена»).",
        )
    ship = await get_ship(session, character.id)
    if ship.status != "dock":
        raise DomainError(
            "ship_not_in_port", "Корабль не в космопорту.", details={"status": ship.status}
        )
    if ship.fuel <= 0:
        raise DomainError("no_fuel", "Недостаточно топлива для старта.")

    queue_length = int(await stores.get_param(session, "expedition.queue_length", 10))
    entries = await _table_entries(session, character)
    if not entries:
        raise DomainError("content_error", "Таблицы событий пусты (контент не засеян).")

    expedition = Expedition(
        character_id=character.id,
        status="active",
        fuel_at_start=ship.fuel,
        fuel_remaining=ship.fuel,
        event_queue=roll_queue(entries, queue_length),
    )
    session.add(expedition)
    ship.status = "expedition"
    from app.quests import track

    await track(session, character, "expedition_start")
    await session.flush()
    return expedition


# --- ход: следующее событие ----------------------------------------------------


async def _current_offered_event(
    session: AsyncSession, expedition: Expedition
) -> ExpeditionEvent | None:
    return await session.scalar(
        sa.select(ExpeditionEvent)
        .where(ExpeditionEvent.expedition_id == expedition.id, ExpeditionEvent.status == "offered")
        .order_by(ExpeditionEvent.seq.desc())
        .limit(1)
    )


async def _extend_queue_if_needed(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> None:
    """Экспедиции бесконечны по структуре (ТЗ): очередь пополняется при исчерпании.

    Уникальные события, уже попавшие в очередь, при продлении исключаются (ТЗ: ≤1 за экспедицию).
    """
    if expedition.queue_pos < len(expedition.event_queue):
        return
    queue_length = int(await stores.get_param(session, "expedition.queue_length", 10))
    entries = await _table_entries(session, character)
    used_uniques = {
        code
        for code in expedition.event_queue
        if any(e.is_unique and e.code == code for e in entries)
    }
    expedition.event_queue = list(expedition.event_queue) + roll_queue(
        entries, queue_length, rng, used_unique=used_uniques
    )


async def _snapshot_template(template: EventTemplate) -> dict[str, Any]:
    return {
        "code": template.code,
        "name": template.name,
        "description": template.description,
        "kind": template.kind,
        "danger_min": template.danger_min,
        "danger_max": template.danger_max,
        "can_refuse": template.can_refuse,
        "script": template.script,
    }


def event_has_battle(snapshot: dict[str, Any]) -> bool:
    """Событие связано с боем (в скрипте есть battle/evade с противниками)."""
    return bool(_battle_enemy_codes(snapshot.get("script")))


def event_image_pack(snapshot: dict[str, Any]) -> str:
    """Пак картинок события: своя папка assets/images/events/<код>/ в приоритете;
    боевые/засады — общий battle_events; иначе — общий events."""
    from app.images import list_pack_files

    code = str(snapshot.get("code", ""))
    specific = f"events/{code}"
    if list_pack_files(specific):
        return specific
    if event_has_battle(snapshot) or is_ambush_event(snapshot):
        return "battle_events"
    return "events"


def is_ambush_event(snapshot: dict[str, Any]) -> bool:
    """Засада: КАЖДЫЙ выбор ведёт в бой или на обход — врага скрываем до боя (ТЗ).

    События с мирными вариантами (спор, сигнал бедствия) не трогаем."""
    choices = (snapshot.get("script") or {}).get("choices") or []
    if not choices:
        return False

    def _combat(choice: dict[str, Any]) -> bool:
        outcomes: list[dict[str, Any]] = [choice.get("outcome") or {}]
        outcomes += [v or {} for v in choice.get("variants", [])]
        return any("battle" in o or "evade" in o for o in outcomes)

    return all(_combat(c) for c in choices)


async def proceed(
    session: AsyncSession, character: Character, *, rng: random.Random | None = None
) -> tuple[ExpeditionEvent | None, str]:
    """Команда «Исследовать»: отправление в путь. Событие НЕ появляется сразу —
    оно прибывает через задержку путешествия (таймер exp_event):
    10с + (базовое топливо − текущее)/2. Пока идёт путешествие доступна только
    кнопка «Инфо»."""
    rng = rng or random.Random()
    from app.battles import get_active_battle

    if await get_active_battle(session, character.id) is not None:
        raise DomainError("battle_active", "Сначала завершите бой (attack / retreat).")
    expedition = await get_ongoing_expedition(session, character.id)
    _raise_if_repairing(expedition)
    _ship = await get_ship(session, character.id)
    if _ship.current_hull <= 1:
        raise DomainError("hull_too_low", t("hull_too_low", character.lang))
    if expedition is None or expedition.status != "active":
        raise DomainError("no_expedition", "Экспедиция не активна.")

    offered = await _current_offered_event(session, expedition)
    if offered is not None:
        snap = offered.snapshot
        raise DomainError(
            "event_pending",
            f"Сначала завершите событие «{snap.get('name', '?')}» (choice <n)"
            + (", decline — отказаться" if snap.get("can_refuse") else "")
            + ").",
        )

    now = datetime.now(UTC)
    if expedition.next_event_at is not None and expedition.next_event_at > now:
        return None, await describe_travel(session, character, expedition)

    spent = expedition.fuel_at_start - expedition.fuel_remaining
    base = int(await stores.get_param(session, "expedition.event_cooldown_base_sec", 10))
    delay = base + spent // 2  # 10с + (базовое топливо − текущее)/2
    expedition.next_event_at = now + timedelta(seconds=delay)
    session.add(
        Timer(
            type="exp_event",
            character_id=character.id,
            payload={"expedition_id": str(expedition.id)},
            fires_at=expedition.next_event_at,
        )
    )
    from app import tips

    await tips.send_tip(session, character)  # отдельное сообщение с задержкой (ТЗ)
    await session.flush()
    return None, await describe_travel(session, character, expedition)


async def arrive_event(
    session: AsyncSession, payload: dict[str, Any], *, rng: random.Random | None = None
) -> None:
    """Таймер exp_event: прибытие следующего события путешествия.

    Проверка топлива здесь: при нехватке — автовозврат (ТЗ) с уведомлением.
    Интерактивное событие ждёт выбора на кнопках; автоматическое разрешается сразу.
    """
    rng = rng or random.Random()
    expedition = await session.get(Expedition, uuid.UUID(str(payload["expedition_id"])))
    if expedition is None or expedition.status != "active":
        return
    if expedition.next_event_at is not None and expedition.next_event_at > datetime.now(UTC):
        return  # ещё в пути (защита от гонок)
    character = await session.get(Character, expedition.character_id)
    assert character is not None
    lang = character.lang

    await _extend_queue_if_needed(session, character, expedition, rng)
    code = expedition.event_queue[expedition.queue_pos]

    # топливный тайник (ТЗ): <50% запаса — 1%, <25% — 10%; заменяет очередное событие
    capacity = await _fuel_capacity(session, character)
    fuel_pct = expedition.fuel_remaining * 100 / max(1, capacity)
    crit_below = float(await stores.get_param(session, "expedition.fuel_cache_critical_below_pct", 25))
    low_below = float(await stores.get_param(session, "expedition.fuel_cache_low_below_pct", 50))
    if fuel_pct < crit_below:
        cache_chance = float(await stores.get_param(session, "expedition.fuel_cache_critical_pct", 10))
    elif fuel_pct < low_below:
        cache_chance = float(await stores.get_param(session, "expedition.fuel_cache_low_pct", 1))
    else:
        cache_chance = 0.0
    if cache_chance and rng.random() * 100 < cache_chance:
        code = "fuel_cache"

    template = await session.scalar(sa.select(EventTemplate).where(EventTemplate.code == code))
    if template is None:
        raise DomainError("content_error", f"Шаблон события не найден: {code}")

    if expedition.fuel_remaining < template.fuel_cost:
        await _start_return(session, character, expedition, reason="fuel_empty")
        malfunctions = int(await stores.get_param(session, "fuel_empty.malfunctions", 1))
        await stores.add_outbox(
            session,
            character_id=character.id,
            text=t("ret_fuel_empty_note", lang, mal=malfunctions),
        )
        await session.flush()
        return

    # 1% (config): вместо обычного события — посланник нейтральной фракции с квестом
    fq_chance = int(await stores.get_param(session, "expedition.faction_quest_chance_pct", 1))
    if rng.random() * 100 < fq_chance:
        offered = await _offer_faction_quest(session, character, expedition, rng, lang)
        if offered is not None:
            return

    # 1% (config): торговец нейтральной фракции (только при репутации > 0)
    tr_chance = int(await stores.get_param(session, "expedition.trader_chance_pct", 1))
    if rng.random() * 100 < tr_chance:
        trader = await _offer_trader(session, character, expedition, rng, lang)
        if trader is not None:
            return

    # PvP-перехват (ТЗ): тень другого капитана с сопоставимым боевым потенциалом
    pvp_chance = int(await stores.get_param(session, "pvp.chance_pct", 3))
    if pvp_chance and rng.random() * 100 < pvp_chance:
        from app import pvp as pvp_app

        intercepted = await pvp_app.offer_intercept(session, character, expedition, rng, lang)
        if intercepted is not None:
            return

    # нейтральные события (ТЗ): спор / просьба о помощи / скупщик реликвий
    from app import neutral_events

    nd_dispute = int(await stores.get_param(session, "neutral.dispute_chance_pct", 2))
    if nd_dispute and rng.random() * 100 < nd_dispute:
        offered = await neutral_events.offer_dispute(session, character, expedition, rng)
        if offered is not None:
            return
    nd_help = int(await stores.get_param(session, "neutral.help_chance_pct", 2))
    if nd_help and rng.random() * 100 < nd_help:
        offered = await neutral_events.offer_help(session, character, expedition, rng)
        if offered is not None:
            return
    nd_relic = int(await stores.get_param(session, "neutral.relic_chance_pct", 3))
    if nd_relic and rng.random() * 100 < nd_relic:
        offered = await neutral_events.offer_relic_trader(session, character, expedition, rng)
        if offered is not None:
            return

    # старый цикл войны фракций (tension/prep/war) выведен из игры флагом
    # war.legacy_enabled; новая неделя фронта — инъекция ниже (app/front_war)
    from app import war as war_app
    from app import war_events

    if await war_app.legacy_enabled(session):
        war = await war_app.active_war(session)
        if war is not None and war_app.side_of(war, character.faction_id) is not None:
            if war.stage == war_app.STAGE_TENSION:
                prov_chance = float(
                    await stores.get_param(session, "war.provocation_chance_pct", 3)
                )
                if prov_chance and rng.random() * 100 < prov_chance:
                    offered = await war_events.offer_provocation(
                        session, character, expedition, rng, war
                    )
                    if offered is not None:
                        return
            elif war.stage == war_app.STAGE_WAR:
                from app import events_extra

                convoy_chance = float(
                    await stores.get_param(session, "war.convoy_chance_pct", 3)
                )
                if convoy_chance and rng.random() * 100 < convoy_chance:
                    offered = await events_extra.offer_convoy(
                        session, character, expedition, rng, war
                    )
                    if offered is not None:
                        return
                if await war_app.flagship_pending(session, character):
                    offered = await war_events.offer_flagship(
                        session, character, expedition, rng, war
                    )
                    if offered is not None:
                        side = war_app.side_of(war, character.faction_id) or war_app._SIDE_A
                        await war_app.mark_flagship_done(session, war, side)
                        return

    # неделя фронта (0100): «Прорыв военного патруля противника» в scout/fire
    from app import front_war

    if await front_war.pve_event_available(session, character):
        pve_chance = float(await stores.get_param(session, "war2.pve_inject_pct", 8))
        if pve_chance and rng.random() * 100 < pve_chance:
            offered = await front_war.offer_pve_event(
                session, character, expedition, rng
            )
            if offered is not None:
                return

    # разнообразные PvE-события (app/events_extra)
    from app import events_extra

    if await events_extra.refugee_due(expedition):
        offered = await events_extra.offer_refugee_resolve(
            session, character, expedition, rng
        )
        if offered is not None:
            return
    extra_offers = (
        ("extra.container_chance_pct", events_extra.offer_container),
        ("extra.black_market_chance_pct", events_extra.offer_black_market),
        ("extra.deep_vein_chance_pct", events_extra.offer_deep_vein),
        ("extra.refugee_chance_pct", events_extra.offer_refugee),
        ("extra.ghost_ship_chance_pct", events_extra.offer_ghost_ship),
        ("extra.casino_chance_pct", events_extra.offer_casino),
        ("extra.jettison_chance_pct", events_extra.offer_jettison),
        ("extra.prism_chance_pct", events_extra.offer_prism_nebula),
    )
    for param, offer in extra_offers:
        chance = float(await stores.get_param(session, param, 0))
        if chance and rng.random() * 100 < chance:
            offered = await offer(session, character, expedition, rng)
            if offered is not None:
                return

    # жилы ресурсов (ТЗ): заменяют только автоматические события; шанс =
    # drop_weight предмета; интерактивные события и тайник не трогаем
    if code != "fuel_cache" and template.kind == "automatic":
        vein_code = await _resource_vein_code(session, rng)
        if vein_code is not None:
            vein_template = await session.scalar(
                sa.select(EventTemplate).where(EventTemplate.code == vein_code)
            )
            if vein_template is not None:
                code = vein_code
                template = vein_template

    expedition.fuel_remaining -= template.fuel_cost
    expedition.depth += 1
    expedition.next_event_at = None
    event = ExpeditionEvent(
        expedition_id=expedition.id,
        event_template_id=template.id,
        seq=expedition.queue_pos,
        snapshot=await _snapshot_template(template),
    )
    expedition.queue_pos += 1
    expedition.fuel_remaining = max(0, int(expedition.fuel_remaining) - 1)  # перелёт к событию
    session.add(event)
    await session.flush()

    if template.kind == "automatic":
        variant = pick_variant(
            template.script.get("variants", []),
            rng,
            luck=await luck_app.effective_luck(session, character),
        )
        await _apply_outcome(session, character, expedition, event, variant, rng)
        from app.battles import battle_image_pack, get_active_battle

        active_battle = await get_active_battle(session, character.id)
        pack = (
            await battle_image_pack(session, active_battle) if active_battle is not None else None
        )
        # значок фракции не нужен: бой начался сразу — есть изображение врага;
        # мирный исход — картинка своего события (папка events/<код> или общий events)
        outbox_payload = {"image_pack": pack or event_image_pack(event.snapshot)}
        await stores.add_outbox(
            session,
            character_id=character.id,
            text=describe_event(event, lang=lang),
            payload=outbox_payload,
        )
        if active_battle is None:
            # состояние — после исхода события; в бою оно неуместно (ТЗ)
            await _queue_status(session, character)
    else:
        # своя папка события (events/<код>) или общий пак events
        outbox_payload = {"image_pack": event_image_pack(event.snapshot)}
        await stores.add_outbox(
            session,
            character_id=character.id,
            text=describe_event(event, lang=lang),
            payload=outbox_payload,
        )
    await session.flush()


async def _offer_trader(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
    lang: str,
) -> ExpeditionEvent | None:
    """Торговец нейтральной фракции (ТЗ): появляется при репутации > 0; товары
    требуют уровня репутации (чем реже товар, тем выше порог)."""
    from app import reputation as reputation_app
    from app.models_game import Faction, ItemTemplate

    candidates = []
    for faction in (
        await session.scalars(
            sa.select(Faction).where(
                Faction.kind == "neutral", sa.func.jsonb_array_length(Faction.trader_offers) > 0
            )
        )
    ).all():
        rep_row = await session.get(Reputation, (character.id, faction.id))
        rep = rep_row.value if rep_row else 0
        if rep > 0:
            candidates.append((faction, rep))
    if not candidates:
        return None
    faction, _rep = rng.choice(candidates)
    base = await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "faction_quest_offer")
    )
    if base is None:
        return None

    choices: list[dict[str, Any]] = []
    for idx, offer in enumerate(faction.trader_offers):
        code = str(offer.get("code", ""))
        item = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == code))
        if item is None:
            continue
        qty = int(offer.get("qty", 1))
        price = int(offer.get("price", 0))
        min_rep = int(offer.get("min_rep", 0))
        label = f"{item.name} ×{qty} — {price} 🪙"
        if min_rep > 0:
            stage = await reputation_app.stage_label(session, min_rep, lang)
            label += f" (нужно: {stage})"
        choices.append(
            {
                "key": str(idx + 1),
                "text": label,
                "outcome": {
                    "message": f"Торговец «{faction.name}» рассматривает вашу сделку…",
                    "trader": {
                        "faction": faction.code,
                        "code": code,
                        "qty": qty,
                        "price": price,
                        "min_rep": min_rep,
                    },
                },
            }
        )
    if not choices:
        return None
    snapshot = {
        "code": "faction_trader",
        "name": f"Торговец: {faction.name}",
        "description": (
            f"К вам подходит торговец фракции «{faction.name}». "
            "Ваше имя здесь знают — взгляните на товар."
        ),
        "kind": "interactive",
        "danger_min": 1,
        "danger_max": 1,
        "can_refuse": True,  # «Уйти» — без последствий
        "script": {"choices": choices},
    }
    event = ExpeditionEvent(
        expedition_id=expedition.id,
        event_template_id=base.id,
        seq=expedition.queue_pos,
        snapshot=snapshot,
    )
    expedition.queue_pos += 1
    expedition.next_event_at = None
    expedition.fuel_remaining = max(0, int(expedition.fuel_remaining) - 1)  # перелёт к событию
    session.add(event)
    await session.flush()
    await stores.add_outbox(
        session, character_id=character.id, text=describe_event(event, lang=lang)
    )
    await session.flush()
    return event


async def _trader_purchase(
    session: AsyncSession, character: Character, trader: dict[str, Any]
) -> str:
    """Покупка у торговца: проверка репутации и квантов, выдача товара."""
    from app import economy
    from app import reputation as reputation_app
    from app.models_game import Faction, ItemTemplate

    faction = await session.scalar(
        sa.select(Faction).where(Faction.code == str(trader.get("faction", "")))
    )
    if faction is None:
        return "Торговец исчез."
    rep_row = await session.get(Reputation, (character.id, faction.id))
    rep = rep_row.value if rep_row else 0
    min_rep = int(trader.get("min_rep", 0))
    if rep < min_rep:
        stage = await reputation_app.stage_label(session, min_rep, character.lang)
        return f"Торговец отказал: нужна репутация «{stage}» с фракцией «{faction.name}»."
    price = int(trader.get("price", 0))
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    if wallet.balance < price:
        return f"Не хватает квантов: нужно {price}, есть {wallet.balance}."
    await economy.debit(
        session, character, economy.QUANT, price, reason="trader_purchase"
    )
    code, qty = str(trader.get("code", "")), int(trader.get("qty", 1))
    given = await characters.grant_items(
        session, character, code=code, qty=qty, allow_loss=True
    )
    item = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == code))
    name = item.name if item else code
    return f"Куплено: {given}× {name} за {price} 🪙."


async def _casino_roll(
    session: AsyncSession, character: Character, spec: dict[str, Any], rng: random.Random
) -> str:
    """Станция «Удача»: ставка, шанс выигрыша растёт с удачей персонажа."""
    from app import economy

    stake = int(spec.get("stake", 100))
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    if wallet.balance < stake:
        return f"Не хватает квантов на ставку: нужно {stake}, есть {wallet.balance}."
    await economy.debit(session, character, economy.QUANT, stake, reason="casino_stake")
    base = float(await stores.get_param(session, "casino.win_base_pct", 45))
    per_luck = float(await stores.get_param(session, "casino.win_luck_pct", 3))
    cap = float(await stores.get_param(session, "casino.win_cap_pct", 65))
    from app import luck as luck_app
    from app import perks as perks_app

    chance = min(cap, base + await luck_app.effective_luck(session, character) * per_luck
                 + perks_app.casino_chance_add_pct(character))  # перк «Казино-инстинкт»
    if rng.uniform(0, 100) < chance:
        await economy.credit(session, character, economy.QUANT, stake * 2, reason="casino_win")
        return f"🎰 Барабаны совпали! +{stake * 2} квантов (ставка возвращена в двойном размере)."
    return f"🎰 Не совпало. Ставка {stake} квантов ушла станции."


async def _black_market_deal(
    session: AsyncSession, character: Character, spec: dict[str, Any], rng: random.Random
) -> str:
    """Чёрный рынок: оплата, шанс обмана, товар и удар по репутации при успехе."""
    from app import characters, economy
    from app import reputation as reputation_app

    price = int(spec.get("price", 0))
    wallet = await economy.get_wallet(session, character.id, economy.QUANT)
    if wallet.balance < price:
        return f"Не хватает квантов: нужно {price}, есть {wallet.balance}."
    await economy.debit(session, character, economy.QUANT, price, reason="black_market")
    if rng.uniform(0, 100) < float(spec.get("scam_chance_pct", 25)):
        return (
            f"🕳️ Обман: шлюпка гасит огни и уходит на форсаже. "
            f"{price} квантов потеряны."
        )
    code, qty = str(spec.get("item", "")), int(spec.get("qty", 1))
    given = await characters.grant_items(session, character, code=code, qty=qty, allow_loss=True)
    item = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == code))
    name = item.name if item else code
    lines = [f"🤝 Сделка состоялась: {given}× {name} за {price} 🪙."]
    faction_code, rep_delta = str(spec.get("rep_faction", "")), int(spec.get("rep_delta", 0))
    if faction_code and rep_delta:
        lines.extend(
            await reputation_app.apply_deltas(
                session, character, {faction_code: rep_delta}, character.lang
            )
        )
    return "\n".join(lines)


async def _offer_faction_quest(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
    lang: str,
) -> ExpeditionEvent | None:
    """Событие-посланник: случайная нейтральная фракция предлагает квест (ТЗ).

    Можно взять (награда + репутация с фракцией) или пропустить без последствий.
    """
    from app.models_game import CharacterQuest, Faction, QuestTemplate

    taken = set(
        (
            await session.scalars(
                sa.select(QuestTemplate.code)
                .join(CharacterQuest, CharacterQuest.quest_id == QuestTemplate.id)
                .where(CharacterQuest.character_id == character.id)
            )
        ).all()
    )
    candidates = [
        q
        for q in (
            await session.scalars(
                sa.select(QuestTemplate).where(
                    QuestTemplate.kind == "faction", QuestTemplate.status == "published"
                )
            )
        ).all()
        if q.code not in taken
    ]
    if not candidates:
        return None
    quest = rng.choice(candidates)
    base = await session.scalar(
        sa.select(EventTemplate).where(EventTemplate.code == "faction_quest_offer")
    )
    if base is None:
        return None
    faction = await session.get(Faction, quest.faction_id) if quest.faction_id else None
    faction_name = faction.name if faction else "?"
    snapshot = {
        "code": "faction_quest_offer",
        "name": f"Посланник: {faction_name}",
        "description": (
            f"К вам на связь выходит представитель фракции «{faction_name}». "
            f"{quest.description}"
        ),
        "kind": "interactive",
        "danger_min": 1,
        "danger_max": 1,
        "can_refuse": True,  # «Пропустить» = обычный отказ, ничего не происходит (ТЗ)
        "script": {
            "choices": [
                {
                    "key": "accept",
                    "text": "Взять задание",
                    "outcome": {
                        "message": f"Вы приняли задание «{quest.name}».",
                        "faction_quest": quest.code,
                    },
                },
            ]
        },
    }
    event = ExpeditionEvent(
        expedition_id=expedition.id,
        event_template_id=base.id,
        seq=expedition.queue_pos,
        snapshot=snapshot,
    )
    expedition.queue_pos += 1
    expedition.next_event_at = None
    expedition.fuel_remaining = max(0, int(expedition.fuel_remaining) - 1)  # перелёт к событию
    session.add(event)
    await session.flush()
    await stores.add_outbox(
        session, character_id=character.id, text=describe_event(event, lang=lang)
    )
    await session.flush()
    return event


# --- разрешение событий --------------------------------------------------------


async def _apply_outcome(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    event: ExpeditionEvent,
    outcome: dict[str, Any],
    rng: random.Random,
) -> list[str]:
    """Применяет исход: награды (прямой дроп при полном инвентаре — ТЗ), урон корпусу."""
    effects: list[str] = []
    fuel_delta = int(outcome.get("fuel", 0))
    if fuel_delta:
        before = expedition.fuel_remaining
        expedition.fuel_remaining = max(0, before + fuel_delta)
        actual = expedition.fuel_remaining - before
        if actual:
            effects.append(
                t("effect_fuel", character.lang, delta=f"+{actual}" if actual > 0 else str(actual))
            )
    luck_delta = int(outcome.get("luck", 0))
    if luck_delta:
        character.luck += luck_delta
        effects.append(
            t("effect_luck", character.lang, delta=f"+{luck_delta}" if luck_delta > 0 else str(luck_delta))
        )
    # положительный исход события может повысить удачу (ТЗ; шанс затухает ×3)
    if str(outcome.get("polarity")) == "positive" and await luck_app.roll_event_luck_gain(
        session, character, rng
    ):
        effects.append(t("effect_luck_gain", character.lang))
    # негативный исход события: шанс поломки (ТЗ)
    if str(outcome.get("polarity")) == "negative":
        mal_chance = int(await stores.get_param(session, "malfunction.negative_chance_pct", 33))
        if rng.random() * 100 < mal_chance:
            ship = await get_ship(session, character.id)
            ship.malfunctions += 1
            effects.append(t("effect_malfunction", character.lang))
    trader = outcome.get("trader")
    if trader:
        effects.append(await _trader_purchase(session, character, trader))
    faction_quest = outcome.get("faction_quest")
    if faction_quest:
        from app.quests import accept_faction_quest_offer

        line = await accept_faction_quest_offer(session, character, str(faction_quest))
        if line:
            effects.append(line)
    battle_spec = outcome.get("battle")
    pvp_spec = outcome.get("pvp_battle")
    peace_spec = outcome.get("pvp_peace")
    # нейтральные фракции (ТЗ): спор/помощь/скупщик реликвий — источники репутации
    dispute = outcome.get("dispute")
    if isinstance(dispute, dict) and dispute.get("support"):
        from app import reputation as reputation_app

        rep = int(await stores.get_param(session, "neutral.dispute_rep", 250))
        effects.extend(
            await reputation_app.apply_deltas(
                session, character, {str(dispute["support"]): rep}, character.lang
            )
        )
    help_spec = outcome.get("help")
    if isinstance(help_spec, dict):
        from app import economy
        from app import reputation as reputation_app

        item_code, qty = str(help_spec["item"]), int(help_spec["qty"])
        removed = await characters.remove_items(session, character, code=item_code, qty=qty)
        if removed < qty:
            raise DomainError(
                "no_item",
                f"Не хватает «{await characters.item_name(session, item_code)}» "
                f"(нужно {qty}).",
            )
        q_min, q_max = (int(v) for v in help_spec.get("quant", [50, 150]))
        quants = rng.randint(min(q_min, q_max), max(q_min, q_max))
        await economy.credit(session, character, economy.QUANT, quants, reason="neutral_help")
        effects.append(f"— 🪙 +{quants} квантов за детали")
        effects.extend(
            await reputation_app.apply_deltas(
                session, character, {str(help_spec["faction"]): int(help_spec["rep"])},
                character.lang,
            )
        )
    relic_sale = outcome.get("relic_sale")
    if isinstance(relic_sale, dict):
        from app import economy
        from app import reputation as reputation_app

        _, inv_rows = await characters.list_inventory(session, character.id)
        shards = sum(r.qty for r in inv_rows if r.code == "relic_shard")
        if shards <= 0:
            raise DomainError("no_item", "У вас нет частей древней реликвии.")
        from app import perks as perks_app

        price = int(relic_sale["price"])
        price = max(1, int(round(price * perks_app.relic_price_mult(character))))  # «Археолог»
        await characters.remove_items(session, character, code="relic_shard", qty=shards)
        total = price * shards
        await economy.credit(session, character, economy.QUANT, total, reason="relic_sale")
        effects.append(f"— 🪙 +{total} квантов за {shards} осколков ({price}/шт.)")
        rep = int(await stores.get_param(session, "neutral.relic_rep", 150))
        effects.extend(
            await reputation_app.apply_deltas(
                session, character, {str(relic_sale["faction"]): rep}, character.lang
            )
        )
    trader_sale = outcome.get("trader_sale")
    if isinstance(trader_sale, dict):
        # скупщик выкупает торговые товары (0096): цена рынка + наценка
        from app import economy
        from app import reputation as reputation_app

        item_code = str(trader_sale["item"])
        qty = int(trader_sale["qty"])
        price = int(trader_sale["price"])
        removed = await characters.remove_items(session, character, code=item_code, qty=qty)
        if removed < qty:
            name = await characters.item_name(session, item_code)
            raise DomainError(
                "no_item",
                f"Торговцу нужно {qty}× «{name}», а в инвентаре {removed}.",
            )
        total = price * removed
        await economy.credit(session, character, economy.QUANT, total, reason="trader_sale")
        name = await characters.item_name(session, item_code)
        effects.append(f"— 🪙 +{total} квантов за {removed}× «{name}» ({price}/шт.)")
        rep = int(await stores.get_param(session, "trader.goods_rep", 100))
        effects.extend(
            await reputation_app.apply_deltas(
                session, character, {str(trader_sale["faction"]): rep}, character.lang
            )
        )
    if outcome.get("war_provocation"):
        from app import war as war_app

        await war_app.on_provocation(session, character)
        effects.append("⚔️ Провокация обострила напряжение между фракциями.")
    # --- уход от PvP-перехвата: тепловые ловушки (0081) -----------------------
    if outcome.get("intercept_escape"):
        removed = await characters.remove_items(session, character, code="heat_decoys", qty=1)
        if removed > 0:
            from app import perks as perks_app

            saved = rng.uniform(0, 100) < perks_app.decoy_save_chance_pct(character)
            if saved:
                await characters.grant_items(
                    session, character, code="heat_decoys", qty=1, allow_loss=True
                )
            effects.append(
                "🌡️ Тепловые ловушки сброшены: ваш корабль уходит с курса, "
                "перехватчик бьёт по ложной цели."
                + (" Ловушка цела — пиротехник!" if saved else "")
            )
        else:
            effects.append("Ловушек не осталось — побег не удался, противник настроен решительно.")
    # --- разнообразные PvE-события (app/events_extra) -------------------------
    casino = outcome.get("casino")
    if isinstance(casino, dict):
        effects.append(await _casino_roll(session, character, casino, rng))
    black_market = outcome.get("black_market")
    if isinstance(black_market, dict):
        effects.append(await _black_market_deal(session, character, black_market, rng))
    refugee_pickup = outcome.get("refugee_pickup")
    if isinstance(refugee_pickup, dict):
        expedition.state["refugee"] = {
            "kind": str(refugee_pickup.get("kind", "thanks")),
            "due_pos": expedition.queue_pos + int(refugee_pickup.get("in_events", 2)),
        }
        effects.append("🧍 Пассажир устроился в трюме.")
    malfunction_n = int(outcome.get("malfunction", 0) or 0)
    if malfunction_n > 0:
        ship_now = await get_ship(session, character.id)
        ship_now.malfunctions += malfunction_n
        effects.append(t("effect_malfunction", character.lang))
    luck_curse = outcome.get("luck_curse")
    if isinstance(luck_curse, dict):
        await luck_app.apply_luck_delta(
            session,
            character,
            int(luck_curse.get("delta", -5)),
            int(luck_curse.get("duration_sec", 3600)),
        )
        effects.append(
            f"🌫️ Метка бездны: удача {int(luck_curse.get('delta', -5))} "
            f"на {int(luck_curse.get('duration_sec', 3600)) // 60} мин."
        )
    luck_aura = outcome.get("luck_aura")
    if isinstance(luck_aura, dict):
        await luck_app.apply_luck_delta(
            session,
            character,
            int(luck_aura.get("delta", 2)),
            int(luck_aura.get("duration_sec", 7200)),
        )
        effects.append(
            f"🌈 Аура туманности: удача +{int(luck_aura.get('delta', 2))} "
            f"на {int(luck_aura.get('duration_sec', 7200)) // 60} мин."
        )
    jettison = outcome.get("jettison")
    if isinstance(jettison, dict):
        removed = await characters.remove_items(
            session, character, code=str(jettison.get("code", "")), qty=int(jettison.get("qty", 1))
        )
        if removed:
            name = await characters.item_name(session, str(jettison.get("code", "")))
            effects.append(f"🗑 Сброшено: {removed}× {name}.")
    wait_spec = outcome.get("wait")
    if isinstance(wait_spec, dict):
        # «Ожидание» (ТЗ): событие остаётся открытым до таймера; прерывание без награды
        from app import eventgames

        await eventgames.start_wait(session, character, expedition, event, wait_spec)
        duration = int(wait_spec.get("duration_sec", 1200))
        effects.append(
            f"⏳ Вы заняты: ожидание {duration // 60} мин. "
            "Прервать можно кнопкой ниже — но тогда награда сгорит."
        )
        await session.flush()
        return effects
    dodge_spec = outcome.get("dodge")
    if isinstance(dodge_spec, dict):
        # «Уклонение от астероидов» (ТЗ): волны со скрытыми паузами и сигналом
        from app import eventgames

        waves = await eventgames.start_dodge(session, character, expedition, event, dodge_spec)
        effects.append(
            f"☄️ Астероидный рой! Волн: {waves}. Кнопки скроются — ловите сигнал!"
        )
        await session.flush()
        return effects
    search_spec = outcome.get("search")
    if isinstance(search_spec, dict):
        # «Поиск на планете» (ТЗ): попытки + таймеры + окно реакции
        from app import eventgames

        await eventgames.start_search(session, character, expedition, event, search_spec)
        effects.append(
            f"🪐 Вы высаживаетесь. Попыток поиска: {int(search_spec.get('attempts', 3))}. "
            "Жмите «Искать» и следите за сигналом!"
        )
        await session.flush()
        return effects
    if isinstance(peace_spec, dict) and isinstance(peace_spec.get("enemy"), dict):
        # «Разойтись мирно» (ТЗ): предложение защитнику; бой — если он против или молчит
        from app import pvp as pvp_app

        enemy = dict(peace_spec["enemy"])
        timeout = await pvp_app.offer_peace(session, character, expedition, event, enemy)
        effects.append(
            f"🤝 Вы предложили капитану {enemy.get('name', '?')} разойтись мирно. "
            f"Ожидание ответа: до {timeout} сек."
        )
        await session.flush()
        return effects
    evade = outcome.get("evade")
    if isinstance(evade, dict):
        # уйти с курса можно не всегда: та же вероятность, что и побег из боя (ТЗ)
        chance = int(await stores.get_param(session, "combat.retreat_chance_pct", 60))
        if rng.uniform(0, 100) < chance:
            effects.append(str(evade.get("message_ok") or t("evade_ok", character.lang)))
        else:
            effects.append(str(evade.get("message_fail") or t("evade_fail", character.lang)))
            if isinstance(evade.get("pvp_enemy"), dict):
                pvp_spec = {"enemy": evade["pvp_enemy"]}
            else:
                battle_spec = {
                    "enemy": evade.get("enemy"),
                    "enemies": evade.get("enemies"),
                    "weights": evade.get("weights"),
                }
    if isinstance(pvp_spec, dict) and isinstance(pvp_spec.get("enemy"), dict):
        # PvP-перехват (ТЗ): бой против снапшота другого капитана; если тот
        # онлайн — реальный PvP-бой с общим состоянием (ходы по очереди)
        from app import pvp as pvp_app
        from app.battles import describe_battle_intro

        enemy = dict(pvp_spec["enemy"])
        from app import pvpreal

        real = await pvpreal.try_real_intercept(session, character, enemy)
        if real is not None:
            effects.append(
                t("battle_join", character.lang, name=str(enemy.get("name", "соперник")))
                + " (реальный капитан!)"
            )
            event.status = "resolved"
            event.resolution = {
                "outcome": outcome,
                "effects": effects,
                "pvp_real_battle_id": str(real.id),
            }
            event.resolved_at = datetime.now(UTC)
            from app.quests import track

            await track(session, character, "event_resolved", {"code": event.snapshot.get("code")})
            await session.flush()
            return effects
        battle = await pvp_app.start_pvp_battle(
            session, character, enemy,
            expedition=expedition if expedition.status == "active" else None,
        )
        enemy_name = str(battle.enemy_snapshot.get("name", "соперник"))
        effects.append(t("battle_join", character.lang, name=enemy_name))
        intro_delay = float(await stores.get_param(session, "messages.status_delay_sec", 2))
        await stores.add_outbox(
            session,
            character_id=character.id,
            text=await describe_battle_intro(session, battle, character.lang),
            delay_sec=intro_delay,
        )
        event.status = "resolved"
        event.resolution = {
            "outcome": outcome,
            "effects": effects,
            "battle_id": str(battle.id),
        }
        event.resolved_at = datetime.now(UTC)
        from app.quests import track

        await track(session, character, "event_resolved", {"code": event.snapshot.get("code")})
        await session.flush()
        return effects
    if battle_spec:
        # исход события — начало боя (ТЗ: события могут запускать пошаговые бои)
        from app.battles import start_battle

        enemy_code = str(battle_spec.get("enemy") or "")
        pool = [str(c) for c in battle_spec.get("enemies") or []]  # пул: враждебные чаще
        if not enemy_code and pool:
            from app import reputation as reputation_app

            weights = [float(w) for w in battle_spec.get("weights") or []] or None
            picked = await reputation_app.pick_enemy_by_reputation(
                session, character, pool, rng, base_weights=weights
            )
            if picked is None:
                # все противники пула — своей фракции: боя нет (ТЗ)
                event.status = "resolved"
                event.resolution = {"outcome": outcome, "effects": effects}
                event.resolved_at = datetime.now(UTC)
                await session.flush()
                return effects
            enemy_code = picked
        battle = await start_battle(
            session,
            character,
            enemy_code=enemy_code,
            expedition=expedition if expedition.status == "active" else None,
        )
        if outcome.get("war_pve"):
            # бой фронта недели: победа начислит очки вклада (app/front_war)
            battle.state["war_pve"] = True
        from app.battles import describe_battle_intro

        enemy_name = str(battle.enemy_snapshot.get("name", "?"))
        effects.append(t("battle_join", character.lang, name=enemy_name))
        # вступительная карточка — с задержкой, иначе outbox обгоняет прямой
        # ответ «Вы вступили в бой» (ТЗ: сначала кто противник, потом статы)
        intro_delay = float(await stores.get_param(session, "messages.status_delay_sec", 2))
        await stores.add_outbox(
            session,
            character_id=character.id,
            text=await describe_battle_intro(session, battle, character.lang),
            delay_sec=intro_delay,
        )
        event.status = "resolved"
        event.resolution = {
            "outcome": outcome,
            "effects": effects,
            "battle_id": str(battle.id),
        }
        event.resolved_at = datetime.now(UTC)
        # награда за бой из события (например, благодарность спасённого конвоя)
        rep_deltas = outcome.get("reputation") or {}
        if rep_deltas:
            from app import reputation as reputation_app

            effects.extend(
                await reputation_app.apply_deltas(session, character, rep_deltas, character.lang)
            )
        from app.quests import track

        await track(session, character, "event_resolved", {"code": event.snapshot.get("code")})
        await session.flush()
        return effects

    # Явные grants выдаются ВСЕГДА: полярность — это цена исхода (урон/бой/
    # шанс поломки), а не отмена заявленного лута. Пример: глубокая разведка
    # жилы и трюм корабля-призрака дают ресурсы ПРИ негативной полярности.
    # Полярность по-прежнему глушит только бонусный дроп и влияет на удачу.
    polarity = str(outcome.get("polarity") or "")
    grants_allowed = polarity not in ("neutral", "negative")
    grants = outcome.get("grants", [])
    grant_names: dict[str, str] = {}
    if grants:
        grant_names = {
            str(code): str(name)
            for code, name in (
                await session.execute(
                    sa.select(ItemTemplate.code, ItemTemplate.name).where(
                        ItemTemplate.code.in_([str(g["code"]) for g in grants])
                    )
                )
            ).all()
        }
    from app import perks as perks_app

    vein_mult = (
        perks_app.vein_qty_mult(character)
        if str(event.snapshot.get("code", "")).startswith("vein_")
        else 1.0
    )
    for grant in grants:
        code = str(grant["code"])
        qty = max(1, int(round(int(grant["qty"]) * vein_mult)))  # перк «Геолог»
        given = await characters.grant_items(
            session, character, code=code, qty=qty, allow_loss=True
        )
        label = grant_names.get(code, code)
        if given > 0:
            effects.append(t("effect_got", character.lang, qty=given, code=label))
        if given < qty:
            effects.append(t("effect_lost_full", character.lang, qty=qty - given, code=label))

    damage = int(outcome.get("hull_damage", 0))
    if damage > 0:
        ship = await get_ship(session, character.id)
        ship.current_hull = max(0, ship.current_hull - damage)
        effects.append(t("effect_hull_damage", character.lang, damage=damage))
        if ship.current_hull == 0:
            await _apply_defeat(session, character, expedition, rng)
            effects.append(t("effect_ship_down", character.lang))

    # восстановление топлива (% от максимального запаса) — топливный тайник (ТЗ)
    fuel_restore_pct = float(outcome.get("fuel_restore_pct", 0))
    if fuel_restore_pct > 0:
        capacity = await _fuel_capacity(session, character)
        added = max(1, round(capacity * fuel_restore_pct / 100))
        before_fuel = expedition.fuel_remaining
        expedition.fuel_remaining = min(capacity, expedition.fuel_remaining + added)
        effects.append(
            t(
                "effect_fuel_restore",
                character.lang,
                qty=expedition.fuel_remaining - before_fuel,
            )
        )

    # кванты: положительное — начисление; отрицательное — списание (не глубже нуля)
    quant_delta = int(outcome.get("quant", 0))
    if quant_delta:
        from app import economy as economy_app

        if quant_delta > 0:
            from app import mutators

            quant_delta = max(1, int(round(quant_delta * mutators.mult(
                await mutators.active(session), "event_quant_mult"
            ))))
            from app import cosmic_threat

            quant_delta = max(1, int(round(
                quant_delta * await cosmic_threat.threat_debuff_mult(session, character, "quant")
            )))
            await economy_app.credit(
                session, character, economy_app.QUANT, quant_delta, reason="event_quant"
            )
            effects.append(t("effect_quant", character.lang, delta=f"+{quant_delta}"))
        else:
            wallet = await economy_app.get_wallet(session, character.id, economy_app.QUANT)
            taken = min(wallet.balance, -quant_delta)
            if taken:
                await economy_app.debit(
                    session, character, economy_app.QUANT, taken, reason="event_quant"
                )
                effects.append(t("effect_quant", character.lang, delta=str(-taken)))

    if grants_allowed:
        effects.extend(await _roll_expedition_drop(session, character, rng))

    # репутация из исхода события: {"faction_code": ±N} (ТЗ)
    rep_deltas = outcome.get("reputation") or {}
    if rep_deltas:
        from app import perks as perks_app
        from app import reputation as reputation_app

        mult = perks_app.rep_positive_mult(character)  # перк «Дипломат»: только плюс
        rep_deltas = {
            k: (int(round(v * mult)) if v > 0 else v) for k, v in rep_deltas.items()
        }
        effects.extend(
            await reputation_app.apply_deltas(session, character, rep_deltas, character.lang)
        )

    # негативная удача: внеплановая поломка (чем ниже удача, тем чаще);
    # не более 2 таких поломок за экспедицию — иначе проклятие съедает весь запас
    _state = expedition.state or {}
    if int(_state.get("luck_mal", 0)) < 2 and await luck_app.negative_malfunction_roll(
        session, character, rng
    ):
        _state["luck_mal"] = int(_state.get("luck_mal", 0)) + 1
        expedition.state = _state
        ship_unlucky = await get_ship(session, character.id)
        ship_unlucky.malfunctions += 1
        effects.append("🛠️ Невезение: непредвиденная поломка на корабле.")

    event.status = "resolved"
    event.resolution = {"outcome": outcome, "effects": effects}
    event.resolved_at = datetime.now(UTC)
    from app.quests import track

    await track(session, character, "event_resolved", {"code": event.snapshot.get("code")})
    await session.flush()
    return effects


async def _roll_expedition_drop(
    session: AsyncSession, character: Character, rng: random.Random
) -> list[str]:
    """Бонусный дроп предметов с drop_weight > 0 (настраивается в админ-панели).

    Каждый предмет бросает независимый шанс drop_weight %; количество — из
    диапазона [drop_qty_min, drop_qty_max]. Полный инвентарь — прямой дроп с
    потерей остатка (правило ТЗ). Боевые события сюда не попадают: у врагов
    свои таблицы добычи.
    """
    # редкие/эпические РЕСУРСЫ молча не падают — приходят жилами (ТЗ);
    # прочие предметы (special/компоненты) падают независимо от редкости
    templates = (
        await session.scalars(
            sa.select(ItemTemplate)
            .where(
                ItemTemplate.drop_weight > 0,
                sa.not_(
                    sa.and_(
                        ItemTemplate.category == "resource",
                        ItemTemplate.rarity.in_(["rare", "epic"]),
                    )
                ),
            )
            .order_by(ItemTemplate.code)
        )
    ).all()
    from app import adaptive
    from app import perks as perks_app

    loot_mult = (
        await adaptive.loot_multiplier(session, character)
        * await luck_app.loot_factor(session, character)
        * perks_app.event_drop_mult(character)  # перк «Мусорщик»
    )
    lines: list[str] = []
    for template in templates:
        if rng.random() * 100 >= template.drop_weight * loot_mult:
            continue
        qty = rng.randint(template.drop_qty_min, max(template.drop_qty_min, template.drop_qty_max))
        given = await characters.grant_items(
            session, character, code=template.code, qty=qty, allow_loss=True
        )
        if given > 0:
            lines.append(t("effect_got", character.lang, qty=given, code=template.name))
        if given < qty:
            lines.append(
                t("effect_lost_full", character.lang, qty=qty - given, code=template.name)
            )
    return lines


async def _apply_defeat(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> None:
    """Поражение (ТЗ): автовозврат, поломки, потеря случайной доли добычи экспедиции.

    Ранее имевшиеся ресурсы не затрагиваются; теряются только предметы с
    флагом losable_on_defeat; редкие/уникальные по умолчанию защищены.
    """
    ship = await get_ship(session, character.id)
    malfunctions = int(await stores.get_param(session, "defeat.malfunctions", 1))
    ship.malfunctions += malfunctions

    loss_min = int(await stores.get_param(session, "defeat.loss_min_pct", 10))
    loss_max = int(await stores.get_param(session, "defeat.loss_max_pct", 30))
    loss_pct = rng.randint(loss_min, loss_max)

    # добыча текущей экспедиции = суммы grants в resolution её событий
    gained: dict[str, int] = {}
    resolved_events = (
        await session.scalars(
            sa.select(ExpeditionEvent).where(
                ExpeditionEvent.expedition_id == expedition.id,
                ExpeditionEvent.status == "resolved",
            )
        )
    ).all()
    for ev in resolved_events:
        outcome = (ev.resolution or {}).get("outcome", {})
        for grant in outcome.get("grants", []):
            gained[str(grant["code"])] = gained.get(str(grant["code"]), 0) + int(grant["qty"])

    lost_lines: list[str] = []
    for code, qty in gained.items():
        template = await session.scalar(sa.select(ItemTemplate).where(ItemTemplate.code == code))
        if template is None or not template.losable_on_defeat:
            continue  # редкие/уникальные защищены (ТЗ, флаг на предмете)
        lost = round(qty * loss_pct / 100)
        if lost > 0:
            removed = await characters.remove_items(session, character, code=code, qty=lost)
            if removed > 0:
                lost_lines.append(
                    f"потеряно {removed}× {await characters.item_name(session, code)}"
                )

    await _start_return(session, character, expedition, reason="defeat", extra=lost_lines)


async def resolve_choice(
    session: AsyncSession,
    character: Character,
    key: str,
    *,
    rng: random.Random | None = None,
) -> ExpeditionEvent:
    rng = rng or random.Random()
    expedition = await get_ongoing_expedition(session, character.id)
    if expedition is None or expedition.status != "active":
        raise DomainError("no_expedition", "Экспедиция не активна.")
    event = await _current_offered_event(session, expedition)
    if event is None:
        raise DomainError("no_event", "Нет активного события — идите дальше (go).")
    resolution = event.resolution or {}
    if resolution.get("peace_pending"):
        raise DomainError(
            "peace_pending", "Ожидание ответа соперника на предложение мира…"
        )
    if (
        resolution.get("wait_pending")
        or resolution.get("search")
        or resolution.get("dodge")
    ):
        raise DomainError(
            "event_busy", "Действие уже идёт — дождитесь результата или прервите его."
        )
    snapshot = event.snapshot

    choices = snapshot.get("script", {}).get("choices", [])
    choice = next((c for c in choices if str(c.get("key")) == key), None)
    if choice is None:
        raise DomainError("bad_choice", f"Нет варианта «{key}».")
    outcome: dict[str, Any] = (
        pick_variant(
            choice["variants"], rng, luck=await luck_app.effective_luck(session, character)
        )
        if "variants" in choice
        else choice["outcome"]
    )
    await _apply_outcome(session, character, expedition, event, outcome, rng)
    from app.battles import get_active_battle

    # «Состояние корабля» — только когда событие завершено; долгоживущие
    # механики (ожидание/поиск/уклонение/мир) ещё идут — статус преждевременен
    resolution_now = event.resolution or {}
    still_pending = any(
        resolution_now.get(k)
        for k in ("wait_pending", "search", "dodge", "peace_pending")
    )
    if (
        not still_pending
        and event.status in ("resolved", "declined")
        and await get_active_battle(session, character.id) is None
    ):
        await _queue_status(session, character)
    return event


async def decline_event(session: AsyncSession, character: Character) -> ExpeditionEvent:
    expedition = await get_ongoing_expedition(session, character.id)
    if expedition is None or expedition.status != "active":
        raise DomainError("no_expedition", "Экспедиция не активна.")
    event = await _current_offered_event(session, expedition)
    if event is None:
        raise DomainError("no_event", "Нет активного события.")
    if not event.snapshot.get("can_refuse", False):
        raise DomainError("cannot_refuse", "Отказ от этого события невозможен.")
    event.status = "declined"
    event.resolved_at = datetime.now(UTC)
    event.resolution = {"declined": True}
    await _queue_status(session, character)  # отказ тоже завершает событие
    await session.flush()
    return event


# --- возвращение ---------------------------------------------------------------


async def _start_return(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    *,
    reason: str,
    extra: list[str] | None = None,
) -> None:
    """Начало возвращения: задержка + таймер прибытия + сообщение игроку (ТЗ)."""
    delay = int(await stores.get_param(session, "expedition.return_delay_sec", 60))
    now = datetime.now(UTC)
    expedition.status = "returning"
    expedition.return_reason = reason
    expedition.return_eta = now + timedelta(seconds=delay)

    ship = await get_ship(session, character.id)
    ship.status = "returning"
    if reason == "fuel_empty":
        ship.malfunctions += int(await stores.get_param(session, "fuel_empty.malfunctions", 1))

    # перевыставление таймера (идемпотентно: старый отменяется)
    await stores.cancel_timer(
        session,
        timer_type="exp_return_arrival",
        payload_id_key="expedition_id",
        payload_id=str(expedition.id),
    )
    session.add(
        Timer(
            type="exp_return_arrival",
            character_id=character.id,
            payload={"expedition_id": str(expedition.id)},
            fires_at=expedition.return_eta,
        )
    )

    messages = {
        "voluntary": t(
            "ret_started", character.lang, delay=delay, fuel=expedition.fuel_remaining
        ),
        "fuel_empty": t("ret_fuel_empty", character.lang),
        "defeat": t("ret_defeat", character.lang),
    }
    text = messages[reason]
    if extra:
        text += "\n" + "\n".join(extra)
    # уведомление об отправлении идёт как ответ на команду (клавиатура обновится);
    # дубль в outbox не нужен — иначе игрок получает одно и то же дважды
    await session.flush()


async def request_return(session: AsyncSession, character: Character) -> None:
    """Добровольное возвращение (ТЗ): всегда успешно, без штрафа, топливо сохраняется,
    нельзя только во время активного события/боя."""
    from app.battles import get_active_battle

    if await get_active_battle(session, character.id) is not None:
        raise DomainError("battle_active", "Во время боя вернуться нельзя.")
    expedition = await get_ongoing_expedition(session, character.id)
    if expedition is None:
        raise DomainError("no_expedition", "Экспедиция не активна.")
    if expedition.status == "returning":
        raise DomainError("already_returning", "Корабль уже возвращается.")
    _raise_if_repairing(expedition)
    _raise_if_traveling(expedition)
    offered = await _current_offered_event(session, expedition)
    if offered is not None:
        snap = offered.snapshot
        hint = " или напишите decline (отказаться)" if snap.get("can_refuse") else ""
        raise DomainError(
            "event_pending",
            f"Сначала выберите вариант ответа на событие «{snap.get('name', '?')}» — нажмите кнопку с цифрой (1, 2…){hint}.",
        )
    await _start_return(session, character, expedition, reason="voluntary")


async def arrive_expedition(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Обработчик таймера прибытия (worker). Идемпотентна: returning → completed."""
    expedition = await session.get(Expedition, uuid.UUID(str(payload["expedition_id"])))
    if expedition is None or expedition.status != "returning":
        return
    character = await session.get(Character, expedition.character_id)
    lang = character.lang if character is not None else "ru"
    expedition.status = "completed"
    expedition.arrived_at = datetime.now(UTC)
    ship = await get_ship(session, expedition.character_id)
    ship.status = "dock"
    # остаток топлива экспедиции — обратно в бак корабля (иначе заправка
    # видела «полный» бак, а игрок — остаток с экспедиции)
    ship.fuel = expedition.fuel_remaining
    if character is not None:
        character.hall = "main"  # после экспедиции игрок попадает в основной зал (ТЗ)
    await stores.add_outbox(
        session,
        character_id=expedition.character_id,
        text=t(
            "arrived",
            lang,
            depth=expedition.depth,
            fuel=expedition.fuel_remaining,
        ),
        payload={"image_pack": "port_main"},
    )
    await session.flush()


async def describe_ship_status(session: AsyncSession, character: Character) -> str:
    """Сводка состояния: прочность (с индикатором), поломки, свободные слоты.

    Блоки разделены пустыми строками, у каждого — иконка (читаемость в чате).
    """
    from core.battle import hp_bar

    lang = character.lang
    ship = await get_ship(session, character.id)
    from app.modules import effective_max_hull

    cap = await effective_max_hull(session, character)
    bar, pct = hp_bar(ship.current_hull, max(1, cap))
    inventory, rows = await characters.list_inventory(session, character.id)
    hull_block = t("status_hull", lang, cur=ship.current_hull, max=cap) + f"\n{bar} {pct}%"
    if inventory.size_limit is not None:
        free = max(0, inventory.size_limit - len(rows))
        inventory_line = t("status_inventory", lang, free=free, total=inventory.size_limit)
    else:
        inventory_line = t("status_inventory_unlimited", lang)
    return "\n\n".join(
        [
            t("status_title", lang),
            hull_block,
            t("status_malfunctions", lang, n=ship.malfunctions),
            inventory_line,
        ]
    )


async def _queue_status(session: AsyncSession, character: Character) -> None:
    """Отдельное сообщение о состоянии корабля — после КАЖДОГО завершения события.

    Небольшая задержка: игрок успевает прочитать итоги события (ТЗ заказчика)."""
    delay = float(await stores.get_param(session, "messages.event_status_delay_sec", 10))
    await stores.add_outbox(
        session,
        character_id=character.id,
        text=await describe_ship_status(session, character),
        payload={"image_pack": "between_events"},
        delay_sec=delay,
    )


async def _resource_vein_code(session: AsyncSession, rng: random.Random) -> str | None:
    """Жила редкого/эпического ресурса (ТЗ): шанс каждой = drop_weight предмета."""
    rows = (
        await session.execute(
            sa.select(ItemTemplate.code, ItemTemplate.drop_weight)
            .where(
                ItemTemplate.category == "resource",
                ItemTemplate.rarity.in_(["rare", "epic"]),
                ItemTemplate.drop_weight > 0,
            )
            .order_by(ItemTemplate.code)
        )
    ).all()
    for code, weight in rows:
        if rng.uniform(0, 100) < float(weight):
            return f"vein_{code}"
    return None


async def _fuel_capacity(session: AsyncSession, character: Character) -> int:
    """Максимальный запас топлива: класс корпуса + прокачка двигателя (0095)."""
    ship = await get_ship(session, character.id)
    from app.ships import ship_base_stats

    return (await ship_base_stats(session, ship))["fuel_capacity"]


async def describe_travel(
    session: AsyncSession, character: Character, expedition: Expedition
) -> str:
    """Экран путешествия между событиями: текст + индикатор топлива (как HP)."""
    from core.battle import hp_bar

    lang = character.lang
    # максимум шкалы — ёмкость бака; fuel_at_start — лишь точка старта (баг 93/93)
    capacity = await _fuel_capacity(session, character)
    bar, pct = hp_bar(expedition.fuel_remaining, max(1, capacity))
    fuel_block = (
        t("fuel_line", lang, cur=expedition.fuel_remaining, max=capacity)
        + f"\n{bar} {pct}%"
    )
    # вступительный текст — случайный из пула travel.texts (админ-панель);
    # пусто/нет ключа — текст по умолчанию из локали
    from app import tips as tips_app

    pool = await tips_app.text_pool(session, "travel.texts")
    intro = random.choice(pool) if pool else t("travel_started", lang)
    return "\n\n".join([intro, fuel_block])


# --- «Залатать корабль» (ремонт в экспедиции) -------------------------------------


def _raise_if_traveling(expedition: Expedition | None) -> None:
    """В пути между событиями доступна только кнопка «Инфо»."""
    if expedition is not None and expedition.next_event_at is not None:
        now = datetime.now(UTC)
        if expedition.next_event_at > now:
            wait = int((expedition.next_event_at - now).total_seconds()) + 1
            raise DomainError(
                "traveling", f"Вы в пути — следующее событие через {wait}с.", details={"wait_sec": wait}
            )


def _raise_if_repairing(expedition: Expedition | None) -> None:
    """Ремонт идёт, пока patch_eta не снят обработчиком таймера (patch_complete).

    Строгая проверка (не только eta в будущем): иначе между истечением eta и
    срабатыванием таймера можно было запустить второй ремонт — двойной таймер,
    и уведомление о завершении приходило один раз на два ремонта.
    """
    if expedition is not None and expedition.patch_eta is not None:
        wait = max(1, int((expedition.patch_eta - datetime.now(UTC)).total_seconds()) + 1)
        raise DomainError(
            "ship_repairing", f"Идёт ремонт корабля — осталось {wait}с.", details={"wait_sec": wait}
        )


async def start_patch(session: AsyncSession, character: Character) -> int:
    """Начать ремонт: восстановит текущую прочность до максимума (с учётом травм).

    Длительность — config ship.patch_duration_sec (базово 20с), идёт в реальном
    времени (таймер, офлайн продолжается). Пока идёт ремонт: go/return недоступны.
    """
    from app.battles import get_active_battle

    if await get_active_battle(session, character.id) is not None:
        raise DomainError("battle_active", "Нельзя ремонтироваться в бою.")
    expedition = await get_ongoing_expedition(session, character.id)
    if expedition is None or expedition.status != "active":
        raise DomainError("no_expedition", "Экспедиция не активна.")
    _raise_if_repairing(expedition)
    _raise_if_traveling(expedition)
    offered = await _current_offered_event(session, expedition)
    if offered is not None:
        raise DomainError("event_pending", "Сначала завершите событие.")
    ship = await get_ship(session, character.id)
    from app.modules import effective_max_hull
    from core.hull import patch_ceiling

    # «Залатать» лечит до потолка: максимум − 5% за каждую поломку (ТЗ)
    cap = patch_ceiling(await effective_max_hull(session, character), ship.malfunctions)
    if ship.current_hull >= cap:
        raise DomainError(
            "hull_full",
            "«Залатать» не поднимет прочность выше — снимите поломки ремкомплектами.",
        )

    delay = int(await stores.get_param(session, "ship.patch_duration_sec", 20))
    expedition.patch_eta = datetime.now(UTC) + timedelta(seconds=delay)
    session.add(
        Timer(
            type="ship_patch",
            character_id=character.id,
            payload={"expedition_id": str(expedition.id)},
            fires_at=expedition.patch_eta,
        )
    )
    from app.quests import track

    await track(session, character, "patch_used")  # ежедневки (ТЗ)
    await session.flush()
    return delay


async def patch_complete(session: AsyncSession, payload: dict[str, Any]) -> None:
    """Таймер ремонта: текущая прочность → максимум (base × (1 − 0.05×травмы)).

    С шансом patch.ambush_chance_pct (ТЗ) ремонт прерывает враг: восстановлено
    лишь 50% от планового объёма и начинается бой.
    """
    import random as _random

    expedition = await session.get(Expedition, uuid.UUID(str(payload["expedition_id"])))
    if expedition is None or expedition.patch_eta is None:
        return
    character = await session.get(Character, expedition.character_id)
    lang = character.lang if character is not None else "ru"
    ship = await get_ship(session, expedition.character_id)
    from core.hull import patch_ceiling

    if character is not None:
        from app.modules import effective_max_hull

        base_cap = await effective_max_hull(session, character)
    else:
        base_cap = max_hull(ship.base_max_hull)
    # потолок: максимум − 5% за поломку (ТЗ)
    cap = patch_ceiling(base_cap, ship.malfunctions)
    expedition.patch_eta = None

    rng = _random.Random()
    ambush_chance = int(await stores.get_param(session, "patch.ambush_chance_pct", 5))
    ambushed = rng.random() * 100 < ambush_chance
    if ambushed:
        planned = cap - ship.current_hull
        ship.current_hull = min(cap, ship.current_hull + max(1, planned // 2))
    else:
        ship.current_hull = cap

    # отдельное «Корабль залатан» не шлём — изменение видно по состоянию (ТЗ)
    text = ""
    battle_started = False
    intro_text = ""
    if ambushed and character is not None:
        from app import reputation as reputation_app
        from app.battles import describe_battle_intro, start_battle

        pool = [
            str(code)
            for code in (
                await session.scalars(
                    sa.select(EnemyTemplate.code).where(
                        EnemyTemplate.status == "published",
                        EnemyTemplate.category.in_(["normal", "dangerous"]),
                    )
                )
            ).all()
        ]
        enemy_code = await reputation_app.pick_enemy_by_reputation(
            session, character, pool, rng
        )
        if enemy_code is not None:
            battle = await start_battle(
                session, character, enemy_code=enemy_code, expedition=expedition
            )
            battle_started = True
            # как при старте боя из события (ТЗ): 1) вступление + картинка,
            # 2) карточка характеристик; «Состояние корабля» не выводим
            enemy_name = str(battle.enemy_snapshot.get("name", "?"))
            text = t("patch_ambush", lang, hull=ship.current_hull) + "\n\n" + t(
                "battle_join", lang, name=enemy_name
            )
            intro_text = await describe_battle_intro(session, battle, lang)
    if character is not None and not battle_started:
        status = await describe_ship_status(session, character)
        text += "\n\n" + status
    outbox_payload: dict[str, Any] | None = None
    if battle_started:
        from app.battles import battle_image_pack

        outbox_payload = {"image_pack": await battle_image_pack(session, battle)}
    await stores.add_outbox(
        session, character_id=expedition.character_id, text=text, payload=outbox_payload
    )
    if intro_text:
        intro_delay = float(await stores.get_param(session, "messages.status_delay_sec", 2))
        await stores.add_outbox(
            session, character_id=expedition.character_id, text=intro_text,
            delay_sec=intro_delay,
        )
    await session.flush()


# --- статус --------------------------------------------------------------------


def _fmt_local_time(iso: str) -> str:
    """HH:MM по местному времени (UTC+3, без DST); исходное — UTC ISO."""
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return iso[:16].replace("T", " ")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(timezone(timedelta(hours=3))).strftime("%H:%M")


def describe_event(
    event: ExpeditionEvent,
    *,
    lang: str = "ru",
    low_max: int = 3,
    high_min: int = 7,
    header: bool = True,
) -> str:
    """Карточка события. header=False — ответ на действие игрока: без повтора
    названия/описания (игрок с событием уже ознакомлен, ждёт исхода — ТЗ)."""
    from app.locale import t

    snap = event.snapshot
    resolution = event.resolution or {}
    # блоки через пустую строку: заголовок / описание / исход с эффектами
    blocks: list[str] = []
    if header:
        label = danger_label(
            int(snap.get("danger_min", 1)), int(snap.get("danger_max", 1)),
            low_max=low_max, high_min=high_min,
        )
        label = t(f"danger_{ {'низкая': 'low', 'средняя': 'medium', 'высокая': 'high'}.get(label, 'medium') }", lang)
        # засада: врага не раскрываем до принятия боя — общий шаблон (ТЗ)
        if event.status == "offered" and not resolution and is_ambush_event(snap):
            blocks = [
                t("ambush_title", lang, danger=label),
                t("ambush_description", lang),
            ]
        else:
            blocks = [
                t("event_title", lang, name=snap.get("name", "?"), danger=label),
                snap.get("description", ""),
            ]
    if resolution.get("peace_pending"):
        # ожидание ответа соперника на «Разойтись мирно» (ТЗ)
        blocks.append(
            "🤝 Предложение мира отправлено. Ожидание ответа соперника…"
        )
    elif resolution.get("wait_pending"):
        ends_at = str((resolution["wait_pending"] or {}).get("ends_at", ""))
        wait_spec = (resolution.get("outcome") or {}).get("wait") or {}
        template_text = str(wait_spec.get("pending_text") or t("wait_pending_default", lang))
        blocks.append("⏳ " + template_text.replace("{time}", _fmt_local_time(ends_at)))
    elif resolution.get("dodge"):
        state = resolution["dodge"] or {}
        left = int(state.get("waves_left", 0))
        if state.get("phase") == "alert":
            blocks.append(f"☄️ ВОЛНА! Жмите «Уклониться»! (осталось волн: {left})")
        else:
            blocks.append(f"☄️ Рой астероидов… Волн осталось: {left}. Ждите сигнал!")
    elif resolution.get("search"):
        state = resolution["search"] or {}
        phase = str(state.get("phase", "idle"))
        left = int(state.get("attempts_left", 0))
        if phase == "searching":
            blocks.append(f"🔍 Идут поиски… (попыток: {left})")
        elif phase == "react":
            blocks.append(f"❗ СИГНАЛ! Успейте взять! (попыток: {left})")
        else:
            blocks.append(f"🪐 Попыток поиска: {left}. Жмите «Искать».")
    elif event.status == "resolved":
        outcome = (event.resolution or {}).get("outcome", {})
        polarity = outcome.get("polarity")
        icon = {"positive": "✅", "neutral": "➖", "negative": "⚠️"}.get(str(polarity), "📖")
        outcome_lines = [
            t("event_outcome", lang, message=outcome.get("message", "")).replace(
                "📖", icon, 1
            )
        ]
        for effect in (event.resolution or {}).get("effects", []):
            outcome_lines.append(f"— {effect}")
        blocks.append("\n".join(outcome_lines))
    return "\n\n".join(block for block in blocks if block)
