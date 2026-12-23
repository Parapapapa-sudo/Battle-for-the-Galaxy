"""Разведка недели (А), Чёрный ящик (Г), каркас «Сюжета».

- characters.weekly: цели разведки недели (3 из пула, прогресс, вехи наград)
- characters.story_chapter/story_state: прогресс сюжетной арки
- story_steps: главы/шаги сюжета (редактируются в админке, kind="story")
- item black_box: чёрный ящик (среда→пятница, платное досрочное вскрытие)
"""
import sqlalchemy as sa

from alembic import op

revision = "0090"
down_revision = "0089"
branch_labels = None
depends_on = None

CONFIG = (
    ("weekly_goals.enabled", "true"),
    ("weekly_goals.reward_quant", "150"),
    ("weekly_goals.reward_cores", "3"),
    ("weekly_goals.reward_eons", "5"),
    ("story.cooldown_sec", "72000"),
    ("box.open_now_price_eon", "10"),
    ("box.loot_quant", "[200, 600]"),
    ("box.chance_epic_pct", "3"),
)


def upgrade() -> None:
    op.execute(
        sa.text("ALTER TABLE characters ADD COLUMN IF NOT EXISTS weekly JSONB NOT NULL DEFAULT '{}'::jsonb")
    )
    op.execute(
        sa.text("ALTER TABLE characters ADD COLUMN IF NOT EXISTS story_chapter INT NOT NULL DEFAULT 0")
    )
    op.execute(
        sa.text("ALTER TABLE characters ADD COLUMN IF NOT EXISTS story_state JSONB NOT NULL DEFAULT '{}'::jsonb")
    )
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS story_steps ("
            "id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
            "code VARCHAR(64) NOT NULL UNIQUE, "
            "chapter INT NOT NULL, "
            "step INT NOT NULL, "
            "name VARCHAR(128) NOT NULL, "
            "description TEXT NOT NULL DEFAULT '', "
            "script JSONB NOT NULL DEFAULT '{}'::jsonb, "  # {"text": ..., "choices": [...]}
            "status VARCHAR(16) NOT NULL DEFAULT 'published', "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now())"
        )
    )
    op.execute(
        sa.text(
            "INSERT INTO item_templates (id, code, name, description, category, rarity, stack_limit, sellable, tradable) "
            "SELECT gen_random_uuid(), 'black_box', 'Чёрный ящик', "
            "'Запечатанный контейнер неизвестного содержимого. Вскрывается бесплатно в пятницу; "
            "нераспакованный можно продать на аукционе.', 'special', 'rare', 3, true, true "
            "WHERE NOT EXISTS (SELECT 1 FROM item_templates WHERE code = 'black_box')"
        )
    )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS story_steps"))
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF EXISTS story_state"))
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF EXISTS story_chapter"))
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF EXISTS weekly"))
    op.execute(sa.text("DELETE FROM item_templates WHERE code = 'black_box'"))
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
