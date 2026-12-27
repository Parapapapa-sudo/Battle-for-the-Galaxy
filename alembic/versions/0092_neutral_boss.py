"""Нейтральный босс фракции (0092): среда→вторник, копилка отношений, Вклад.

- faction_neutral_relations: общая копилка репутации фракции ↔ нейтральная
  (дельты личной репутации игроков основных фракций у нейтральных копятся сюда)
- neutral_bosses: босс фракции за цикл (неделя, заякоренная на среду);
  нейтральная фракция — с наихудшими отношениями; HP/урон от состава фракции
- boss_systems: 4 объекта вклада (очки → уровни, геометрическая стоимость)
- neutral_boss_players: энергия атак капитана (3 + уровень реакторов)
- characters.contrib_state: состояние ввода количества во «Вкладе»
"""
import sqlalchemy as sa

from alembic import op

revision = "0092"
down_revision = "0091"
branch_labels = None
depends_on = None

CONFIG = (
    ("nboss.hp_min", "100000"),
    ("nboss.hp_factor", "10"),
    ("nboss.attacks_per_week", "35"),
    ("nboss.max_rounds", "10"),
    ("nboss.energy_max", "3"),
    ("nboss.energy_recharge_sec", "10800"),
    ("nboss.sys_base_cost", "50"),
    ("nboss.sys_growth", "1.4"),
    ("nboss.reward_per_100dmg", "2"),
    ("nboss.reward_per_round", "15"),
    ("nboss.cores_per_point", "0.2"),
    ("nboss.cores_threshold", "500"),
    ("nboss.cores_per_point_reduced", "0.05"),
    ("nboss.rank_bonus_cores", "[50, 25, 10]"),
    ("nboss.rank_limits", "[3, 10, 25]"),
)


def upgrade() -> None:
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS faction_neutral_relations ("
            "faction_id UUID NOT NULL REFERENCES factions(id) ON DELETE CASCADE, "
            "neutral_id UUID NOT NULL REFERENCES factions(id) ON DELETE CASCADE, "
            "value INT NOT NULL DEFAULT 0, "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "PRIMARY KEY (faction_id, neutral_id))"
        )
    )
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS neutral_bosses ("
            "id UUID PRIMARY KEY DEFAULT gen_random_uuid(), "
            "faction_id UUID NOT NULL REFERENCES factions(id) ON DELETE CASCADE, "
            "cycle VARCHAR(10) NOT NULL, "  # ГГГГ-Www недели, заякоренной на среду
            "neutral_id UUID NOT NULL REFERENCES factions(id) ON DELETE CASCADE, "
            "hp_total BIGINT NOT NULL, "
            "hp_left BIGINT NOT NULL, "
            "base_damage INT NOT NULL DEFAULT 50, "
            "status VARCHAR(16) NOT NULL DEFAULT 'active', "  # active|defeated
            "ends_at TIMESTAMPTZ NOT NULL, "
            "created_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "UNIQUE (faction_id, cycle))"
        )
    )
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS boss_systems ("
            "boss_id UUID NOT NULL REFERENCES neutral_bosses(id) ON DELETE CASCADE, "
            "system_code VARCHAR(16) NOT NULL, "
            "points BIGINT NOT NULL DEFAULT 0, "
            "updated_at TIMESTAMPTZ NOT NULL DEFAULT now(), "
            "PRIMARY KEY (boss_id, system_code))"
        )
    )
    op.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS neutral_boss_players ("
            "boss_id UUID NOT NULL REFERENCES neutral_bosses(id) ON DELETE CASCADE, "
            "character_id UUID NOT NULL REFERENCES characters(id) ON DELETE CASCADE, "
            "energy INT NOT NULL DEFAULT 3, "
            "energy_at TIMESTAMPTZ, "
            "hits INT NOT NULL DEFAULT 0, "
            "PRIMARY KEY (boss_id, character_id))"
        )
    )
    op.execute(
        sa.text(
            "ALTER TABLE characters ADD COLUMN IF NOT EXISTS "
            "contrib_state JSONB NOT NULL DEFAULT '{}'::jsonb"
        )
    )
    values = ", ".join(f"('{k}', '{v}'::jsonb)" for k, v in CONFIG)
    op.execute(
        sa.text(f"INSERT INTO config_params (key, value) VALUES {values} "
                "ON CONFLICT (key) DO NOTHING")
    )


def downgrade() -> None:
    op.execute(sa.text("DROP TABLE IF EXISTS neutral_boss_players"))
    op.execute(sa.text("DROP TABLE IF EXISTS boss_systems"))
    op.execute(sa.text("DROP TABLE IF EXISTS neutral_bosses"))
    op.execute(sa.text("DROP TABLE IF EXISTS faction_neutral_relations"))
    op.execute(sa.text("ALTER TABLE characters DROP COLUMN IF EXISTS contrib_state"))
    keys = ", ".join(f"'{k}'" for k, _ in CONFIG)
    op.execute(sa.text(f"DELETE FROM config_params WHERE key IN ({keys})"))
