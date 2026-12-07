"""«Астероидный рой»: облёт стоит 10 топлива, проход полем бесплатен."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0064"
down_revision = "0063"
branch_labels = None
depends_on = None

DODGE_SCRIPT = {
    "choices": [
        {"key": "1", "text": "Пройти полем",
         "outcome": {"message": "Вы входите в рой.",
                     "dodge": {"waves_min": 8, "waves_max": 15}}},
        {"key": "2", "text": "Обогнуть стороной (−10 топлива)",
         "outcome": {"message": "Дольше и затратнее, зато целее. Вы обошли рой.",
                     "fuel": -10}},
    ]
}


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE event_templates SET fuel_cost = 0, "
            "script = CAST(:script AS jsonb) WHERE code = 'asteroid_swarm'"
        ).bindparams(script=json.dumps(DODGE_SCRIPT, ensure_ascii=False))
    )


def downgrade() -> None:
    old_script = {
        "choices": [
            {"key": "1", "text": "Пройти полем",
             "outcome": {"message": "Вы входите в рой.",
                         "dodge": {"waves_min": 8, "waves_max": 15}}},
            {"key": "2", "text": "Обогнуть стороной",
             "outcome": {"message": "Дольше, зато целее. Вы обошли рой."}},
        ]
    }
    op.execute(
        sa.text(
            "UPDATE event_templates SET fuel_cost = 0, "
            "script = CAST(:script AS jsonb) WHERE code = 'asteroid_swarm'"
        ).bindparams(script=json.dumps(old_script, ensure_ascii=False))
    )
