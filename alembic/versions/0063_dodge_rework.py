"""«Астероидный рой»: скрытые паузы, сигнал, урон 10%, 8–15 волн, отказ запрещён."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0063"
down_revision = "0062"
branch_labels = None
depends_on = None

DODGE_SCRIPT = {
    "choices": [
        {"key": "1", "text": "Пройти полем",
         "outcome": {"message": "Вы входите в рой.",
                     "dodge": {"waves_min": 8, "waves_max": 15}}},
        {"key": "2", "text": "Обогнуть стороной",
         "outcome": {"message": "Дольше, зато целее. Вы обошли рой."}},
    ]
}

NEW_PARAMS = (
    ("dodge.waves_min", "8"),
    ("dodge.waves_max", "15"),
    ("dodge.wait_min_sec", "5"),
    ("dodge.wait_max_sec", "20"),
)

UPDATED_PARAMS = (
    ("dodge.window_sec", "5"),
    ("dodge.damage_pct", "10"),
)


def upgrade() -> None:
    values = ", ".join(f"('{k}', '{v}')" for k, v in NEW_PARAMS)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )
    for key, value in UPDATED_PARAMS:
        op.execute(
            sa.text(f"UPDATE config_params SET value = '{value}' WHERE key = '{key}'")
        )
    op.execute(
        sa.text(
            "UPDATE event_templates SET can_refuse = false, "
            "description = 'Плотный рой астероидов пересекает курс. Пройти полем — "
            "быстрее, но придётся уклоняться! Отступать некуда.', "
            "script = CAST(:script AS jsonb) WHERE code = 'asteroid_swarm'"
        ).bindparams(script=json.dumps(DODGE_SCRIPT, ensure_ascii=False))
    )


def downgrade() -> None:
    keys = ",".join(f"'{k}'" for k, _ in NEW_PARAMS)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
    op.execute(sa.text("UPDATE config_params SET value = '7' WHERE key = 'dodge.window_sec'"))
    op.execute(sa.text("UPDATE config_params SET value = '5' WHERE key = 'dodge.damage_pct'"))
    old_script = {
        "choices": [
            {"key": "1", "text": "Пройти полем",
             "outcome": {"message": "Вы входите в рой.", "dodge": {"waves": 3}}},
            {"key": "2", "text": "Обогнуть стороной",
             "outcome": {"message": "Дольше, зато целее. Вы обошли рой."}},
        ]
    }
    op.execute(
        sa.text(
            "UPDATE event_templates SET can_refuse = true, "
            "description = 'Плотный рой астероидов пересекает курс. Пройти полем — "
            "быстрее, но придётся уклоняться!', "
            "script = CAST(:script AS jsonb) WHERE code = 'asteroid_swarm'"
        ).bindparams(script=json.dumps(old_script, ensure_ascii=False))
    )
