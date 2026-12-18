#!/bin/bash
# Бэкап Battle for the Galaxy: дамп БД + .env + версия кода.
# Запуск на проде (cron, например 02:30 ночи):
#   30 2 * * * /opt/bfg/tools/backup_prod.sh
# Домашний сервер забирает архивы сам (см. docs/backup-setup.md) — динамический
# IP дома не мешает: соединение исходящее.
set -e
DEST=/var/backups/bfg
mkdir -p "$DEST"
STAMP="$(date +%Y%m%d-%H%M%S)"
cd /opt/bfg

source <(grep -E '^(DATABASE_URL|POSTGRES)' .env 2>/dev/null || true)
DB_URL="${DATABASE_URL:-postgresql://postgres:postgres@localhost:5432/postgres}"
# pg_dump не понимает SQLAlchemy-схему: убираем драйвер (+asyncpg)
DB_URL="${DB_URL/postgresql+asyncpg/postgresql}"
DB_URL="${DB_URL/postgresql+psycopg/postgresql}"

# pg_dump системного postgresql-client (формат custom — компактно и надёжно)
DUMP_BIN="$(command -v pg_dump || echo /usr/bin/pg_dump)"
"$DUMP_BIN" "$DB_URL" --format=custom --file="$DEST/db-$STAMP.dump"

cp .env "$DEST/env-$STAMP"
git -C /opt/bfg rev-parse HEAD > "$DEST/git-$STAMP" 2>/dev/null || true
tar czf "$DEST/assets-$STAMP.tar.gz" -C /opt assets/icons 2>/dev/null || true

# ротация: храним 14 дней
find "$DEST" -name 'db-*.dump' -mtime +14 -delete
find "$DEST" -name 'env-*' -mtime +14 -delete
find "$DEST" -name 'git-*' -mtime +14 -delete
find "$DEST" -name 'assets-*.tar.gz' -mtime +14 -delete

echo "backup done: $DEST/db-$STAMP.dump ($(du -h "$DEST/db-$STAMP.dump" | cut -f1))"
