"""Подработка в Штабе: characters.side_job_ends_at + конфиг sidejob.*."""
import sqlalchemy as sa

from alembic import op

revision = "0057"
down_revision = "0056"
branch_labels = None
depends_on = None

KEYS = (
    ("sidejob.duration_sec", "21600"),
    ("sidejob.kit_min", "1"),
    ("sidejob.kit_max", "3"),
    ("sidejob.quant_min", "150"),
    ("sidejob.quant_max", "250"),
)


def upgrade() -> None:
    op.add_column(
        "characters",
        sa.Column("side_job_ends_at", sa.DateTime(timezone=True), nullable=True),
    )
    values = ", ".join(f"('{k}', '{v}')" for k, v in KEYS)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    keys = ",".join(f"'{k}'" for k, _ in KEYS)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
    op.drop_column("characters", "side_job_ends_at")
