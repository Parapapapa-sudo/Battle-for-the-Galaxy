# Бэкап Battle for the Galaxy

## Что бэкапим

| Данные | Где | Критичность |
|---|---|---|
| База PostgreSQL (весь прогресс, кэш картинок ВК, платежи) | дамп `pg_dump` nightly | критично |
| `.env` (секреты: токены ВК, ключи ЮKassa) | копия в архив | критично |
| `assets/icons` | tar-архив | средне (есть в git) |
| Код | git (GitHub) | низкая |

## Схема: домашний сервер забирает сам (pull)

Динамический IP дома — не проблема: соединение исходящее с домашнего
сервера до прода. Нужен только исходящий SSH с дома (порт 22 прода
принимает любые адреса или ваш текущий).

### 1. На проде (один раз)

```bash
chmod +x /opt/bfg/tools/backup_prod.sh
# установить клиент PostgreSQL, если pg_dump отсутствует:
apt-get install -y postgresql-client
# cron: дамп каждую ночь 02:30
(crontab -l 2>/dev/null; echo '30 2 * * * /opt/bfg/tools/backup_prod.sh >> /var/log/bfg-backup.log 2>&1') | crontab -
```

### 2. На домашнем сервере (Ubuntu, один раз)

```bash
# ключ для доступа к проду
ssh-keygen -t ed25519 -f ~/.ssh/bfg_backup -N ""
cat ~/.ssh/bfg_backup.pub
```

Публичный ключ выведен выше — добавьте его на прод в `/root/.ssh/authorized_keys`
(попросите меня или выполните сами при следующей сессии).

Скрипт забора (~/bfg-pull.sh):

```bash
#!/bin/bash
# Забор свежих бэкапов с прода. Динамический IP не мешает — pull-режим.
set -e
PROD=root@93.183.104.131
DEST=/home/$(whoami)/bfg-backups
mkdir -p "$DEST"
ssh -i ~/.ssh/bfg_backup -o ConnectTimeout=30 $PROD \
  "ls -t /var/backups/bfg/db-*.dump | head -1"
LATEST=$(ssh -i ~/.ssh/bfg_backup $PROD "ls -t /var/backups/bfg/db-*.dump | head -1")
STAMP=$(basename "$LATEST" .dump | sed 's/db-//')
scp -i ~/.ssh/bfg_backup "$PROD:$LATEST" "$DEST/db-$STAMP.dump"
scp -i ~/.ssh/bfg_backup "$PROD:/var/backups/bfg/env-$STAMP" "$DEST/" 2>/dev/null || true
echo "pulled: $DEST/db-$STAMP.dump"
```

```bash
chmod +x ~/bfg-pull.sh
# cron: забирать в 04:00 (после ночного дампа на проде)
(crontab -l 2>/dev/null; echo '0 4 * * * ~/bfg-pull.sh >> ~/bfg-pull.log 2>&1') | crontab -
```

### 3. Проверка восстановления (раз в месяц)

```bash
# на любой машине с PostgreSQL:
pg_restore --clean --if-exists --create -d postgres db-20241218-023000.dump
```

## Почему не push с прода на дом

Домашний IP динамический — прод не сможет найти дом. Pull-режим решает это
штатно: дом сам стучится к проду по фиксированному адресу.

## Альтернатива без домашнего сервера

Если домашний сервер нежелателен: rclone/restic на Яндекс.Диск или S3 —
скажите, настрою скрипт выгрузки в облако с тем же расписанием.
