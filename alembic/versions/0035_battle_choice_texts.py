"""Боевые события: единые выборы «Принять бой»/«Проскочить» (уход — по шансу побега)."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

ROSTERS = {
    "helion": ["concord_interceptor", "concord_frigate", "imperial_destroyer",
               "concord_battlecruiser"],
    "azimuth": ["league_corsair", "corporate_guard", "trade_raider", "house_cruiser"],
    "cinder": ["void_marauder", "clan_cutthroat", "boarding_raider", "ash_destroyer"],
    "lumen": ["eon_observer", "eon_warden", "matrix_keeper", "eon_arbiter"],
    "dark_cartel": ["shadow_courier", "cartel_liquidator", "dusk_hunter", "black_executioner"],
    "helios": ["solar_scout", "helios_guard", "plasma_punisher", "solar_colossus"],
    "red_syndicate": ["red_striker", "syndicate_executioner", "blood_destroyer",
                      "red_dominator"],
    "veil_keepers": ["veil_warden", "silent_sentinel", "dusk_keeper", "abyss_herald"],
}

TIER_WEIGHTS = [60, 25, 12, 3]

SCRIPTS = {
    "pirate_ambush": {
        "choices": [
            {"key": "1", "text": "Принять бой",
             "outcome": {"message": "Пираты идут на абордаж!", "battle": {"enemy": "pirate_scout"}}},
            {"key": "2", "text": "Проскочить", "outcome": {"evade": {"enemy": "pirate_scout"}}},
        ]
    },
    "pirate_captain_hunt": {
        "choices": [
            {"key": "1", "text": "Принять бой",
             "outcome": {"message": "Капитан выходит на орбиту перехвата!",
                         "battle": {"enemy": "pirate_captain"}}},
            {"key": "2", "text": "Проскочить", "outcome": {"evade": {"enemy": "pirate_captain"}}},
        ]
    },
}
for _faction, _roster in ROSTERS.items():
    _pool = {"enemies": _roster, "weights": TIER_WEIGHTS}
    SCRIPTS[f"patrol_{_faction}"] = {
        "choices": [
            {"key": "1", "text": "Принять бой", "outcome": {"battle": _pool}},
            {"key": "2", "text": "Проскочить", "outcome": {"evade": _pool}},
        ]
    }


def upgrade() -> None:
    for code, script in SCRIPTS.items():
        op.execute(
            sa.text(
                "UPDATE event_templates SET script = CAST(:s AS jsonb) WHERE code = :code"
            ).bindparams(s=json.dumps(script, ensure_ascii=False), code=code)
        )


def downgrade() -> None:
    pass  # тексты выборов обратно не откатываем
