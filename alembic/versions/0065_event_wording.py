"""У событий со своим вариантом ухода убран дублирующий decline; текст ожидания."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0065"
down_revision = "0064"
branch_labels = None
depends_on = None

NO_REFUSE = ("distress_beacon", "radar_station_wait", "planet_search")

WAIT_SCRIPT = {
    "choices": [
        {
            "key": "1",
            "text": "Помочь станции (20 мин)",
            "outcome": {
                "message": "Вы швартуетесь у станции.",
                "wait": {
                    "duration_sec": 1200,
                    "kits": [1, 2],
                    "quant": [200, 400],
                    "drops": True,
                    "pending_text": (
                        "Вы отправились на помощь персоналу станции. "
                        "Работы запланированы до {time}"
                    ),
                },
            },
        },
        {
            "key": "2",
            "text": "Пройти мимо",
            "outcome": {"message": "Вы не стали задерживаться."},
        },
    ]
}


def upgrade() -> None:
    codes = ", ".join(f"'{c}'" for c in NO_REFUSE)
    op.execute(
        sa.text(f"UPDATE event_templates SET can_refuse = false WHERE code IN ({codes})")
    )
    op.execute(
        sa.text(
            "UPDATE event_templates SET script = CAST(:script AS jsonb) "
            "WHERE code = 'radar_station_wait'"
        ).bindparams(script=json.dumps(WAIT_SCRIPT, ensure_ascii=False))
    )


def downgrade() -> None:
    codes = ", ".join(f"'{c}'" for c in NO_REFUSE)
    op.execute(
        sa.text(f"UPDATE event_templates SET can_refuse = true WHERE code IN ({codes})")
    )
    old_script = {
        "choices": [
            {
                "key": "1",
                "text": "Помочь станции (20 мин)",
                "outcome": {
                    "message": "Вы швартуетесь у станции.",
                    "wait": {
                        "duration_sec": 1200,
                        "kits": [1, 2],
                        "quant": [200, 400],
                        "drops": True,
                    },
                },
            },
            {
                "key": "2",
                "text": "Пройти мимо",
                "outcome": {"message": "Вы не стали задерживаться."},
            },
        ]
    }
    op.execute(
        sa.text(
            "UPDATE event_templates SET script = CAST(:script AS jsonb) "
            "WHERE code = 'radar_station_wait'"
        ).bindparams(script=json.dumps(old_script, ensure_ascii=False))
    )
