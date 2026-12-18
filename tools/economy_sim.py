"""Монте-Карло симуляция экономики бета-запуска (~50 игроков, 14 дней).

Параметры взяты из боевых/игровых дефолтов (app/*): награды за бой 15-25,
заправка 500, подработка 150-250 + 1-3 ремкомплекта, ежедневки 4 шт,
прокачка корабля 100×2^n. Не подключается к БД — честная математическая
модель, чтобы оценить направление потоков, а не точные цифры.

Запуск: ./.venv/bin/python tools/economy_sim.py
"""
import random
import statistics
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DAYS = 14
PLAYERS = 50

# --- профили активности (доля от 50 игроков) --------------------------------
PROFILES = {
    "casual": {"count": 35, "expeditions": 1, "events_per_exp": 8,
               "battles_per_exp": 3, "win_rate": 0.70, "online_days": 5,
               "crafts": 0, "sidejobs": 0, "arenas": 0,
               "daily_complete": 0.40, "upgrades": False,
               "kit_crafts_per_week": 1},  # крафт: 5 металлолома + 1 дюрасталь
    "active": {"count": 15, "expeditions": 3, "events_per_exp": 8,
               "battles_per_exp": 3, "win_rate": 0.80, "online_days": 7,
               "crafts": 2, "sidejobs": 1, "arenas": 4,
               "daily_complete": 0.80, "upgrades": True,
               "kit_crafts_per_week": 3},
}

# --- источники (кванты/день) --------------------------------------------------
BATTLE_QUANT = (15, 25)      # combat.victory_quant_min/max; 1% — Эон вместо
EVENT_QUANT_AVG = 35         # средний выигрыш квантами на событие (0..120)
DAILY_AVG_REWARD = 140       # 4 задания, средняя награда ~100-200
SIDEJOB_QUANT = (150, 250)
FACTION_QUEST_AVG = 40       # эпизодические награды нейтральных квестов

# --- стоки --------------------------------------------------------------------
REFUEL_PRICE = 500           # workshop.refuel_price_quant
FUEL_EVENTS = 100            # полный бак ≈ столько событий (fuel_cost ~1)
KIT_CRAFT_QUANT_EQ = 60      # себестоимость ремкомплекта (материалы с аукциона)
UPGRADE_BASE = 100           # первая прокачка корпуса/мощи; ×2 каждая следующая


def simulate_player(profile: dict, rng: random.Random) -> dict:
    quant = 0.0
    kits = 2  # стартовый запас из обучения/стартовых ресурсов
    malfunctions = 0
    for day in range(DAYS):
        if rng.random() > profile["online_days"] / 7:
            continue  # офлайн-день
        # доход: бои
        wins = sum(
            1 for _ in range(profile["battles_per_exp"] * profile["expeditions"])
            if rng.random() < profile["win_rate"]
        )
        quant += wins * rng.randint(*BATTLE_QUANT)
        # доход: события (квантовые исходы)
        quant += profile["events_per_exp"] * profile["expeditions"] * EVENT_QUANT_AVG
        # доход: ежедневки
        if rng.random() < profile["daily_complete"]:
            quant += DAILY_AVG_REWARD
        # доход: подработка
        for _ in range(profile["sidejobs"]):
            quant += rng.randint(*SIDEJOB_QUANT)
            kits += rng.randint(1, 3)
        quant += FACTION_QUEST_AVG
        # стоки: заправка
        events = profile["events_per_exp"] * profile["expeditions"]
        quant -= (events / FUEL_EVENTS) * REFUEL_PRICE
        # стоки: ремонт по поломкам (33% на негатив + поражение; негативная удача — до 2/экспедиция)
        negatives = events * 0.30
        mal = negatives * 0.33 + (profile["battles_per_exp"] * profile["expeditions"] * (1 - profile["win_rate"])) * 0.5
        mal += profile["expeditions"] * 1.0  # усреднённый эффект проклятий удачи
        malfunctions += mal
        # supply: старт 5 + крафт (дешевле после 0078) + дроп 8% с побед + подработка 2-4
        wins = sum(
            1 for _ in range(profile["battles_per_exp"] * profile["expeditions"])
            if rng.random() < profile["win_rate"]
        )
        kits += profile["kit_crafts_per_week"] / 7
        kits += wins * 0.08
        for _ in range(profile["sidejobs"]):
            kits += rng.randint(2, 4) / 1  # весь выход смены
        repairable = min(mal, kits)
        kits -= repairable
        quant += (mal - repairable) * 0  # без комплекта чиниться нельзя — накапливается
        # стоки: прокачка корабля (×2 рост)
        if profile["upgrades"]:
            n = day // 4  # раз в 4 дня очко
            quant -= UPGRADE_BASE * (2 ** n) / 4  # равномерно на день
    return {"quant": quant, "kits": kits, "malfunctions": malfunctions}


def main() -> None:
    rng = random.Random(42)
    results = []
    for name, profile in PROFILES.items():
        for _ in range(profile["count"]):
            results.append((name, simulate_player(profile, rng)))
    for name in PROFILES:
        rows = [r for p, r in results if p == name]
        quants = sorted(r["quant"] for r in rows)
        kits = [r["kits"] for r in rows]
        print(f"\n=== {name} ({len(rows)} игроков, {DAYS} дней) ===")
        print(f"кванты: медиана {statistics.median(quants):,.0f} | "
              f"p10 {quants[len(quants)//10]:,.0f} | p90 {quants[-len(quants)//10]:,.0f}")
        print(f"ремкомплекты на руках в конце: медиана {statistics.median(kits):.1f} "
              f"(мин {min(kits):.1f})")
    total = sum(r["quant"] for _, r in results)
    print(f"\nЭмиссия за {DAYS} дней во всех кошельках: {total:,.0f} квантов")
    print("Ввод Эонов (донат) не учтён; рынок Эон↔кванты перекинет часть "
          "эмиссии в кошельки донатеров.")


if __name__ == "__main__":
    main()
