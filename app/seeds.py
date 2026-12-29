"""Стартовый контент MVP (фракции, шаблоны кораблей, предметы).

ВНИМАНИЕ: числовые значения и состав — ЗАГЛУШКИ для разработки, требуют
согласования (docs/04-decisions.md, ТЗ «Минимальный состав контента MVP»).
Сиды идемпотентны (по code), можно запускать повторно.
"""
import asyncio
from typing import Any

import sqlalchemy as sa
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import session_factory
from app.models_game import (
    EnemyAbility,
    EnemyTemplate,
    EventTable,
    EventTableEntry,
    EventTemplate,
    Faction,
    ItemTemplate,
    LootEntry,
    LootTable,
    ModuleTemplate,
    QuestTemplate,
    RecipeTemplate,
    ShipTemplate,
    ShopOffer,
)

log = structlog.get_logger(__name__)

# --- Заглушки предметов -------------------------------------------------------
ITEMS: list[dict[str, Any]] = [
    dict(
        code="scrap_metal",
        name="Металлолом",
        description="Рассыпчатый металл на переплавку. Основа крафта.",
        category="resource",
        rarity="common",
        stack_limit=100,
        losable_on_defeat=True,
    ),
    dict(
        code="trinium_ore",
        name="Триниевая руда",
        description="Исключительно редкий ресурс. Основа для создания наиболее ценных предметов и оборудования.",
        category="resource",
        rarity="legendary",
        stack_limit=20,
        losable_on_defeat=False,
        drop_weight=1,
    ),
    dict(
        code="black_box",
        name="Чёрный ящик",
        description="Запечатанный контейнер неизвестного содержимого. Вскрывается бесплатно "
        "в пятницу; нераспакованный можно продать на аукционе.",
        category="special",
        rarity="rare",
        stack_limit=3,
    ),
    dict(
        code="trade_rations",
        name="Рационы экипажа",
        description="Сухпаёк гражданского флота. Всегда в цене у нейтральных станций.",
        category="trade",
        rarity="common",
        stack_limit=50,
    ),
    dict(
        code="trade_ingot",
        name="Дюрастальная болванка",
        description="Стандартизированная заготовка для верфей. Ходовой товар.",
        category="trade",
        rarity="rare",
        stack_limit=50,
    ),
    dict(
        code="trade_cell",
        name="Энергоячейка",
        description="Сертифицированный накопитель энергии. Покупают станции и конвои.",
        category="trade",
        rarity="rare",
        stack_limit=50,
    ),
    dict(
        code="heat_decoys",
        name="Тепловые ловушки",
        description="Сбрасываемые ловушки-имитаторы: дают кораблю шанс сорвать перехват "
        "и уйти с курса. Расходуется при уклонении.",
        category="consumable",
        rarity="rare",
        stack_limit=5,
    ),
    dict(
        code="repair_kit",
        name="Ремкомплект",
        description="Устраняет поломку и возвращает максимальную прочность (ТЗ).",
        category="repair_kit",
        rarity="common",
        stack_limit=5,
        sellable=True,
        tradable=True,
        losable_on_defeat=False,
    ),
    dict(
        code="nano_patch",
        name="Нано-боты (малые)",
        description="Боевой расходник: восстанавливает 15% максимальной прочности + 15.",
        category="consumable",
        rarity="common",
        stack_limit=50,
        sellable=True,
        tradable=True,
        losable_on_defeat=True,
        params={"heal_pct": 15, "heal": 15},
    ),
    dict(
        code="nano_bots_medium",
        name="Нано-боты (средние)",
        description="Боевой расходник: восстанавливает 25% максимальной прочности + 25.",
        category="consumable",
        rarity="common",
        stack_limit=50,
        sellable=True,
        tradable=True,
        losable_on_defeat=True,
        params={"heal_pct": 25, "heal": 25},
    ),
    dict(
        code="nano_bots_large",
        name="Нано-боты (большие)",
        description="Боевой расходник: восстанавливает 35% максимальной прочности + 35.",
        category="consumable",
        rarity="common",
        stack_limit=50,
        sellable=True,
        tradable=True,
        losable_on_defeat=True,
        params={"heal_pct": 35, "heal": 35},
    ),
    # --- боевые расходники атакующего типа (ТЗ заказчика) ---
    dict(
        code="corrosion_grenade",
        name="Коррозионная граната",
        description=(
            "Боевой расходник: разбрызгивает едкий нанитовый туман — противник "
            "получает урон в начале каждого вашего хода (3 хода)."
        ),
        category="consumable",
        rarity="common",
        stack_limit=20,
        sellable=True,
        tradable=True,
        losable_on_defeat=True,
        params={"dot_damage": 6, "dot_turns": 3},
    ),
    dict(
        code="crit_stim",
        name="Крит-стимулятор",
        description="Боевой расходник: следующий ваш удар получает +40% к шансу крита.",
        category="consumable",
        rarity="common",
        stack_limit=20,
        sellable=True,
        tradable=True,
        losable_on_defeat=True,
        params={"next_crit_pct": 40},
    ),
    dict(
        code="finisher_harpoon",
        name="Гарпун добивания",
        description=(
            "Боевой расходник: наносит урон, равный 20% от недостающей прочности "
            "противника — чем ближе враг к гибели, тем больнее."
        ),
        category="consumable",
        rarity="rare",
        stack_limit=20,
        sellable=True,
        tradable=True,
        losable_on_defeat=True,
        params={"missing_hull_pct": 20},
    ),
    # --- материалы крафта (ТЗ заказчика): металлы/руды/кристаллы/компоненты ---
    dict(code="durastal", name="Дюрасталь", category="resource", rarity="rare",
         description="Прочный металлический сплав для качественного корабельного оборудования.",
         stack_limit=50, losable_on_defeat=True, drop_weight=15, drop_qty_min=1, drop_qty_max=2,
         battle_drop_weight=8),
    dict(code="titanostal", name="Титаносталь", category="resource", rarity="epic",
         description="Высокотехнологичный сплав: прочность и устойчивость к экстремальным нагрузкам.",
         stack_limit=50, losable_on_defeat=True, drop_weight=5, battle_drop_weight=3),
    dict(code="null_metal", name="Нуль-металл", category="resource", rarity="legendary",
         description="Чрезвычайно редкий материал неизвестного происхождения с необычными физическими свойствами.",
         stack_limit=20, losable_on_defeat=True, drop_weight=1),
    dict(code="cobalt_ore", name="Кобальтовая руда", category="resource", rarity="rare",
         description="Ценная руда для производства электроники и корабельных систем.",
         stack_limit=50, losable_on_defeat=True, drop_weight=12, drop_qty_min=1, drop_qty_max=2,
         battle_drop_weight=6),
    dict(code="osmium_ore", name="Осмиевая руда", category="resource", rarity="epic",
         description="Очень плотная и редкая руда для высокопрочных компонентов и сложных механизмов.",
         stack_limit=50, losable_on_defeat=True, drop_weight=4, battle_drop_weight=2),
    dict(code="energy_crystal", name="Энергокристалл", category="resource", rarity="rare",
         description="Источник энергии для оборудования и расходников.",
         stack_limit=50, losable_on_defeat=True, drop_weight=10),
    dict(code="psi_crystal", name="Пси-кристалл", category="resource", rarity="epic",
         description="Редкий минерал для создания необычных модулей и усилений.",
         stack_limit=20, losable_on_defeat=True, drop_weight=4),
    dict(code="ion_gas", name="Ионный газ", category="resource", rarity="common",
         description="Используется в производстве топлива и энергетических компонентов.",
         stack_limit=50, losable_on_defeat=True, drop_weight=10, drop_qty_min=1, drop_qty_max=2),
    dict(code="plasma_concentrate", name="Плазменный концентрат", category="resource", rarity="epic",
         description="Материал для высокотехнологичных модулей и оружия.",
         stack_limit=20, losable_on_defeat=True, drop_weight=3),
    dict(code="xeno_mass", name="Ксеномасса", category="resource", rarity="rare",
         description="Органический материал инопланетного происхождения.",
         stack_limit=20, losable_on_defeat=True, drop_weight=3),
    dict(code="biogel", name="Биогель", category="resource", rarity="common",
         description="Используется в медицинских расходниках и средствах восстановления.",
         stack_limit=50, losable_on_defeat=True, drop_weight=8, drop_qty_min=1, drop_qty_max=2),
    dict(code="microchips", name="Микросхемы", category="component", rarity="common",
         description="Базовый компонент для создания оборудования и электроники.",
         stack_limit=50, losable_on_defeat=True),
    dict(code="relic_shard", name="Часть древней реликвии", category="special", rarity="rare",
         description="Осколки загадочной формы. Неизвестно, представляют ли они какую-то "
                     "ценность. Возможно, стоит спросить о них у торговцев нейтральных фракций?",
         stack_limit=20, losable_on_defeat=False, drop_weight=4, battle_drop_weight=3),
    # предмет прокачки модулей: падает с PvE-противников вместо опыта (ТЗ заказчика)
    dict(code="module_core", name="Модульное ядро", category="component", rarity="rare",
         description="Сжатое поле нанитов: базовый компонент улучшения модулей. "
                     "Добывается с поверженных противников.",
         stack_limit=100, losable_on_defeat=True),
    dict(code="quantum_processor", name="Квантовый процессор", category="component", rarity="rare",
         description="Редкий компонент для сложных корабельных модулей.",
         stack_limit=20, losable_on_defeat=True),
    # военные припасы фронта (0100): сдача на войне фракций, торгуются на аукционе
    dict(code="war_ration", name="Пищевой концентрат", category="supply", rarity="common",
         description="Запечатанный пищевой набор для экипажа на долгом патрулировании. "
                     "Припас фронта — сдаётся в разделе «Война» и продаётся на аукционе.",
         stack_limit=50, losable_on_defeat=True),
    dict(code="war_ammo", name="Кассета боезапаса", category="supply", rarity="common",
         description="Блок боеприпасов для корабельных орудий и турелей ПВО. "
                     "Припас фронта — сдаётся в разделе «Война» и продаётся на аукционе.",
         stack_limit=50, losable_on_defeat=True),
    dict(code="war_fuel", name="Топливная кассета", category="supply", rarity="common",
         description="Герметичный картридж реактивного топлива для флотской техники. "
                     "Припас фронта — сдаётся в разделе «Война» и продаётся на аукционе.",
         stack_limit=50, losable_on_defeat=True),
]

# --- Фракции (лор заказчика, v1; абзацы через пустую строку) --------------------
FACTIONS: list[dict[str, Any]] = [
    dict(
        code="azimuth",
        name="Вольная Лига",
        description=(
            "Свобода и торговля.\n\n"
            "Идеология: каждый мир принадлежит самому себе. Союз независимых планет, "
            "корпораций, торговых домов и наёмных армий — единого правителя нет, "
            "решения принимает совет влиятельных миров. Лига не желает подчиняться "
            "империям и держит под контролем торговые маршруты, чтобы сохранить "
            "экономическую и политическую независимость.\n\n"
            "Особенность: богатая экономика, технологии, дипломатия, наёмники, "
            "гибкие военные стратегии.\n\n"
            "Бонус фракции: скидка на торговую комиссию."
        ),
        bonuses={"trade_fee_discount_pct": 5},
        start_ship="azimuth_probe",
        start_module="aim_computer",
    ),
    dict(
        code="helion",
        name="Астрийский Конкордат",
        description=(
            "Порядок и экспансия.\n\n"
            "Идеология: единство через силу. Крупнейшая централизованная цивилизация, "
            "объединяющая множество планет под единым правительством: мощнейший флот, "
            "развитая промышленность, строгая военная иерархия. Конкордат считает, "
            "что галактика погружается в хаос из-за бесконечных войн, и стремится "
            "объединить все миры под единым законом — даже завоеванием.\n\n"
            "Особенность: мощные линейные корабли, дисциплинированная армия, развитая "
            "экономика.\n\n"
            "Бонус фракции: прочность корпуса."
        ),
        bonuses={"hull_bonus_pct": 5},
        start_ship="helion_interceptor",
        start_module="overclock_core",
    ),
    dict(
        code="cinder",
        name="Пепельный Предел",
        description=(
            "Выживание и сила.\n\n"
            "Идеология: выживает тот, кто способен защитить своё. Объединение "
            "пиратских кланов, изгнанников, шахтёрских колоний, контрабандистов и "
            "военных диктатур: единой культуры нет — их объединяет стремление выжить "
            "и не позволить другим диктовать условия. Их миры когда-то были "
            "брошенными колониями; теперь они добывают ресурсы и захватывают чужие "
            "корабли, чтобы не зависеть от чужой милости.\n\n"
            "Особенность: непредсказуемая тактика, абордажи, диверсии, быстрые "
            "корабли, переделанные из гражданских.\n\n"
            "Бонус фракции: добыча."
        ),
        bonuses={"loot_bonus_pct": 5},
        start_ship="cinder_raider",
        start_module="raider_coil",
    ),
    dict(
        code="lumen",
        name="Синод Эонов",
        description=(
            "Знания и эволюция.\n\n"
            "Идеология: развитие превыше всего. Древняя цивилизация множества видов, "
            "объединённых общей научной и философской системой: технологии, "
            "недоступные остальным, но точечные операции вместо масштабных войн. "
            "Синод убеждён, что галактика стоит на пороге глобальной катастрофы, и "
            "ищет древние артефакты, будучи готовым пожертвовать отдельными "
            "планетами ради будущего всей галактики.\n\n"
            "Особенность: передовые технологии, энергетическое оружие, "
            "автоматизированные флоты, мощные исследовательские возможности.\n\n"
            "Бонус фракции: опыт."
        ),
        bonuses={"xp_bonus_pct": 5},
        start_ship="lumen_pilgrim",
        start_module="lumen_amplifier",
    ),
]


# --- Нейтральные фракции (ТЗ): игроки вступать не могут, репутация/торговля ---
NEUTRAL_FACTIONS: list[dict[str, Any]] = [
    {
        "code": "pirates",
        "name": "Пираты",
        # товары торговца: чем реже товар, тем выше требуемая репутация (ТЗ)
        "trader_offers": [
            {"code": "nano_patch", "qty": 3, "price": 150, "min_rep": 0},
            {"code": "repair_kit", "qty": 2, "price": 300, "min_rep": 10000},
            {"code": "trinium_ore", "qty": 5, "price": 2000, "min_rep": 50000},
        ],
    },
    {"code": "helios", "name": "Гелиос"},
    {"code": "dark_cartel", "name": "Тёмный картель"},
    {"code": "veil_keepers", "name": "Хранители завесы"},
    {"code": "red_syndicate", "name": "Красный синдикат"},
]


# --- Заглушки цепочки обучения (ТЗ: первое сюжетное задание обязательно) ---
QUESTS: list[dict[str, Any]] = [
    dict(
        code="tutorial_1",
        name="Первый вылет",
        description="Отправьтесь в экспедицию: нажмите «Экспедиция», затем «Исследовать».",
        kind="tutorial",
        chain_order=1,
        objectives=[{"type": "expedition_start", "count": 1}],
        rewards={"quant": 200, "xp": 10},
    ),
    dict(
        code="tutorial_2",
        name="Среди звёзд",
        description="Разберитесь с событиями экспедиции: выбирайте варианты на кнопках, «Исследовать» — двигаться дальше.",
        kind="tutorial",
        chain_order=2,
        objectives=[{"type": "event_resolved", "count": 2}],
        rewards={"items": [{"code": "nano_patch", "qty": 2}], "xp": 15},
    ),
    dict(
        code="tutorial_3",
        name="Первый контакт",
        description="Победите в пошаговом бою: кнопка «Атака», при необходимости — «Отступить».",
        kind="tutorial",
        chain_order=3,
        objectives=[{"type": "battle_won", "count": 1}],
        rewards={"quant": 300, "xp": 25},
    ),
    dict(
        code="story_1",
        name="Своя орбита",
        description="Создайте предмет в космопорту: Мастерская → «Крафт».",
        kind="story",
        chain_order=4,
        objectives=[{"type": "crafted", "count": 1}],
        rewards={"quant": 500, "xp": 40},
    ),
]


# --- Заглушки магазина (подписки 7/30 — ТЗ; цены-заглушки) ---
SHOP_OFFERS: list[dict[str, Any]] = [
    # подписки за Эоны (ТЗ): 7 дней — 50, 30 дней — 200 (скидка ~7% к помесячной)
    dict(code="sub_7", kind="subscription", price_eon=50, payload={"kind": "sub_7"}),
    dict(code="sub_30", kind="subscription", price_eon=200, payload={"kind": "sub_30"}),
    # набор снабжения за Эоны (ТЗ): ремкомплекты ×10 + нано-боты (большие) ×10
    dict(code="pack_supplies", kind="items", price_eon=50,
         payload={"title": "Набор снабжения",
                  "items": [{"code": "repair_kit", "qty": 10},
                            {"code": "nano_bots_large", "qty": 10}]}),
    # улучшения за Эоны (ТЗ): +5 слотов инвентаря; цена растёт с каждой покупкой
    dict(code="upgrade_inv_5", kind="upgrade", price_eon=35,
         payload={"inventory_slots": 5, "price_step": 15}),
    # фикс-паки Эонов остаются для бота; в мини-аппе — страница произвольной суммы
    dict(code="eon_pack_100", kind="pack", price_eon=0, price_rub=100, payload={"eons": 100}),
    dict(code="eon_pack_500", kind="pack", price_eon=0, price_rub=500, payload={"eons": 500}),
    dict(code="eon_pack_1000", kind="pack", price_eon=0, price_rub=1000, payload={"eons": 1000}),
    # наборы и титулы-патроны (0085)
    dict(code="pack_research", kind="items", price_eon=25,
         payload={"title": "Удача исследователя",
                  "items": [{"code": "nano_patch", "qty": 10},
                            {"code": "nano_bots_medium", "qty": 10},
                            {"code": "nano_bots_large", "qty": 10}]}),
    dict(code="pack_front", kind="items", price_eon=35,
         payload={"title": "Снабжение фронта",
                  "items": [{"code": "scrap_metal", "qty": 100}, {"code": "biogel", "qty": 20}]}),
    dict(code="title_patron_boss", kind="title", price_eon=60, payload={"title_code": "patron_orbits"}),
    dict(code="title_patron_luck", kind="title", price_eon=80, payload={"title_code": "patron_shadow"}),
    dict(code="title_patron_void", kind="title", price_eon=80, payload={"title_code": "patron_heir"}),
    dict(code="title_patron_legend", kind="title", price_eon=100, payload={"title_code": "patron_devourer"}),
    dict(code="title_patron_voidlord", kind="title", price_eon=120, payload={"title_code": "patron_voidlord"}),
    dict(code="title_patron_waravatar", kind="title", price_eon=150, payload={"title_code": "patron_waravatar"}),
]


# --- Фракционные квесты-предложения в экспедиции (1%, только нейтральные) ---
# Каждая нейтральная фракция просит победить несколько кораблей ДРУГОЙ
# нейтральной фракции (objectives.battle_won + фильтр faction).
FACTION_QUESTS: list[dict[str, Any]] = [
    dict(
        code="faction_quest_pirates",
        faction="pirates",
        name="Счёт с Гелиосом",
        description="Пираты платят за головы карателей: победите 3 корабля Гелиоса.",
        objectives=[{"type": "battle_won", "count": 3, "faction": "helios"}],
        rewards={"quant": 300, "xp": 30, "reputation": {"pirates": 500}},
    ),
    dict(
        code="faction_quest_helios",
        faction="helios",
        name="Испытание Гелиоса",
        description="Гелиос проверяет новичков делом: победите 3 пиратских корабля.",
        objectives=[{"type": "battle_won", "count": 3, "faction": "pirates"}],
        rewards={"quant": 300, "xp": 30, "reputation": {"helios": 500}},
    ),
    dict(
        code="faction_quest_dark_cartel",
        faction="dark_cartel",
        name="Услуга Тёмного картеля",
        description="Картель ценит деловых: победите 3 корабля Хранителей завесы.",
        objectives=[{"type": "battle_won", "count": 3, "faction": "veil_keepers"}],
        rewards={"quant": 300, "xp": 30, "reputation": {"dark_cartel": 500}},
    ),
    dict(
        code="faction_quest_veil_keepers",
        faction="veil_keepers",
        name="Служба Хранителей завесы",
        description="Хранители просит зачистить следы: победите 3 корабля Красного синдиката.",
        objectives=[{"type": "battle_won", "count": 3, "faction": "red_syndicate"}],
        rewards={"quant": 300, "xp": 30, "reputation": {"veil_keepers": 500}},
    ),
    dict(
        code="faction_quest_red_syndicate",
        faction="red_syndicate",
        name="Контракт Красного синдиката",
        description="Синдикат платит за результат: победите 3 корабля Тёмного картеля.",
        objectives=[{"type": "battle_won", "count": 3, "faction": "dark_cartel"}],
        rewards={"quant": 300, "xp": 30, "reputation": {"red_syndicate": 500}},
    ),
]

# --- Заглушки рецептов крафта ---


RECIPES: list[dict[str, Any]] = [
    # военные припасы фронта (0100): сдача на новой войне фракций
    dict(
        code="craft_war_ration",
        name="Пищевой концентрат",
        result_item_code="war_ration",
        result_qty=1,
        materials=[{"code": "scrap_metal", "qty": 6}, {"code": "ion_gas", "qty": 2}],
        duration_sec=600,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_war_ammo",
        name="Кассета боезапаса",
        result_item_code="war_ammo",
        result_qty=1,
        materials=[{"code": "scrap_metal", "qty": 5}, {"code": "microchips", "qty": 2}],
        duration_sec=900,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_war_fuel",
        name="Топливная кассета",
        result_item_code="war_fuel",
        result_qty=1,
        materials=[{"code": "scrap_metal", "qty": 4}, {"code": "ion_gas", "qty": 4}],
        duration_sec=600,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_nano_patch",
        name="Нано-боты (малые)",
        result_item_code="nano_patch",
        result_qty=1,
        materials=[{"code": "scrap_metal", "qty": 3}],
        duration_sec=45,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_nano_bots_medium",
        name="Нано-боты (средние)",
        result_item_code="nano_bots_medium",
        result_qty=1,
        # +1 малый бот как компонент (ТЗ заказчика)
        materials=[{"code": "scrap_metal", "qty": 2}, {"code": "biogel", "qty": 1},
                   {"code": "nano_patch", "qty": 1}],
        duration_sec=90,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_nano_bots_large",
        name="Нано-боты (большие)",
        result_item_code="nano_bots_large",
        result_qty=1,
        # +1 средний бот как компонент (ТЗ заказчика)
        materials=[{"code": "scrap_metal", "qty": 3}, {"code": "biogel", "qty": 2},
                   {"code": "energy_crystal", "qty": 1},
                   {"code": "nano_bots_medium", "qty": 1}],
        duration_sec=180,
        cancel_return_pct=50,
    ),
    # боевые расходники атакующего типа (ТЗ заказчика)
    dict(
        code="craft_corrosion_grenade",
        name="Коррозионная граната",
        result_item_code="corrosion_grenade",
        result_qty=3,
        materials=[{"code": "scrap_metal", "qty": 4}, {"code": "biogel", "qty": 2}],
        duration_sec=60,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_crit_stim",
        name="Крит-стимулятор",
        result_item_code="crit_stim",
        result_qty=3,
        materials=[{"code": "microchips", "qty": 1}, {"code": "energy_crystal", "qty": 1}],
        duration_sec=60,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_finisher_harpoon",
        name="Гарпун добивания",
        result_item_code="finisher_harpoon",
        result_qty=2,
        materials=[{"code": "scrap_metal", "qty": 3}, {"code": "durastal", "qty": 1}],
        duration_sec=90,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_heat_decoys",
        name="Тепловые ловушки",
        result_item_code="heat_decoys",
        result_qty=1,
        materials=[{"code": "ion_gas", "qty": 5}, {"code": "microchips", "qty": 3},
                   {"code": "energy_crystal", "qty": 2}],
        duration_sec=1200,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_repair_kit",
        name="Ремкомплект",
        result_item_code="repair_kit",
        result_qty=1,
        # дюрасталь (редкий) — ремкомплект не крафтится из одного лома (ТЗ);
        # один комплект чинит НЕСКОЛЬКО поломок: поломки — дилемма «чиниться
        # или качать корабль», а не рутина (дизайн заказчика, 0079)
        materials=[{"code": "scrap_metal", "qty": 10}, {"code": "durastal", "qty": 2}],
        duration_sec=90,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_trade_rations",
        name="Сборка рационов",
        result_item_code="trade_rations",
        result_qty=1,
        materials=[{"code": "scrap_metal", "qty": 8}, {"code": "ion_gas", "qty": 2}],
        duration_sec=600,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_trade_ingot",
        name="Отливка болванки",
        result_item_code="trade_ingot",
        result_qty=1,
        materials=[{"code": "scrap_metal", "qty": 5}, {"code": "durastal", "qty": 3}],
        duration_sec=1800,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_trade_cell",
        name="Сборка энергоячейки",
        result_item_code="trade_cell",
        result_qty=1,
        materials=[{"code": "energy_crystal", "qty": 3}, {"code": "microchips", "qty": 2}],
        duration_sec=3600,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_microchips",
        name="Микросхемы",
        result_item_code="microchips",
        result_qty=1,
        materials=[{"code": "cobalt_ore", "qty": 2}, {"code": "energy_crystal", "qty": 1}],
        duration_sec=120,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_quantum_processor",
        name="Квантовый процессор",
        result_item_code="quantum_processor",
        result_qty=1,
        materials=[
            {"code": "microchips", "qty": 3},
            {"code": "psi_crystal", "qty": 1},
            {"code": "osmium_ore", "qty": 1},
        ],
        duration_sec=300,
        cancel_return_pct=50,
    ),
    # --- модули (крафт за время; результат — модуль в оснащение, ТЗ) ---
    dict(
        code="craft_sniper_complex",
        name="Прицельный комплекс",
        result_item_code="sniper_complex",
        result_module_code="sniper_complex",
        result_qty=1,
        materials=[{"code": "microchips", "qty": 3}, {"code": "energy_crystal", "qty": 2},
                   {"code": "durastal", "qty": 2}],
        duration_sec=600,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_overload_circuit",
        name="Перегрузочный контур",
        result_item_code="overload_circuit",
        result_module_code="overload_circuit",
        result_qty=1,
        materials=[{"code": "plasma_concentrate", "qty": 2}, {"code": "microchips", "qty": 2},
                   {"code": "titanostal", "qty": 1}],
        duration_sec=900,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_long_range_radar",
        name="Радар дальнего охвата",
        result_item_code="long_range_radar",
        result_module_code="long_range_radar",
        result_qty=1,
        materials=[{"code": "microchips", "qty": 2}, {"code": "cobalt_ore", "qty": 3},
                   {"code": "energy_crystal", "qty": 1}],
        duration_sec=600,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_maneuver_thrusters",
        name="Манёвровые дюзы",
        result_item_code="maneuver_thrusters",
        result_module_code="maneuver_thrusters",
        result_qty=1,
        materials=[{"code": "ion_gas", "qty": 5}, {"code": "durastal", "qty": 2},
                   {"code": "xeno_mass", "qty": 1}],
        duration_sec=600,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_fortuna_nav",
        name="Навигатор «Фортуна»",
        result_item_code="fortuna_nav",
        result_module_code="fortuna_nav",
        result_qty=1,
        materials=[{"code": "psi_crystal", "qty": 1}, {"code": "quantum_processor", "qty": 1},
                   {"code": "osmium_ore", "qty": 2}],
        duration_sec=1800,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_reinforced_plating",
        name="Усиленная броня",
        result_item_code="reinforced_plating",
        result_module_code="reinforced_plating",
        result_qty=1,
        materials=[{"code": "scrap_metal", "qty": 20}, {"code": "durastal", "qty": 3},
                   {"code": "microchips", "qty": 1}],
        duration_sec=600,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_nano_lattice",
        name="Нано-решётка",
        result_item_code="nano_lattice",
        result_module_code="nano_lattice",
        result_qty=1,
        materials=[{"code": "titanostal", "qty": 2}, {"code": "null_metal", "qty": 1},
                   {"code": "microchips", "qty": 3}],
        duration_sec=1800,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_plasma_volley",
        name="Плазменный залп",
        result_item_code="plasma_volley",
        result_module_code="plasma_volley",
        result_qty=1,
        materials=[{"code": "plasma_concentrate", "qty": 3}, {"code": "energy_crystal", "qty": 2},
                   {"code": "durastal", "qty": 2}],
        duration_sec=900,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_repair_drone",
        name="Ремонтный дрон",
        result_item_code="repair_drone",
        result_module_code="repair_drone",
        result_qty=1,
        materials=[{"code": "biogel", "qty": 3}, {"code": "microchips", "qty": 2},
                   {"code": "osmium_ore", "qty": 1}],
        duration_sec=900,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_emp_burst",
        name="ЭМИ-импульс",
        result_item_code="emp_burst",
        result_module_code="emp_burst",
        result_qty=1,
        materials=[{"code": "ion_gas", "qty": 4}, {"code": "microchips", "qty": 2},
                   {"code": "psi_crystal", "qty": 1}],
        duration_sec=900,
        cancel_return_pct=50,
    ),
    # --- стимуляторы: эффект применяется сразу после крафта (ТЗ) ---
    dict(
        code="craft_stim_fury",
        name="Стим «Ярость» (+10 мощи на 1 ч)",
        result_item_code="stim_fury",
        result_buff={"stat": "might", "value": 10, "group": "attack", "duration_sec": 3600},
        result_qty=1,
        materials=[{"code": "biogel", "qty": 2}, {"code": "ion_gas", "qty": 2}],
        duration_sec=60,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_stim_aim",
        name="Стим «Прицел» (+10% крит на 1 ч)",
        result_item_code="stim_aim",
        result_buff={"stat": "crit_chance_pct", "value": 10, "group": "attack", "duration_sec": 3600},
        result_qty=1,
        materials=[{"code": "biogel", "qty": 1}, {"code": "energy_crystal", "qty": 1},
                   {"code": "ion_gas", "qty": 1}],
        duration_sec=60,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_stim_oracle",
        name="Стим «Оракул» (+25 точности на 1 ч)",
        result_item_code="stim_oracle",
        result_buff={"stat": "accuracy", "value": 25, "group": "attack", "duration_sec": 3600},
        result_qty=1,
        materials=[{"code": "microchips", "qty": 1}, {"code": "ion_gas", "qty": 2}],
        duration_sec=60,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_gel_bastion",
        name="Гель «Бастион» (+50 прочности на 1 ч)",
        result_item_code="gel_bastion",
        result_buff={"stat": "hull_bonus", "value": 50, "group": "defense", "duration_sec": 3600},
        result_qty=1,
        materials=[{"code": "biogel", "qty": 3}, {"code": "scrap_metal", "qty": 5}],
        duration_sec=60,
        cancel_return_pct=50,
    ),
    dict(
        code="craft_stim_phantom",
        name="Стим «Фантом» (+25 уклонения на 1 ч)",
        result_item_code="stim_phantom",
        result_buff={"stat": "evasion", "value": 25, "group": "defense", "duration_sec": 3600},
        result_qty=1,
        materials=[{"code": "biogel", "qty": 2}, {"code": "xeno_mass", "qty": 1}],
        duration_sec=60,
        cancel_return_pct=50,
    ),
]


# --- Заглушки противников (ТЗ: категории normal/dangerous/elite/boss; характеристики
# одинаковы для всех фракций; пассивы/слабости — только elite/boss) ---
ENEMY_ABILITIES: list[dict[str, Any]] = [
    dict(
        code="railgun_burst",
        name="Залп рейлгана",
        params={"damage_mult": 1.6, "cooldown": 3, "chance": 0.4},
    ),
]

ENEMIES: list[dict[str, Any]] = [
    dict(
        code="pirate_scout",
        faction="pirates",
        reputation={"pirates": -25},
        category="normal",
        name="Пират-скаут",
        stats={"hull": 40, "damage": 8, "xp": 15},
        abilities=[],
        passives={},
        weaknesses={},
        loot_code="pirate_scout_loot",
    ),
    dict(
        code="pirate_raider",
        faction="pirates",
        reputation={"pirates": -50},
        category="dangerous",
        name="Пират-рейдер",
        stats={"hull": 70, "damage": 12, "xp": 30},
        abilities=["railgun_burst"],
        passives={},
        weaknesses={},
        loot_code="pirate_raider_loot",
    ),
    dict(
        code="pirate_captain",
        faction="pirates",
        reputation={"pirates": -100},
        category="elite",
        name="Пиратский капитан",
        stats={"hull": 120, "damage": 16, "xp": 60},
        abilities=["railgun_burst"],
        passives={"damage_reduction_pct": 20},
        weaknesses={"bonus_damage_taken_pct": 25},
        loot_code="pirate_captain_loot",
    ),
    # флагман противника в цикле войны фракций: без фракции (очки — через war.py)
    dict(
        code="war_flagship",
        faction=None,
        reputation={},
        category="boss",
        name="Флагман противника",
        stats={"hull": 350, "damage": 30, "xp": 300},
        abilities=["railgun_burst"],
        passives={"damage_reduction_pct": 30},
        weaknesses={"bonus_damage_taken_pct": 25},
        loot_code="war_flagship_loot",
    ),
]

LOOT_TABLES: dict[str, list[dict[str, Any]]] = {
    "pirate_scout_loot": [
        dict(item="scrap_metal", weight=10, qty_min=8, qty_max=12, chance=1.0),
    ],
    "pirate_raider_loot": [
        dict(item="scrap_metal", weight=10, qty_min=12, qty_max=20, chance=1.0),
        dict(item="nano_patch", weight=4, qty_min=1, qty_max=2, chance=0.5),
    ],
    "pirate_captain_loot": [
        dict(item="scrap_metal", weight=10, qty_min=20, qty_max=30, chance=1.0),
        dict(item="repair_kit", weight=6, qty_min=1, qty_max=1, chance=0.6),
        dict(item="trinium_ore", weight=2, qty_min=1, qty_max=2, chance=0.4),
    ],
    "war_flagship_loot": [
        dict(item="scrap_metal", weight=10, qty_min=30, qty_max=50, chance=1.0),
        dict(item="durastal", weight=6, qty_min=2, qty_max=4, chance=0.8),
        dict(item="energy_crystal", weight=4, qty_min=1, qty_max=2, chance=0.6),
        dict(item="plasma_concentrate", weight=2, qty_min=1, qty_max=1, chance=0.4),
    ],
}

# --- Враги фракций: 4 корабля на фракцию; статы тиров едины для всех фракций (ТЗ) ---
# (category, stats, репутация за победу, abilities, passives, weaknesses, loot)
_ENEMY_TIERS: list[
    tuple[str, dict[str, int], int, list[str], dict[str, int], dict[str, int], str]
] = [
    ("normal", {"hull": 40, "damage": 8, "xp": 15}, -25, [], {}, {}, "tier_normal_loot"),
    (
        "dangerous",
        {"hull": 70, "damage": 12, "xp": 30},
        -50,
        ["railgun_burst"],
        {},
        {},
        "tier_dangerous_loot",
    ),
    (
        "elite",
        {"hull": 120, "damage": 16, "xp": 60},
        -100,
        ["railgun_burst"],
        {"damage_reduction_pct": 20},
        {"bonus_damage_taken_pct": 25},
        "tier_elite_loot",
    ),
    (
        "boss",
        {"hull": 200, "damage": 22, "xp": 120},
        -200,
        ["railgun_burst"],
        {"damage_reduction_pct": 30},
        {"bonus_damage_taken_pct": 25},
        "tier_boss_loot",
    ),
]

# roster фракции: от лёгкого корабля к флагману (порядок = порядок тиров)
_FACTION_ENEMIES: dict[str, list[tuple[str, str]]] = {
    "helion": [  # Астрийский Конкордат
        ("concord_interceptor", "Конкордатский перехватчик"),
        ("concord_frigate", "Конкордатский фрегат"),
        ("imperial_destroyer", "Имперский эсминец"),
        ("concord_battlecruiser", "Линейный крейсер Конкордата"),
    ],
    "azimuth": [  # Вольная Лига
        ("league_corsair", "Наёмный корсар"),
        ("corporate_guard", "Корпоративный страж"),
        ("trade_raider", "Торговый рейдер"),
        ("house_cruiser", "Крейсер торгового дома"),
    ],
    "cinder": [  # Пепельный Предел
        ("void_marauder", "Пустотный мародёр"),
        ("clan_cutthroat", "Клановый головорез"),
        ("boarding_raider", "Абордажный рейдер"),
        ("ash_destroyer", "Пепельный разрушитель"),
    ],
    "lumen": [  # Синод Эонов
        ("eon_observer", "Эоновский наблюдатель"),
        ("eon_warden", "Эоновский страж"),
        ("matrix_keeper", "Хранитель матрицы"),
        ("eon_arbiter", "Эоновский арбитр"),
    ],
    "dark_cartel": [  # Тёмный картель
        ("shadow_courier", "Теневой курьер"),
        ("cartel_liquidator", "Картельный ликвидатор"),
        ("dusk_hunter", "Сумрачный охотник"),
        ("black_executioner", "Чёрный палач"),
    ],
    "helios": [  # Гелиос
        ("solar_scout", "Солнечный разведчик"),
        ("helios_guard", "Гелиосский страж"),
        ("plasma_punisher", "Плазменный каратель"),
        ("solar_colossus", "Солнечный исполин"),
    ],
    "red_syndicate": [  # Красный синдикат
        ("red_striker", "Красный штурмовик"),
        ("syndicate_executioner", "Синдикатский палач"),
        ("blood_destroyer", "Кровавый эсминец"),
        ("red_dominator", "Красный доминатор"),
    ],
    "veil_keepers": [  # Хранители Завесы
        ("veil_warden", "Страж Завесы"),
        ("silent_sentinel", "Безмолвный дозорный"),
        ("dusk_keeper", "Сумрачный хранитель"),
        ("abyss_herald", "Вестник Бездны"),
    ],
}

ENEMIES += [
    dict(
        code=code,
        faction=faction,
        reputation={faction: rep_delta},
        category=category,
        name=name,
        stats=stats,
        abilities=abilities,
        passives=passives,
        weaknesses=weaknesses,
        loot_code=loot_code,
    )
    for faction, roster in _FACTION_ENEMIES.items()
    for (category, stats, rep_delta, abilities, passives, weaknesses, loot_code), (
        code,
        name,
    ) in zip(_ENEMY_TIERS, roster, strict=True)
]

# Общие лут-таблицы тиров (материалы крафта; % выпадения правится в админке)
LOOT_TABLES.update(
    {
        "tier_normal_loot": [
            dict(item="scrap_metal", weight=10, qty_min=8, qty_max=12, chance=1.0),
            dict(item="ion_gas", weight=4, qty_min=1, qty_max=2, chance=0.4),
        ],
        "tier_dangerous_loot": [
            dict(item="scrap_metal", weight=10, qty_min=12, qty_max=20, chance=1.0),
            dict(item="biogel", weight=4, qty_min=1, qty_max=2, chance=0.4),
            dict(item="ion_gas", weight=4, qty_min=1, qty_max=3, chance=0.5),
        ],
        "tier_elite_loot": [
            dict(item="scrap_metal", weight=10, qty_min=20, qty_max=30, chance=1.0),
            dict(item="durastal", weight=5, qty_min=1, qty_max=2, chance=0.5),
            dict(item="energy_crystal", weight=4, qty_min=1, qty_max=1, chance=0.4),
            dict(item="microchips", weight=4, qty_min=1, qty_max=2, chance=0.4),
        ],
        "tier_boss_loot": [
            dict(item="scrap_metal", weight=10, qty_min=30, qty_max=45, chance=1.0),
            dict(item="titanostal", weight=4, qty_min=1, qty_max=2, chance=0.5),
            dict(item="psi_crystal", weight=3, qty_min=1, qty_max=1, chance=0.35),
            dict(item="trinium_ore", weight=2, qty_min=1, qty_max=2, chance=0.3),
            dict(item="quantum_processor", weight=2, qty_min=1, qty_max=1, chance=0.25),
        ],
    }
)

# --- Заглушки модулей (ТЗ: способности активные, навыки пассивные) ---
MODULES: list[dict[str, Any]] = [
    dict(
        code="aim_computer",
        name="Навигационный вычислитель",
        kind="skill",
        faction="azimuth",
        params={"attack_bonus": {"base": 2, "per_level": 1}},
        max_per_ship=2,
    ),
    dict(
        code="overclock_core",
        name="Разогнанное ядро",
        kind="ability",
        faction="helion",
        params={"ability": {"combat_cmd": "shot", "name": "Мощный выстрел", "damage_mult": 2.0, "cooldown": 3}},
        max_per_ship=1,
    ),
    dict(
        code="raider_coil",
        name="Катушка налётчика",
        kind="skill",
        faction="cinder",
        params={"attack_bonus": {"base": 1, "per_level": 2}},
        max_per_ship=2,
    ),
    dict(
        code="fortuna_nav",
        name="Навигатор «Фортуна»",
        kind="skill",
        faction="azimuth",
        params={"luck_bonus": {"base": 2, "per_level": 1}},
        max_per_ship=1,
    ),
    dict(
        code="sniper_complex",
        name="Прицельный комплекс",
        kind="skill",
        faction="lumen",
        params={"crit_chance_bonus": {"base": 3, "per_level": 1}},
        max_per_ship=1,
    ),
    dict(
        code="overload_circuit",
        name="Перегрузочный контур",
        kind="skill",
        faction="helion",
        params={"crit_damage_bonus": {"base": 5, "per_level": 2}},
        max_per_ship=1,
    ),
    dict(
        code="long_range_radar",
        name="Радар дальнего охвата",
        kind="skill",
        faction="azimuth",
        params={"accuracy_bonus": {"base": 10, "per_level": 3}},
        max_per_ship=1,
    ),
    dict(
        code="maneuver_thrusters",
        name="Манёвровые дюзы",
        kind="skill",
        faction="cinder",
        params={"evasion_bonus": {"base": 10, "per_level": 3}},
        max_per_ship=1,
    ),
    dict(
        code="reinforced_plating",
        name="Усиленная броня",
        kind="skill",
        faction="helion",
        params={"hull_bonus": {"base": 20, "per_level": 5}},
        max_per_ship=1,
    ),
    dict(
        code="nano_lattice",
        name="Нано-решётка",
        kind="skill",
        faction="lumen",
        params={"hull_bonus": {"base": 40, "per_level": 10}},
        max_per_ship=1,
    ),
    dict(
        code="plasma_volley",
        name="Плазменный залп",
        kind="ability",
        faction="cinder",
        params={"ability": {"combat_cmd": "volley", "name": "Плазменный залп", "damage_mult": 2.5, "cooldown": 4}},
        max_per_ship=1,
    ),
    dict(
        code="repair_drone",
        name="Ремонтный дрон",
        kind="ability",
        faction="helion",
        params={"ability": {"combat_cmd": "drone_fix", "name": "Ремонтный дрон", "heal_pct": 15, "cooldown": 5}},
        max_per_ship=1,
    ),
    dict(
        code="emp_burst",
        name="ЭМИ-импульс",
        kind="ability",
        faction="dark_cartel",
        params={"ability": {"combat_cmd": "emp", "name": "ЭМИ-импульс", "damage_mult": 1.4, "cooldown": 2}},
        max_per_ship=1,
    ),
    dict(
        code="lumen_amplifier",
        name="Усилитель Синода",
        kind="ability",
        faction="lumen",
        params={"ability": {"combat_cmd": "flare", "name": "Луч-призрак", "damage_mult": 1.6, "cooldown": 2}},
        max_per_ship=1,
    ),
    # --- 0081: расширение ростера (4 фракционных навыка + 4 универсальных + 4 способности) ---
    dict(code="mod_concord_discipline", name="Дисциплина Конкордата", kind="skill",
         faction="helion", params={"accuracy_bonus": {"base": 8, "per_level": 2}}, max_per_ship=1),
    dict(code="mod_league_datalog", name="Торговый даталог Лиги", kind="skill",
         faction="azimuth", params={"luck_bonus": {"base": 2, "per_level": 1}}, max_per_ship=1),
    dict(code="mod_ash_camouflage", name="Пепельная маскировка", kind="skill",
         faction="cinder", params={"evasion_bonus": {"base": 8, "per_level": 2}}, max_per_ship=1),
    dict(code="mod_eon_harmony", name="Гармония Эонов", kind="skill",
         faction="lumen", params={"crit_damage_bonus": {"base": 6, "per_level": 2}}, max_per_ship=1),
    dict(code="mod_nanoplating", name="Нанопокрытие корпуса", kind="skill",
         faction=None, params={"hull_bonus": {"base": 25, "per_level": 6}}, max_per_ship=1),
    dict(code="mod_gunner_drills", name="Наводчикская выучка", kind="skill",
         faction=None, params={"attack_bonus": {"base": 2, "per_level": 1}}, max_per_ship=2),
    dict(code="mod_anomaly_scanner", name="Сканер аномалий", kind="skill",
         faction=None, params={"luck_bonus": {"base": 1, "per_level": 1}}, max_per_ship=1),
    dict(code="mod_target_predictor", name="Предсказатель траекторий", kind="skill",
         faction=None, params={"crit_chance_bonus": {"base": 3, "per_level": 1}}, max_per_ship=1),
    dict(code="mod_railgun_overdrive", name="Рейлган-форсаж", kind="ability",
         faction=None, params={"ability": {"combat_cmd": "rail_over", "name": "Форсаж рейлгана",
                                           "damage_mult": 2.2, "cooldown": 3}}, max_per_ship=1),
    dict(code="mod_shield_pulsar", name="Щитовой пульсар", kind="ability",
         faction=None, params={"ability": {"combat_cmd": "shield_pulse", "name": "Щитовой импульс",
                                           "heal_pct": 12, "cooldown": 4}}, max_per_ship=1),
    dict(code="mod_crit_matrix", name="Крит-матрица", kind="ability",
         faction=None, params={"ability": {"combat_cmd": "crit_matrix", "name": "Крит-матрица",
                                           "damage_mult": 1.8, "cooldown": 3}}, max_per_ship=1),
    dict(code="mod_salvage_ray", name="Сборочный луч", kind="ability",
         faction=None, params={"ability": {"combat_cmd": "salvage_ray", "name": "Демонтажный луч",
                                           "damage_mult": 1.5, "cooldown": 2}}, max_per_ship=1),
]

# Стартовые корабли: характеристики — ЗАГЛУШКИ (открытый вопрос баланса ТЗ №3)
_START_SHIP_STATS = {"max_hull": 100, "fuel_capacity": 100, "attack": 5, "defense": 5}

# Покупные корабли фракций (ТЗ): 2 на фракцию, гейт по репутации
PURCHASABLE_SHIPS: list[dict[str, Any]] = [
    # --- промежуточный тир (0089): веха между стартом и 5000 ---
    dict(code="azimuth_lieutenant", faction="azimuth", name="Лейтенант Лиги",
         description="Особенность: усиленный бак (140) и +5 уклонения — рабочая лошадка торговых маршрутов.",
         stats={"max_hull": 130, "fuel_capacity": 140, "attack": 7, "defense": 6, "evasion": 5},
         module_slots=4, price_quant=1800, min_reputation=1000),
    dict(code="helion_legionnaire", faction="helion", name="Легионер",
         description="Особенность: броня 160 прочности и мощь 8 — наследие имперской доктрины.",
         stats={"max_hull": 160, "fuel_capacity": 110, "attack": 8, "defense": 8},
         module_slots=4, price_quant=1800, min_reputation=1000),
    dict(code="cinder_razor", faction="cinder", name="Бритва Предела",
         description="Особенность: +15 уклонения и мощь 9 — собран из чужих обломков, режет быстро.",
         stats={"max_hull": 120, "fuel_capacity": 120, "attack": 9, "defense": 5, "evasion": 15},
         module_slots=4, price_quant=1800, min_reputation=1000),
    dict(code="lumen_acolyte", faction="lumen", name="Аколит Синода",
         description="Особенность: +10 точности и крит 25% — исследовательский корпус с боевым сердцем.",
         stats={"max_hull": 125, "fuel_capacity": 130, "attack": 7, "defense": 6,
                "accuracy": 10, "crit_chance": 25},
         module_slots=4, price_quant=1800, min_reputation=1000),
    dict(code="azimuth_courier", faction="azimuth", name="Курьер Лиги",
         description="Особенность: увеличенный бак (160) и манёвренность (+10 уклонения) — "
                     "торговые маршруты Лиги требуют дальности.",
         stats={"max_hull": 120, "fuel_capacity": 160, "attack": 6, "defense": 5, "evasion": 10},
         module_slots=4, price_quant=5000, min_reputation=5000),
    dict(code="azimuth_galleon", faction="azimuth", name="Галеон торговых домов",
         description="Особенность: огромный бак (200), 5 слотов модулей, +10 уклонения — "
                     "флагман караванов Вольной Лиги.",
         stats={"max_hull": 160, "fuel_capacity": 200, "attack": 8, "defense": 6, "evasion": 10},
         module_slots=5, price_quant=15000, min_reputation=15000),
    dict(code="helion_frigate", faction="helion", name="Фрегат Конкордата",
         description="Особенность: усиленная броня (150 прочности) и орудия помощнее (+3 к мощи) — "
                     "патрульная основа флота Конкордата.",
         stats={"max_hull": 150, "fuel_capacity": 100, "attack": 8, "defense": 7},
         module_slots=4, price_quant=5000, min_reputation=5000),
    dict(code="helion_dreadnought", faction="helion", name="Дредноут Конкордата",
         description="Особенность: 220 прочности и мощь 10 — плывущая крепость, гордость "
                     "Астрийского Конкордата.",
         stats={"max_hull": 220, "fuel_capacity": 110, "attack": 10, "defense": 8},
         module_slots=5, price_quant=15000, min_reputation=15000),
    dict(code="cinder_cutter", faction="cinder", name="Катер Предела",
         description="Особенность: +15 уклонения — быстрый рейдер, собранный из обломков и наглости.",
         stats={"max_hull": 110, "fuel_capacity": 120, "attack": 7, "defense": 4, "evasion": 15},
         module_slots=4, price_quant=5000, min_reputation=5000),
    dict(code="cinder_warlord", faction="cinder", name="Флагман кланов",
         description="Особенность: мощь 11 и +20 уклонения — гроза торговых путей Пепельного Предела.",
         stats={"max_hull": 150, "fuel_capacity": 130, "attack": 11, "defense": 5, "evasion": 20},
         module_slots=5, price_quant=15000, min_reputation=15000),
    dict(code="lumen_seeker", faction="lumen", name="Искатель Синода",
         description="Особенность: +15 точности и крит 25% — исследовательский корпус "
                     "с прицельными системами Синода.",
         stats={"max_hull": 110, "fuel_capacity": 120, "attack": 6, "defense": 5,
                "accuracy": 15, "crit_chance": 25},
         module_slots=4, price_quant=5000, min_reputation=5000),
    dict(code="lumen_ark", faction="lumen", name="Ковчег Синода",
         description="Особенность: +20 точности, крит 30%, 5 слотов — вершина технологий Эонов.",
         stats={"max_hull": 150, "fuel_capacity": 140, "attack": 9, "defense": 6,
                "accuracy": 20, "crit_chance": 30},
         module_slots=5, price_quant=15000, min_reputation=15000),
]

_START_ITEMS = [
    {"code": "scrap_metal", "qty": 10},
    {"code": "repair_kit", "qty": 5},
    {"code": "nano_patch", "qty": 3},
]

# --- Заглушки событий экспедиций (ТЗ: минимальный состав контента — на согласовании) ---
EVENT_TABLE_CODE = "standard"

EVENTS: list[dict[str, Any]] = [
    dict(
        code="quiet_drift",
        name="Тихий дрейф",
        description="Пустота и звёзды. Никаких происшествий.",
        kind="automatic",
        fuel_cost=1,
        danger_min=1,
        danger_max=1,
        weight=6,
        script={"variants": [{"message": "Спокойный участок пути. Ничего не произошло."}]},
    ),
    dict(
        code="derelict_probe",
        name="Брошенный зонд",
        description="На сканерах — старый исследовательский зонд.",
        kind="interactive",
        fuel_cost=2,
        danger_min=2,
        danger_max=4,
        weight=10,
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Разобрать на запчасти",
                    "outcome": {"message": "Зонд разобран.", "grants": [{"code": "scrap_metal", "qty": 8}]},
                },
                {
                    "key": "2",
                    "text": "Снять данные и уйти",
                    "outcome": {"message": "Данные продадутся на аукционе.", "grants": [{"code": "scrap_metal", "qty": 2}]},
                },
            ]
        },
    ),
    dict(
        code="asteroid_field",
        name="Поле астероидов",
        description="Плотное кольцо обломков — богатый участок и риск для корпуса.",
        kind="automatic",
        fuel_cost=3,
        danger_min=4,
        danger_max=8,
        weight=10,
        script={
            "variants": [
                {
                    "chance": 0.6,
                    "message": "Удачная разведка жилы.",
                    "grants": [{"code": "scrap_metal", "qty": 12}],
                },
                {
                    "message": "Сколы камней повредили корпус.",
                    "grants": [{"code": "scrap_metal", "qty": 5}],
                    "hull_damage": 8,
                },
            ]
        },
    ),
    dict(
        code="distress_beacon",
        name="Сигнал бедствия",
        description="Кто-то просит помощи на границе сектора.",
        kind="interactive",
        fuel_cost=2,
        danger_min=3,
        danger_max=7,
        weight=8,
        can_refuse=False,  # есть свой вариант «Игнорировать» — decline не нужен
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Откликнуться на сигнал",
                    # полярность исходов + удача игрока сдвигают вероятности (ТЗ)
                    "variants": [
                        {
                            "chance": 0.40,
                            "polarity": "positive",
                            "message": "Спасённый экипаж отблагодарил вас.",
                            "grants": [{"code": "repair_kit", "qty": 1}],
                        },
                        {
                            "chance": 0.35,
                            "polarity": "neutral",
                            "message": (
                                "Вы прилетели по координатам и ничего не обнаружили. "
                                "Возможно, кто-то успел помочь быстрее вас. "
                                "Только зря топливо потратили."
                            ),
                        },
                        {
                            "chance": 0.25,
                            "polarity": "negative",
                            "message": "Это была засада! Боя, увы, не избежать!",
                            "battle": {"enemy": "pirate_scout"},
                        },
                    ],
                },
                {
                    "key": "2",
                    "text": "Игнорировать",
                    "outcome": {"message": "Вы прошли мимо."},
                },
            ]
        },
    ),
    dict(
        code="solar_storm",
        name="Солнечная буря",
        description="Всплеск звёздной активности накрывает курс.",
        kind="automatic",
        fuel_cost=1,
        danger_min=5,
        danger_max=9,
        weight=8,
        script={
            "variants": [{"message": "Буря потрепала щиты и корпус.", "hull_damage": 10}]
        },
    ),
    dict(
        code="pirate_ambush",
        can_refuse=False,
        name="Засада пиратов",
        description="Скиттеры пиратов перехватывают ваш курс.",
        kind="interactive",
        fuel_cost=3,
        danger_min=4,
        danger_max=8,
        weight=8,
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Принять бой",
                    "outcome": {"message": "Пираты идут на абордаж!", "battle": {"enemy": "pirate_scout"}},
                },
                {
                    "key": "2",
                    "text": "Проскочить",
                    "outcome": {"evade": {"enemy": "pirate_scout"}},
                },
            ]
        },
    ),
    dict(
        code="pirate_captain_hunt",
        can_refuse=False,
        name="Охота капитана",
        description="Легендарный пиратский капитан объявил награду за ваш корабль.",
        kind="interactive",
        fuel_cost=3,
        danger_min=8,
        danger_max=10,
        weight=3,
        unique=True,
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Принять бой",
                    "outcome": {"message": "Капитан выходит на орбиту перехвата!", "battle": {"enemy": "pirate_captain"}},
                },
                {
                    "key": "2",
                    "text": "Проскочить",
                    "outcome": {"evade": {"enemy": "pirate_captain"}},
                },
            ]
        },
    ),
]

# --- Патрули фракций: по событию на фракцию, враг — из её roster (ТЗ) ---
# Тиры в пуле: normal 60 / dangerous 25 / elite 12 / boss 3.
# Отказ (decline) запрещён; «Проскочить» — с шансом побега из боя.
_PATROL_META: dict[str, tuple[str, str]] = {
    "helion": (
        "Патруль Конкордата",
        "Боевой отряд Астрийского Конкордата взял вас на прицел. Переговоры бессмысленны.",
    ),
    "azimuth": (
        "Отряд Вольной Лиги",
        "Наёмные корабли Вольной Лиги требуют «пошлину за проход». Их настрой враждебен.",
    ),
    "cinder": (
        "Рейд Пепельного Предела",
        "Корабли Пепельного Предела вышли из-за астероидов. Они идут на абордаж!",
    ),
    "lumen": (
        "Группа Синода Эонов",
        "Автоматизированные корабли Синода Эонов классифицировали вас как угрозу.",
    ),
    "dark_cartel": (
        "Засада Тёмного картеля",
        "Глушилки Тёмного картеля окружили ваш корабль. Выхода нет.",
    ),
    "helios": (
        "Каратели Гелиоса",
        "Отряд Гелиоса обвинил вас в нарушении границ сектора.",
    ),
    "red_syndicate": (
        "Охотники Красного синдиката",
        "Красный синдикат назначил за вашу голову награду. Охотники уже здесь.",
    ),
    "veil_keepers": (
        "Тени Завесы",
        "Из аномалии вышли корабли Хранителей Завесы. Они не оставят свидетелей.",
    ),
}

_TIER_WEIGHTS = [60, 25, 12, 3]

EVENTS += [
    dict(
        code=f"patrol_{faction}",
        name=name,
        description=description,
        kind="interactive",
        fuel_cost=2,
        danger_min=3,
        danger_max=9,
        weight=4,
        can_refuse=False,
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Принять бой",
                    "outcome": {
                        "battle": {
                            "enemies": [code for code, _ in _FACTION_ENEMIES[faction]],
                            "weights": _TIER_WEIGHTS,
                        }
                    },
                },
                {
                    "key": "2",
                    "text": "Проскочить",
                    "outcome": {
                        "evade": {
                            "enemies": [code for code, _ in _FACTION_ENEMIES[faction]],
                            "weights": _TIER_WEIGHTS,
                        }
                    },
                },
            ]
        },
    )
    for faction, (name, description) in _PATROL_META.items()
]

# «Астероидный рой» (ТЗ): волны со скрытой паузой и сигналом; отказ невозможен
EVENTS.append(
    dict(
        code="asteroid_swarm",
        name="Астероидный рой",
        description="Плотный рой астероидов пересекает курс. Пройти полем — быстрее, "
                    "но придётся уклоняться! Отступать некуда.",
        kind="interactive",
        fuel_cost=0,  # топливо решает выбор: облёт −10, проход полем бесплатен
        danger_min=4,
        danger_max=7,
        weight=4,
        can_refuse=False,
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Пройти полем",
                    "outcome": {
                        "message": "Вы входите в рой.",
                        "dodge": {"waves_min": 8, "waves_max": 15},
                    },
                },
                {
                    "key": "2",
                    "text": "Обогнуть стороной (−10 топлива)",
                    "outcome": {
                        "message": "Дольше и затратнее, зато целее. Вы обошли рой.",
                        "fuel": -10,
                    },
                },
            ]
        },
    )
)

# Долгоживущие события (ТЗ): «Ожидание» и «Поиск на планете»
EVENTS += [
    dict(
        code="radar_station_wait",
        name="Станция дальнего радара",
        description=(
            "Станция просит помощи: нужен лишний экипаж на 20 минут, "
            "пока идёт калибровка антенн. Награда гарантирована за полную смену."
        ),
        kind="interactive",
        fuel_cost=2,
        danger_min=1,
        danger_max=3,
        weight=4,
        can_refuse=False,  # есть свой вариант «Пройти мимо» — decline не нужен
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Помочь станции (20 мин)",
                    "outcome": {
                        "message": "Вы швартуетесь у станции.",
                        "wait": {
                            "duration_sec": 1200,
                            "quant": [200, 400],
                            "drops": True,
                            "pending_text": (
                                "Вы отправились на помощь персоналу станции. "
                                "Работы запланированы до {time}"
                            ),
                        },
                    },
                },
                {"key": "2", "text": "Пройти мимо", "outcome": {"message": "Вы не стали задерживаться."}},
            ]
        },
    ),
    dict(
        code="planet_search",
        name="Заброшенная планета",
        description=(
            "Под обломками древней колонии сканеры ловят сигналы. "
            "Попыток ограниченное число — и находку нужно забирать быстро!"
        ),
        kind="interactive",
        fuel_cost=2,
        danger_min=3,
        danger_max=6,
        weight=4,
        can_refuse=False,  # есть свой вариант «Не рисковать» — decline не нужен
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Начать поиски",
                    "outcome": {"message": "Вы садитесь на поверхность.", "search": {"attempts": 3}},
                },
                {"key": "2", "text": "Не рисковать", "outcome": {"message": "Планета подождёт других."}},
            ]
        },
    ),
]

# --- Новые события (контент-спринт): риск/награда, мини-игры, опасности ---
EVENTS += [
    # 2. Конвой под ударом: бой с пиратами ради благодарности торгового дома
    dict(
        code="convoy_under_attack",
        name="Конвой под ударом",
        description=(
            "Торговый конвой отбивается от пиратского рейда. Капитан эскорта "
            "просит помощи по открытому каналу и обещает награду."
        ),
        kind="interactive",
        fuel_cost=2,
        danger_min=4,
        danger_max=7,
        weight=5,
        can_refuse=False,  # есть свой вариант «Проскочить»
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Вступить в бой",
                    "outcome": {
                        "message": "Вы врываетесь в строй пиратов, прикрывая конвой!",
                        "battle": {"enemy": "pirate_raider"},
                        "reputation": {"red_syndicate": 150},
                    },
                },
                {
                    "key": "2",
                    "text": "Проскочить",
                    "outcome": {"message": "Чужая война. Вы уходите с курса перестрелки."},
                },
            ]
        },
    ),
    # 6. Брошенный груз: лут / минезащита / засада
    dict(
        code="abandoned_cargo",
        name="Брошенный груз",
        description="Сканеры находят контейнеры без опознавательных меток, дрейфующие в пустоте.",
        kind="interactive",
        fuel_cost=1,
        danger_min=2,
        danger_max=5,
        weight=6,
        can_refuse=False,  # есть свой вариант «Оставить»
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Подобрать контейнеры",
                    "variants": [
                        {
                            "chance": 0.45,
                            "polarity": "positive",
                            "message": "Контейнеры забиты ценным сырьём!",
                            "grants": [{"code": "scrap_metal", "qty": 6}, {"code": "biogel", "qty": 2}],
                        },
                        {
                            "chance": 0.30,
                            "polarity": "neutral",
                            "message": "Пустые ящики и космический мусор. Зря потраченное время.",
                        },
                        {
                            "chance": 0.25,
                            "polarity": "negative",
                            "message": "Контейнеры заминированы! Взрыв потрепал корпус.",
                            "hull_damage": 12,
                        },
                    ],
                },
                {"key": "2", "text": "Оставить", "outcome": {"message": "Сомнительная находка. Вы летите дальше."}},
            ]
        },
    ),
    # 8. Обломки каравана: мини-игра «Поиск»
    dict(
        code="caravan_wreckage",
        name="Обломки каравана",
        description=(
            "Поле обломков после разгрома каравана. Среди обломков может "
            "оставаться что-то ценное — если успеете забрать."
        ),
        kind="interactive",
        fuel_cost=2,
        danger_min=3,
        danger_max=6,
        weight=5,
        can_refuse=False,  # есть свой вариант «Не рисковать»
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Искать среди обломков",
                    "outcome": {
                        "message": "Вы стыкуетесь с крупным фрагментом корпуса.",
                        "search": {"attempts": 3},
                    },
                },
                {"key": "2", "text": "Не рисковать", "outcome": {"message": "Обломки могут быть опасны. Вы уходите."}},
            ]
        },
    ),
    # 13. Пропавший зонд: поиск + репутация с Синодом
    dict(
        code="lost_probe",
        name="Пропавший зонд",
        description=(
            "Синод Эонов теряет научный зонд в поясе обломков. Официальный "
            "запрос о помощи транслируется на всех частотах."
        ),
        kind="interactive",
        fuel_cost=2,
        danger_min=1,
        danger_max=4,
        weight=4,
        can_refuse=False,  # есть свой вариант «Отказаться»
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Помочь с поисками",
                    "outcome": {
                        "message": "Вы выходите на поисковый курс по последним данным зонда.",
                        "search": {"attempts": 2, "reputation": {"lumen": 150}},
                    },
                },
                {"key": "2", "text": "Отказаться", "outcome": {"message": "Не ваше дело. Синод найдёт других."}},
            ]
        },
    ),
    # 10. Пари капитана: ставка квантами
    dict(
        code="captains_bet",
        name="Пари капитана",
        description=(
            "Встречный капитан предлагает пари: кто первым достигнет "
            "ближайшей навигационной точки. Ставка — 100 квантов."
        ),
        kind="interactive",
        fuel_cost=1,
        danger_min=1,
        danger_max=3,
        weight=4,
        can_refuse=False,  # есть свой вариант «Отказаться»
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Принять пари (100 квантов)",
                    "variants": [
                        {
                            "chance": 0.5,
                            "polarity": "positive",
                            "message": "Ваши двигатели рвутся вперёд — вы первыми пересекаете точку!",
                            "quant": 200,
                        },
                        {
                            "chance": 0.5,
                            "polarity": "negative",
                            "message": "Встречный корабль оказывается быстрее. Ставка уходит ему.",
                            "quant": -100,
                        },
                    ],
                },
                {"key": "2", "text": "Отказаться", "outcome": {"message": "Гонки — не ваше. Капитан пожимает плечами."}},
            ]
        },
    ),
    # 14. Попутчик (автоматическое): заплатит / вор / обычный
    dict(
        code="hitchhiker",
        name="Попутчик",
        description="На станции к вам подходит пассажир и просит подбросить до ближайшего сектора.",
        kind="automatic",
        fuel_cost=1,
        danger_min=1,
        danger_max=3,
        weight=5,
        script={
            "variants": [
                {
                    "chance": 0.35,
                    "polarity": "positive",
                    "message": "Пассажир щедро оплачивает проезд и благодарит за скорость.",
                    "quant": 150,
                },
                {
                    "chance": 0.25,
                    "polarity": "negative",
                    "message": "Попутчик оказывается вором: сходя на станции, он обчищает ваш кошелёк.",
                    "quant": -100,
                },
                {
                    "chance": 0.40,
                    "polarity": "neutral",
                    "message": "Обычный попутчик. Молча доехал, скромно оплатил проезд.",
                    "quant": 60,
                },
            ]
        },
    ),
    # 15. Инспекция: досмотр с риском штрафа или враждебность при отказе
    dict(
        code="customs_inspection",
        name="Инспекция",
        description=(
            "Патрульный катер Конкордата выходит на связь: плановый досмотр "
            "грузов и документов."
        ),
        kind="interactive",
        fuel_cost=1,
        danger_min=2,
        danger_max=5,
        weight=4,
        can_refuse=False,  # есть свой вариант «Отказаться»
        script={
            "choices": [
                {
                    "key": "1",
                    "text": "Разрешить досмотр",
                    "variants": [
                        {
                            "chance": 0.7,
                            "polarity": "positive",
                            "message": "Досмотр чист. Инспектор вежливо благодарит за содействие.",
                            "reputation": {"helion": 100},
                        },
                        {
                            "chance": 0.3,
                            "polarity": "negative",
                            "message": "Инспектор находит незадекларированный груз и штрафует вас.",
                            "quant": -150,
                        },
                    ],
                },
                {
                    "key": "2",
                    "text": "Отказаться",
                    "outcome": {
                        "message": "Отказ от досмотра фиксируется. Конкордат запомнит это.",
                        "reputation": {"helion": -150},
                    },
                },
            ]
        },
    ),
    # 17. Гравитационная аномалия (автоматическое): сброс топлива или урон
    dict(
        code="gravity_anomaly",
        name="Гравитационная аномалия",
        description="Незарегистрированная аномалия искривляет курс и тянет корабль внутрь.",
        kind="automatic",
        fuel_cost=1,
        danger_min=4,
        danger_max=7,
        weight=5,
        script={
            "variants": [
                {
                    "chance": 0.5,
                    "polarity": "neutral",
                    "message": "Вы сбрасываете балластное топливо и вырываетесь из притяжения.",
                    "fuel": -8,
                },
                {
                    "chance": 0.5,
                    "polarity": "negative",
                    "message": "Корабль проходит сквозь сдвиг гравитации — корпус трещит по швам.",
                    "hull_damage": 14,
                },
            ]
        },
    ),
    # 19. Микрометеоритный поток (автоматическое): лёгкий урон + поломка
    dict(
        code="micrometeor_stream",
        name="Микрометеоритный поток",
        description="Скопление микрометеоритов пересекает курс. Щиты напрягаются.",
        kind="automatic",
        fuel_cost=1,
        danger_min=3,
        danger_max=6,
        weight=6,
        script={
            "variants": [
                {
                    "chance": 0.55,
                    "polarity": "negative",
                    "message": "Поток бьёт по корпусу, оставляя выбоины.",
                    "hull_damage": 8,
                },
                {
                    "chance": 0.45,
                    "polarity": "positive",
                    "message": "Щиты держатся. Вы проходите поток без повреждений.",
                },
            ]
        },
    ),
]

# События-месторождения (ТЗ): редкие/эпические ресурсы добываются СОБЫТИЕМ,
# а не молчаливым дропом; шанс появления жилы = drop_weight предмета.
for _spec in ITEMS:
    if _spec.get("category") != "resource" or _spec.get("rarity") not in ("rare", "epic"):
        continue
    _qty = max(1, int(_spec.get("drop_qty_max", 1)))
    _epic = _spec["rarity"] == "epic"
    EVENTS.append(
        dict(
            code=f"vein_{_spec['code']}",
            name=f"Месторождение: {_spec['name']}",
            description="Сканеры находят богатую жилу прямо по курсу.",
            kind="automatic",
            fuel_cost=1,
            danger_min=5 if _epic else 3,
            danger_max=8 if _epic else 6,
            weight=0,
            script={
                "variants": [
                    {
                        "polarity": "positive",
                        "message": f"Добыто: {_spec['name']} ×{_qty}.",
                        "grants": [{"code": _spec["code"], "qty": _qty}],
                    }
                ]
            },
        )
    )

# Служебное событие: не входит в таблицу (weight=0), выдаётся по условию топлива
# (<50% запаса — 1%, <25% — 10%; настройки expedition.fuel_cache_*).
EVENTS.append(
    dict(
        code="fuel_cache",
        name="Топливный тайник",
        description="Сканеры находят среди обломков спрятанный топливный тайник.",
        kind="automatic",
        fuel_cost=0,
        danger_min=1,
        danger_max=1,
        weight=0,
        script={
            "variants": [
                {
                    "message": "Вы подобрали спрятанные запасы топлива.",
                    "fuel_restore_pct": 10,
                }
            ]
        },
    )
)


async def ensure_seeds(session: AsyncSession) -> dict[str, int]:
    """Идемпотентно создаёт контент-заглушки. Возвращает число созданных записей."""
    created = {"items": 0, "factions": 0, "ships": 0, "events": 0, "event_tables": 0,
               "enemies": 0, "enemy_abilities": 0, "loot_tables": 0, "modules": 0,
               "recipes": 0, "shop_offers": 0, "quests": 0}

    existing_items = set(
        (await session.scalars(sa.select(ItemTemplate.code))).all()
    )
    for spec in ITEMS:
        if spec["code"] not in existing_items:
            session.add(ItemTemplate(**spec))
            created["items"] += 1

    existing_factions = set((await session.scalars(sa.select(Faction.code))).all())
    faction_rows: dict[str, Faction] = {}
    for spec in FACTIONS:
        start_resources = {
            "ship_template": spec["start_ship"],
            "items": _START_ITEMS,
            "modules": [spec["start_module"]],
        }
        if spec["code"] in existing_factions:
            row = await session.scalar(
                sa.select(Faction).where(Faction.code == spec["code"])
            )
            assert row is not None
            # стартовый набор фракции актуализируем (сиды — авторитет для dev-контента)
            if (row.start_resources or {}).get("modules") != [spec["start_module"]]:
                row.start_resources = start_resources
            faction_rows[spec["code"]] = row
            continue
        faction = Faction(
            code=spec["code"],
            name=spec["name"],
            description=spec["description"],
            bonuses=spec["bonuses"],
            start_resources=start_resources,
        )
        session.add(faction)
        faction_rows[spec["code"]] = faction
        created["factions"] += 1

    await session.flush()  # чтобы у заглушек-фракций появились id

    for spec in NEUTRAL_FACTIONS:
        offers = list(spec.get("trader_offers") or [])
        if spec["code"] not in existing_factions:
            faction = Faction(
                code=spec["code"], name=spec["name"], description="",
                kind="neutral", bonuses={}, start_resources={},
                trader_offers=offers,
            )
            session.add(faction)
            faction_rows[spec["code"]] = faction
            created["factions"] += 1
        else:
            row = await session.scalar(sa.select(Faction).where(Faction.code == spec["code"]))
            assert row is not None
            if offers and row.trader_offers != offers:
                row.trader_offers = offers  # сиды — авторитет для dev-контента
            faction_rows[spec["code"]] = row

    # --- модули (способности/навыки) ---
    for spec in MODULES:
        existing = await session.scalar(
            sa.select(ModuleTemplate).where(ModuleTemplate.code == spec["code"])
        )
        if existing is None:
            session.add(
                ModuleTemplate(
                    code=spec["code"],
                    name=spec["name"],
                    kind=spec["kind"],
                    faction_id=faction_rows[spec["faction"]].id if spec.get("faction") else None,
                    params=spec["params"],
                    max_per_ship=spec["max_per_ship"],
                )
            )
            created["modules"] += 1

    # базовый шаблон события-посланника (draft: в очередь событий не входит,
    # снапшот собирается динамически под случайную фракцию)
    from app.models_game import EventTemplate as _ET

    if await session.scalar(sa.select(_ET).where(_ET.code == "faction_quest_offer")) is None:
        session.add(
            _ET(
                code="faction_quest_offer",
                name="Посланник фракции",
                description="К вам на связь выходит представитель фракции.",
                kind="interactive",
                fuel_cost=0,
                danger_min=1,
                danger_max=1,
                can_refuse=True,
                script={},
                status="draft",
            )
        )

    # фракционные квесты-предложения (вне цепочки обучения)
    from app.models_game import QuestTemplate as _QT

    for idx, spec in enumerate(FACTION_QUESTS):
        existing = await session.scalar(sa.select(_QT).where(_QT.code == spec["code"]))
        if existing is None:
            session.add(
                _QT(
                    code=spec["code"],
                    name=spec["name"],
                    description=spec["description"],
                    kind="faction",
                    chain_order=100 + idx,  # вне цепочки tutorial/story
                    faction_id=faction_rows[spec["faction"]].id,
                    objectives=spec["objectives"],
                    rewards=spec["rewards"],
                )
            )

    existing_ships = set((await session.scalars(sa.select(ShipTemplate.code))).all())
    for spec in FACTIONS:
        ship_code = spec["start_ship"]
        if ship_code in existing_ships:
            continue
        session.add(
            ShipTemplate(
                code=ship_code,
                faction_id=faction_rows[spec["code"]].id,
                name=f"Шлюп «{spec['name'].split(' ')[0]}»",
                base_stats=dict(_START_SHIP_STATS),
                module_slots=3,
            )
        )
        created["ships"] += 1

    # --- покупные корабли фракций (ТЗ); чиним faction_id, если миграция
    # вставила корабли при пустой таблице фракций (truncate в тестах) ---
    for spec in PURCHASABLE_SHIPS:
        row = await session.scalar(
            sa.select(ShipTemplate).where(ShipTemplate.code == spec["code"])
        )
        faction_id = faction_rows[spec["faction"]].id
        if row is None:
            session.add(
                ShipTemplate(
                    code=spec["code"],
                    faction_id=faction_id,
                    name=spec["name"],
                    description=spec["description"],
                    base_stats=dict(spec["stats"]),
                    module_slots=spec["module_slots"],
                    price_quant=spec["price_quant"],
                    min_reputation=spec["min_reputation"],
                )
            )
            created["ships"] += 1
        else:
            if row.faction_id is None:
                row.faction_id = faction_id
            if row.price_quant != spec["price_quant"]:
                row.price_quant = spec["price_quant"]
            if row.min_reputation != spec["min_reputation"]:
                row.min_reputation = spec["min_reputation"]

    # --- события экспедиций и таблица генерации ---
    event_rows: dict[str, EventTemplate] = {}
    for spec in EVENTS:
        code = spec["code"]
        event_row = event_rows.get(code)
        if event_row is None:
            existing = await session.scalar(
                sa.select(EventTemplate).where(EventTemplate.code == code)
            )
            if existing is not None:
                event_row = existing
            else:
                event_row = EventTemplate(
                    code=code,
                    name=spec["name"],
                    description=spec["description"],
                    kind=spec["kind"],
                    fuel_cost=spec["fuel_cost"],
                    danger_min=spec["danger_min"],
                    danger_max=spec["danger_max"],
                    script=spec["script"],
                    is_unique_per_expedition=spec.get("unique", False),
                    can_refuse=spec.get("can_refuse", True),
                )
                session.add(event_row)
                created["events"] += 1
            event_rows[code] = event_row
    await session.flush()

    table = await session.scalar(
        sa.select(EventTable).where(EventTable.code == EVENT_TABLE_CODE)
    )
    if table is None:
        table = EventTable(code=EVENT_TABLE_CODE, name="Стандартная таблица экспедиций")
        session.add(table)
        await session.flush()
        created["event_tables"] = 1
    linked = set(
        (
            await session.scalars(
                sa.select(EventTableEntry.event_template_id).where(
                    EventTableEntry.table_id == table.id
                )
            )
        ).all()
    )
    for spec in EVENTS:
        if int(spec["weight"]) <= 0:
            continue  # служебные события в таблицу не входят (выдача по условию)
        event_row = event_rows[spec["code"]]
        if event_row.id not in linked:
            session.add(
                EventTableEntry(
                    table_id=table.id, event_template_id=event_row.id, weight=spec["weight"]
                )
            )

    # --- противники, способности, таблицы лута ---
    for spec in ENEMY_ABILITIES:
        existing = await session.scalar(
            sa.select(EnemyAbility).where(EnemyAbility.code == spec["code"])
        )
        if existing is None:
            session.add(EnemyAbility(code=spec["code"], name=spec["name"], params=spec["params"]))
            created["enemy_abilities"] += 1

    item_ids: dict[str, Any] = {
        r.code: r.id for r in (await session.scalars(sa.select(ItemTemplate))).all()
    }

    loot_table_ids: dict[str, Any] = {}
    for table_code, entries in LOOT_TABLES.items():
        loot_table = await session.scalar(
            sa.select(LootTable).where(LootTable.code == table_code)
        )
        if loot_table is None:
            loot_table = LootTable(code=table_code)
            session.add(loot_table)
            await session.flush()
            created["loot_tables"] += 1
            for entry in entries:
                session.add(
                    LootEntry(
                        table_id=loot_table.id,
                        item_template_id=item_ids[entry["item"]],
                        weight=entry["weight"],
                        qty_min=entry["qty_min"],
                        qty_max=entry["qty_max"],
                        chance=entry["chance"],
                    )
                )
        loot_table_ids[table_code] = loot_table.id
    await session.flush()

    for spec in ENEMIES:
        existing = await session.scalar(
            sa.select(EnemyTemplate).where(EnemyTemplate.code == spec["code"])
        )
        if existing is None:
            session.add(
                EnemyTemplate(
                    code=spec["code"],
                    category=spec["category"],
                    name=spec["name"],
                    stats=spec["stats"],
                    abilities=spec["abilities"],
                    passives=spec["passives"],
                    weaknesses=spec["weaknesses"],
                    faction_id=faction_rows[spec["faction"]].id if spec.get("faction") else None,
                    reputation=dict(spec.get("reputation") or {}),
                    loot_table_id=loot_table_ids[spec["loot_code"]],
                )
            )
            created["enemies"] += 1

    # --- рецепты крафта ---
    for spec in RECIPES:
        existing = await session.scalar(
            sa.select(RecipeTemplate).where(RecipeTemplate.code == spec["code"])
        )
        if existing is None:
            session.add(
                RecipeTemplate(
                    code=spec["code"],
                    name=spec["name"],
                    result_item_code=spec["result_item_code"],
                    result_module_code=spec.get("result_module_code"),
                    result_buff=spec.get("result_buff"),
                    result_qty=spec["result_qty"],
                    materials=spec["materials"],
                    duration_sec=spec["duration_sec"],
                    cancel_return_pct=spec["cancel_return_pct"],
                )
            )
            created["recipes"] += 1

    # --- цепочка обучения ---
    for spec in QUESTS:
        existing = await session.scalar(
            sa.select(QuestTemplate).where(QuestTemplate.code == spec["code"])
        )
        if existing is None:
            session.add(
                QuestTemplate(
                    code=spec["code"],
                    name=spec["name"],
                    description=spec["description"],
                    kind=spec["kind"],
                    chain_order=spec["chain_order"],
                    objectives=spec["objectives"],
                    rewards=spec["rewards"],
                )
            )
            created["quests"] += 1

    # --- магазин ---
    for spec in SHOP_OFFERS:
        existing = await session.scalar(
            sa.select(ShopOffer).where(ShopOffer.code == spec["code"])
        )
        if existing is not None:
            # актуализация цен и состава (сиды — авторитет для dev-контента)
            if spec.get("price_rub") and existing.price_rub != spec["price_rub"]:
                existing.price_rub = spec["price_rub"]
            if existing.price_eon != spec["price_eon"]:
                existing.price_eon = spec["price_eon"]
            if existing.payload != spec["payload"]:
                existing.payload = spec["payload"]
            continue
        if existing is None:
            session.add(
                ShopOffer(
                    code=spec["code"],
                    kind=spec["kind"],
                    price_eon=spec["price_eon"],
                    price_rub=spec.get("price_rub"),
                    payload=spec["payload"],
                )
            )
            created["shop_offers"] += 1

    await session.flush()
    log.info("seeds_ensured", **created)
    return created


async def main() -> None:
    from app.config import get_settings
    from app.logging import configure_logging

    configure_logging(get_settings().log_level)
    async with session_factory() as session, session.begin():
        created = await ensure_seeds(session)
    print(f"Сиды применены: {created}")


if __name__ == "__main__":
    asyncio.run(main())
