"""Жилы ресурсов: −событие «Триниевая жила», +8 событий-месторождений (rare/epic)."""
import json

import sqlalchemy as sa

from alembic import op

revision = "0059"
down_revision = "0058"
branch_labels = None
depends_on = None

# (код предмета, имя, редкость, кол-во)
VEINS = (
    ("durastal", "Дюрасталь", "rare", 2),
    ("titanostal", "Титаносталь", "epic", 1),
    ("cobalt_ore", "Кобальтовая руда", "rare", 2),
    ("osmium_ore", "Осмиевая руда", "epic", 1),
    ("energy_crystal", "Энергокристалл", "rare", 1),
    ("psi_crystal", "Пси-кристалл", "epic", 1),
    ("plasma_concentrate", "Плазменный концентрат", "epic", 1),
    ("xeno_mass", "Ксеномасса", "rare", 1),
)


def upgrade() -> None:
    # историю экспедиций не трогаем (FK из expedition_events): событие снимаем
    # с публикации и убираем из таблицы — в новые очереди оно не попадёт
    op.execute(
        sa.text(
            "DELETE FROM event_table_entries WHERE event_template_id IN "
            "(SELECT id FROM event_templates WHERE code = 'trinium_vein')"
        )
    )
    op.execute(
        sa.text("UPDATE event_templates SET status = 'draft' WHERE code = 'trinium_vein'")
    )
    for code, name, rarity, qty in VEINS:
        epic = rarity == "epic"
        script = {
            "variants": [
                {
                    "polarity": "positive",
                    "message": f"Добыто: {name} ×{qty}.",
                    "grants": [{"code": code, "qty": qty}],
                }
            ]
        }
        op.execute(
            sa.text(
                "INSERT INTO event_templates (id, code, name, description, kind, fuel_cost, "
                "danger_min, danger_max, conditions, script, is_unique_per_expedition, "
                "can_refuse, status) VALUES (gen_random_uuid(), :code, :name, "
                "'Сканеры находят богатую жилу прямо по курсу.', 'automatic', 1, "
                ":dmin, :dmax, CAST('{}' AS jsonb), CAST(:script AS jsonb), "
                "false, true, 'published') ON CONFLICT (code) DO NOTHING"
            ).bindparams(
                code=f"vein_{code}",
                name=f"Месторождение: {name}",
                dmin=5 if epic else 3,
                dmax=8 if epic else 6,
                script=json.dumps(script, ensure_ascii=False),
            )
        )


def downgrade() -> None:
    codes = ",".join(f"'vein_{v[0]}'" for v in VEINS)
    op.execute(sa.text(f"DELETE FROM event_templates WHERE code IN ({codes})"))
    op.execute(
        sa.text("UPDATE event_templates SET status = 'published' WHERE code = 'trinium_vein'")
    )
