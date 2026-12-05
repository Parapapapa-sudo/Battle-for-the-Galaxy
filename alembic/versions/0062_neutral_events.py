"""Нейтральные события + «Астероидный рой» + предмет «Часть древней реликвии»."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0062"
down_revision = "0061"
branch_labels = None
depends_on = None

CONFIG = (
    ("neutral.dispute_chance_pct", "2"),
    ("neutral.help_chance_pct", "2"),
    ("neutral.relic_chance_pct", "3"),
    ("neutral.dispute_rep", "250"),
    ("neutral.help_rep_common", "100"),
    ("neutral.help_rep_rare", "250"),
    ("neutral.help_rep_epic", "500"),
    ("neutral.relic_rep", "150"),
    ("dodge.window_sec", "7"),
    ("dodge.damage_pct", "5"),
    ("dodge.quant_min", "80"),
    ("dodge.quant_max", "150"),
)

DODGE_SCRIPT = {
    "choices": [
        {"key": "1", "text": "Пройти полем",
         "outcome": {"message": "Вы входите в рой.", "dodge": {"waves": 3}}},
        {"key": "2", "text": "Обогнуть стороной",
         "outcome": {"message": "Дольше, зато целее. Вы обошли рой."}},
    ]
}


def upgrade() -> None:
    # предмет: часть древней реликвии
    op.execute(
        sa.text(
            "INSERT INTO item_templates (id, code, name, description, category, rarity, "
            "stack_limit, sellable, tradable, is_unique, losable_on_defeat, drop_weight, "
            "battle_drop_weight, drop_qty_min, drop_qty_max, params) VALUES "
            "(gen_random_uuid(), 'relic_shard', 'Часть древней реликвии', "
            "'Осколки загадочной формы. Неизвестно, представляют ли они какую-то ценность. "
            "Возможно, стоит спросить о них у торговцев нейтральных фракций?', "
            "'special', 'rare', 20, true, true, false, false, 4, 3, 1, 1, "
            "CAST('{}' AS jsonb)) ON CONFLICT (code) DO NOTHING"
        )
    )
    # событие «Астероидный рой»
    op.execute(
        sa.text(
            "INSERT INTO event_templates (id, code, name, description, kind, fuel_cost, "
            "danger_min, danger_max, conditions, script, is_unique_per_expedition, "
            "can_refuse, status) VALUES (gen_random_uuid(), 'asteroid_swarm', "
            "'Астероидный рой', 'Плотный рой астероидов пересекает курс. Пройти полем — "
            "быстрее, но придётся уклоняться!', 'interactive', 2, 4, 7, "
            "CAST('{}' AS jsonb), CAST(:script AS jsonb), false, true, 'published') "
            "ON CONFLICT (code) DO NOTHING"
        ).bindparams(script=json.dumps(DODGE_SCRIPT, ensure_ascii=False))
    )
    op.execute(
        sa.text(
            "INSERT INTO event_table_entries (table_id, event_template_id, weight) "
            "SELECT t.id, e.id, 4 FROM event_tables t, event_templates e "
            "WHERE t.code = 'standard' AND e.code = 'asteroid_swarm' ON CONFLICT DO NOTHING"
        )
    )
    values = ", ".join(f"('{k}', '{v}')" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM event_templates WHERE code = 'asteroid_swarm'"))
    op.execute(sa.text("DELETE FROM item_templates WHERE code = 'relic_shard'"))
    keys = ",".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
