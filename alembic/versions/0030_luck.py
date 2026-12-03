"""Удача: characters.luck, крит крафта, полярность исходов «Сигнала бедствия»."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

DISTRESS_SCRIPT = {
    "choices": [
        {
            "key": "1",
            "text": "Откликнуться на сигнал",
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
                        "Возможно, кто-то успел помочь быстрее вас. Только зря топливо потратили."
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
        {"key": "2", "text": "Игнорировать", "outcome": {"message": "Вы прошли мимо."}},
    ]
}


def upgrade() -> None:
    op.add_column(
        "characters", sa.Column("luck", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column(
        "craft_jobs", sa.Column("crit", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.execute(
        sa.text(
            "INSERT INTO config_params (key, value) VALUES "
            "('luck.craft_crit_pct_per_point', '1') ON CONFLICT (key) DO NOTHING"
        )
    )
    op.execute(
        sa.text("UPDATE event_templates SET script = CAST(:s AS jsonb) WHERE code = 'distress_beacon'").bindparams(
            s=json.dumps(DISTRESS_SCRIPT, ensure_ascii=False)
        )
    )


def downgrade() -> None:
    op.drop_column("craft_jobs", "crit")
    op.drop_column("characters", "luck")
