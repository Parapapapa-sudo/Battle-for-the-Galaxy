"""Разнообразные PvE-события экспедиции: контейнер, чёрный рынок, глубокая жила,
беженец, корабль-призрак, казино, военный конвой.

Динамические инъекции в arrive_event (как нейтральные события): состав выбора
зависит от случайных предметов/фракций/конфига. Исходы с вероятностью —
через variants у выбора; новые ключи исходов обрабатывает _apply_outcome.
"""
import random
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import characters, stores
from app.models_game import (
    Character,
    Expedition,
    ExpeditionEvent,
    Faction,
    ItemTemplate,
)
from app.neutral_events import _emit, _neutral_factions

_RESOURCES = ("scrap_metal", "ion_gas", "biogel", "microchips", "cobalt_ore",
              "durastal", "energy_crystal")


async def _random_resource(session: AsyncSession, rng: random.Random) -> ItemTemplate:
    items = (
        await session.scalars(
            sa.select(ItemTemplate).where(
                ItemTemplate.category == "resource",
                ItemTemplate.code.in_(_RESOURCES),
            )
        )
    ).all()
    return rng.choice(list(items))


async def _main_faction(session: AsyncSession, rng: random.Random) -> Faction:
    mains = (
        await session.scalars(sa.select(Faction).where(Faction.kind == "main"))
    ).all()
    return rng.choice(list(mains))


# --- 1. Дрейфующий контейнер -------------------------------------------------------


async def offer_container(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> ExpeditionEvent | None:
    factions = await _neutral_factions(session)
    if not factions:
        return None
    owner = rng.choice(factions)
    loot_item = await _random_resource(session, rng)
    loot_qty = rng.randint(8, 18)
    snapshot: dict[str, Any] = {
        "code": "drifting_container",
        "name": "Дрейфующий контейнер",
        "description": (
            "На сканерах — герметичный грузовой контейнер без опознавательных "
            f"меток. Маркировка частично читается: владелец — «{owner.name}». "
            "Взломать пломбы, найти владельца или продать скупщику?"
        ),
        "kind": "interactive",
        "danger_min": 2,
        "danger_max": 4,
        "can_refuse": False,
        "script": {
            "choices": [
                {
                    "key": "1",
                    "text": "Вскрыть контейнер",
                    "variants": [
                        {"chance": 0.7,
                         "message": f"Внутри — {loot_qty}× «{loot_item.name}». Чья-то потеря — ваше приобретение.",
                         "grants": [{"code": loot_item.code, "qty": loot_qty}]},
                        {"chance": 0.3,
                         "message": "Крышка открылась с щелчком — это была ловушка-маяк! "
                         "Взрывная волна бьёт по корпусу.",
                         "hull_damage": rng.randint(12, 20), "polarity": "negative"},
                    ],
                },
                {"key": "2", "text": f"Сдать владельцу «{owner.name}»",
                 "outcome": {
                     "message": f"«{owner.name}» благодарит за честность и вознаграждает вас.",
                     "reputation": {owner.code: 150}, "grants": [{"code": "scrap_metal", "qty": 3}],
                 }},
                {"key": "3", "text": "Продать скупщику",
                 "outcome": {
                     "message": "Скупщик перечёлсывает кванты, не задавая вопросов. "
                     f"«{owner.name}» когда-нибудь узнает, куда пропал груз…",
                     "quant": rng.randint(200, 300), "reputation": {owner.code: -100},
                 }},
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)


# --- 2. Чёрный рынок -----------------------------------------------------------------


async def offer_black_market(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> ExpeditionEvent | None:
    items = (
        await session.scalars(
            sa.select(ItemTemplate).where(
                ItemTemplate.rarity == "epic", ItemTemplate.tradable
            )
        )
    ).all()
    if not items:
        return None
    item = rng.choice(list(items))
    price = rng.randint(400, 700)
    faction = await _main_faction(session, rng)
    snapshot = {
        "code": "black_market",
        "name": "Чёрный рынок",
        "description": (
            f"Шлюпка неизвестного торговца предлагает «{item.name}» за {price} "
            f"квантов — втрое дешевле рынка. Сделка «без чеков»: патрули "
            f"«{faction.name}» не одобряют таких знакомств."
        ),
        "kind": "interactive",
        "danger_min": 3,
        "danger_max": 5,
        "can_refuse": False,
        "script": {
            "choices": [
                {"key": "1", "text": f"Купить за {price} 🪙",
                 "outcome": {
                     "message": "Торговец принимает кванты…",
                     "black_market": {
                         "price": price, "item": item.code, "qty": 1,
                         "scam_chance_pct": 25,
                         "rep_faction": faction.code, "rep_delta": -200,
                     },
                 }},
                {"key": "2", "text": "Отказаться",
                 "outcome": {"message": "Шлюпка молча отстыковывается и уходит в темноту."}},
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)


# --- 3. Глубокая разведка жилы --------------------------------------------------------


async def offer_deep_vein(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> ExpeditionEvent | None:
    item = await _random_resource(session, rng)
    snapshot = {
        "code": "deep_vein",
        "name": "Богатое месторождение",
        "description": (
            f"Сенсоры показывают мощную жилу «{item.name}» в астероиде. "
            "Поверхностных залежей немного, но бур может уйти глубже — "
            "цена вопроса: осколки и удары о корпус."
        ),
        "kind": "interactive",
        "danger_min": 2,
        "danger_max": 5,
        "can_refuse": False,
        "script": {
            "choices": [
                {"key": "1", "text": "Поверхностная добыча",
                 "outcome": {
                     "message": f"Добыто {rng.randint(6, 10)}× «{item.name}» без риска.",
                     "grants": [{"code": item.code, "qty": rng.randint(6, 10)}],
                 }},
                {"key": "2", "text": "Глубокая разведка",
                 "outcome": {
                     "message": "Бур уходит вглубь — осколки бьют по корпусу, "
                     "но жила оказалась богаче, чем казалось.",
                     "hull_damage": rng.randint(12, 18), "polarity": "negative",
                     "grants": [{"code": item.code, "qty": rng.randint(16, 26)}],
                 }},
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)


# --- 4. Проситель убежища --------------------------------------------------------------


_REFUGEE_KINDS = ("grateful", "pirate", "thanks")
_REFUGEE_WEIGHTS = (40, 30, 30)


async def offer_refugee(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> ExpeditionEvent | None:
    kind = rng.choices(_REFUGEE_KINDS, weights=_REFUGEE_WEIGHTS, k=1)[0]
    snapshot = {
        "code": "refugee",
        "name": "Проситель убежища",
        "description": (
            "Одинокая спасательная капсула: внутри измученный пассажир просит "
            "подвезти его до ближайшего сектора. Он не говорит, кто он и от кого бежит."
        ),
        "kind": "interactive",
        "danger_min": 1,
        "danger_max": 3,
        "can_refuse": False,
        "script": {
            "choices": [
                {"key": "1", "text": "Взять на борт",
                 "outcome": {
                     "message": "Незнакомец устраивается в трюме и благодарит шёпотом.",
                     "refugee_pickup": {"kind": kind, "in_events": 2},
                 }},
                {"key": "2", "text": "Отказать",
                 "outcome": {"message": "Капсула остаётся дрейфовать — таков закон космоса."}},
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)


async def refugee_due(expedition: Expedition) -> bool:
    ref = (expedition.state or {}).get("refugee")
    if not isinstance(ref, dict):
        return False
    return expedition.queue_pos >= int(ref.get("due_pos", 10**9))


async def offer_refugee_resolve(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> ExpeditionEvent | None:
    from app.neutral_events import _faction_enemy_pool

    ref = (expedition.state or {}).get("refugee") or {}
    kind = str(ref.get("kind", "thanks"))
    factions = await _neutral_factions(session)
    faction = rng.choice(factions) if factions else None
    fname = faction.name if faction else "неизвестной фракции"
    if kind == "grateful":
        snapshot: dict[str, Any] = {
            "code": "refugee_resolve",
            "name": "Благодарные родственники",
            "description": (
                f"К вам выходит эскадра «{fname}» — беженец оказался наследником "
                "влиятельного рода. Родственники щедро вознаграждают спасителя."
            ),
            "kind": "interactive",
            "danger_min": 1,
            "danger_max": 2,
            "can_refuse": False,
            "script": {"choices": [{
                "key": "1",
                "text": "Принять награду",
                "outcome": {
                    "message": "Семья спасённого не скупится.",
                    "quant": rng.randint(250, 400),
                    "reputation": {faction.code: 200} if faction else {},
                },
            }]},
        }
    elif kind == "pirate":
        codes, weights = ([], []) if faction is None else await _faction_enemy_pool(
            session, faction
        )
        choices: list[dict[str, Any]] = [
            {"key": "2", "text": "Укрыть беглеца",
             "outcome": {
                 "message": "Вы отворачиваете сканеры. Беглец оставляет вам "
                 "координаты своего тайника — и исчезает.",
                 "quant": rng.randint(300, 450),
             }},
        ]
        if codes:
            choices.insert(0, {
                "key": "1", "text": "Выдать охотникам",
                "outcome": {
                    "message": f"«{fname}» забирают беглеца. Награда — честная.",
                    "reputation": {faction.code: 150} if faction else {},
                    "quant": rng.randint(100, 150),
                    "battle": {"enemies": codes, "weights": weights},
                },
            })
        snapshot = {
            "code": "refugee_resolve",
            "name": "Правда о беженце",
            "description": (
                f"Эскорт «{fname}» догоняет вас: ваш пассажир — сбежавший пират, "
                "за его голову назначена награда. Охотники требуют выдать беглеца."
            ),
            "kind": "interactive",
            "danger_min": 4,
            "danger_max": 7,
            "can_refuse": False,
            "script": {"choices": choices},
        }
    else:
        snapshot = {
            "code": "refugee_resolve",
            "name": "Тихая благодарность",
            "description": (
                "Перед самой высадкой пассажир молча протягивает вам "
                "немного квантов — всё, что у него осталось."
            ),
            "kind": "interactive",
            "danger_min": 1,
            "danger_max": 1,
            "can_refuse": False,
            "script": {"choices": [{
                "key": "1",
                "text": "Попрощаться",
                "outcome": {"message": "Капсула уходит к маяку пристанища.", "quant": rng.randint(50, 100)},
            }]},
        }
    event = await _emit(session, character, expedition, snapshot)
    if event is not None:
        expedition.state["refugee"] = None  # сюжетная ветка сыграна
        await session.flush()
    return event


# --- 5. Корабль-призрак ----------------------------------------------------------------


async def offer_ghost_ship(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> ExpeditionEvent | None:
    loot = await _random_resource(session, rng)
    loot_qty = rng.randint(10, 16)
    extra = rng.randint(4, 8)
    snapshot = {
        "code": "ghost_ship",
        "name": "Корабль-призрак",
        "description": (
            "Дрейфующий корабль без признаков жизни: огни погашены, трап открыт. "
            "Грузовой отсек не заперт — но старые корабли держат не только груз."
        ),
        "kind": "interactive",
        "danger_min": 5,
        "danger_max": 8,
        "can_refuse": False,
        "script": {
            "choices": [
                {"key": "1", "text": "Зайти в трюм",
                 "variants": [
                     {"chance": 0.55,
                      "message": f"В трюме целыми лежат {loot_qty}× «{loot.name}».",
                      "grants": [{"code": loot.code, "qty": loot_qty}]},
                     {"chance": 0.25,
                      "message": f"Вы забираете {loot_qty}× «{loot.name}», но по возвращении "
                      "инженер докладывает о странной поломке — будто кто-то дрался "
                      "за штурвал.",
                      "grants": [{"code": loot.code, "qty": loot_qty}],
                      "malfunction": 1, "polarity": "negative"},
                     {"chance": 0.20,
                      "message": f"Груз ваш ({loot_qty}× «{loot.name}» и {extra}× припасов), "
                      "но холод бездны будто просачивается в костный мозг. Удача "
                      "покидает вас — на время.",
                      "grants": [{"code": loot.code, "qty": loot_qty + extra}],
                      "luck_curse": {"delta": -5, "duration_sec": 3600}, "polarity": "negative"},
                 ]},
                {"key": "2", "text": "Уйти",
                 "outcome": {"message": "Вы оставляете мёртвый корабль дрейфовать."}},
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)


# --- 6. Станция-казино -------------------------------------------------------------------


async def offer_casino(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> ExpeditionEvent | None:
    stake = int(await stores.get_param(session, "casino.stake_quant", 100))
    snapshot = {
        "code": "casino_luck",
        "name": "Станция «Удача»",
        "description": (
            f"Легендарная летающая станция-казино приглашает на борт. Автомат "
            f"древних принимает ставки ровно {stake} квантов: либо удвоение, "
            "либо ничего. Говорят, машина чувствует удачливых."
        ),
        "kind": "interactive",
        "danger_min": 1,
        "danger_max": 2,
        "can_refuse": False,
        "script": {
            "choices": [
                {"key": "1", "text": f"Ставка {stake} 🪙",
                 "outcome": {"message": "Барабаны древнего автомата крутятся…",
                             "casino": {"stake": stake}}},
                {"key": "2", "text": "Уйти",
                 "outcome": {"message": "Станция медленно растворяется в темноте."}},
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)


# --- 7. Конвой снабжения (цикл войны) ------------------------------------------------------


async def offer_convoy(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
    war: Any,
) -> ExpeditionEvent | None:
    from app import war as war_app

    side = war_app.side_of(war, character.faction_id)
    if side is None:
        return None
    faction = await session.get(Faction, character.faction_id)
    fname = faction.name if faction else "вашей фракции"
    snapshot = {
        "code": "war_convoy",
        "name": "Конвой снабжения",
        "description": (
            f"Транспортный конвой «{fname}» ищет эскорт через опасный сектор. "
            "Сопровождение — дело долгое, но оплачивается и идёт в зачёт войны."
        ),
        "kind": "interactive",
        "danger_min": 3,
        "danger_max": 6,
        "can_refuse": False,
        "script": {
            "choices": [
                {"key": "1", "text": "Согласиться эскортировать",
                 "outcome": {
                     "message": "Вы встаёте в охранение конвоя. Путь займёт время.",
                     "wait": {"duration_sec": 600, "quant": [250, 400], "war_convoy": True},
                 }},
                {"key": "2", "text": "Отказаться",
                 "outcome": {"message": "Конвой уходит без эскорта. Командир кивком прощается."}},
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)


# --- 8. Сброс груза (спасение от перегруза) ------------------------------------------


async def offer_jettison(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> ExpeditionEvent | None:
    """Перегруз: часть груза придётся сбросить. Выбирайте, чем жертвуете."""
    _, rows = await characters.list_inventory(session, character.id)
    candidates = [r for r in rows if r.code != "module_core" and int(r.qty) > 0]
    if not candidates:
        return None
    victim = rng.choice(candidates)
    qty = min(int(victim.qty), rng.randint(3, 8))
    snapshot = {
        "code": "jettison_cargo",
        "name": "Перегруз корпуса",
        "description": (
            "Тревога конструкции: перегруз по корпусу! Сбросьте часть груза в вакуум, "
            f"иначе рискуете поломкой. Сканер предлагает избавиться от "
            f"{qty}× «{victim.name}»."
        ),
        "kind": "interactive",
        "danger_min": 2,
        "danger_max": 4,
        "can_refuse": False,
        "script": {
            "choices": [
                {"key": "1", "text": f"Сбросить {qty}× «{victim.name}»",
                 "outcome": {
                     "message": "Груз уходит в чёрную пустоту. Корпус вздыхает с облегчением.",
                     "jettison": {"code": victim.code, "qty": qty},
                 }},
                {"key": "2", "text": "Рискнуть и лететь дальше",
                 "variants": [
                     {"chance": 0.5,
                      "message": "Перегруз выдержал — в этот раз повезло.",
                      "polarity": "neutral"},
                     {"chance": 0.5,
                      "message": "Швы не выдержали: поломка конструкции!",
                      "malfunction": 1, "polarity": "negative"},
                 ]},
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)


# --- 9. Радужная туманность (удача или кванты) ----------------------------------------


async def offer_prism_nebula(
    session: AsyncSession,
    character: Character,
    expedition: Expedition,
    rng: random.Random,
) -> ExpeditionEvent | None:
    snapshot = {
        "code": "prism_nebula",
        "name": "Призматическая туманность",
        "description": (
            "Редчайшая туманность преломляет свет в спектре удачи. Капитаны спорят: "
            "пролетать её для везения или собирать ионизированную пыль для продажи?"
        ),
        "kind": "interactive",
        "danger_min": 1,
        "danger_max": 3,
        "can_refuse": False,
        "script": {
            "choices": [
                {"key": "1", "text": "Пролететь сквозь туманность",
                 "variants": [
                     {"chance": 0.6,
                      "message": "Туманность омывает корабль — вы чувствуете, как фортуна улыбается.",
                      "luck_aura": {"delta": 2, "duration_sec": 7200}},
                     {"chance": 0.4,
                      "message": "Разряд статики бьёт по системам — удача отвернулась.",
                      "luck_curse": {"delta": -2, "duration_sec": 3600}, "polarity": "negative"},
                 ]},
                {"key": "2", "text": "Собрать ионизированную пыль",
                 "outcome": {
                     "message": "Фильтры забиты светящейся пылью — торговцы дадут за неё кванты.",
                     "quant": rng.randint(120, 220),
                     "grants": [{"code": "ion_gas", "qty": rng.randint(3, 6)}],
                 }},
            ]
        },
    }
    return await _emit(session, character, expedition, snapshot)
