#!/usr/bin/env bash
# Автопроверка после деплоя neuro-scraper.
# Использование: ./scripts/post_deploy_check.sh
# Выход: 0 — все проверки зелёные, 1 — есть проблемы (печатает, какие).

set -u
SERVICE=neuro-scraper
JOURNAL_LINES=40
FAIL=0

log()  { printf '[check] %s\n' "$*"; }
warn() { printf '[check] ПРЕДУПРЕЖДЕНИЕ: %s\n' "$*"; }
bad()  { printf '[check] ОШИБКА: %s\n' "$*"; FAIL=1; }

# 1. Сервис жив
if systemctl is-active --quiet "$SERVICE"; then
    log "сервис $SERVICE: active"
else
    bad "сервис $SERVICE не активен: $(systemctl is-active "$SERVICE")"
fi

# 2. Бот прошёл startup (ожидание маркера polling до 45 сек — импорты pandas
#    на VM занимают до ~30 сек)
MARKER=""
for i in $(seq 1 15); do
    if journalctl -u "$SERVICE" --since -"2 min" --no-pager 2>/dev/null \
        | grep -qE "Start polling|Run polling for bot"; then
        MARKER=1
        break
    fi
    sleep 3
done
if [ -n "$MARKER" ]; then
    log "маркер polling найден в логах за последние 2 мин"
else
    warn "маркер polling не найден за 2 мин (если деплоя не было — это норма)"
fi

# 3. Свежих Traceback/ERROR нет (с момента последнего старта)
SINCE="$(systemctl show -p ActiveEnterTimestamp --value "$SERVICE")"
CRIT=$(journalctl -u "$SERVICE" --since "$SINCE" --no-pager 2>/dev/null \
    | grep -cE "Traceback|ERROR|CRITICAL" || true)
if [ "$CRIT" -eq 0 ]; then
    log "ошибок (Traceback/ERROR/CRITICAL) с момента старта: 0"
else
    bad "найдено критических записей с момента старта: $CRIT"
    journalctl -u "$SERVICE" --since "$SINCE" --no-pager | grep -E "Traceback|ERROR|CRITICAL" | tail -5
fi

# 4. Сессии на месте
if [ -f /opt/neuro-scraper-pro/sessions/system_session.session ]; then
    log "системная сессия на месте"
else
    bad "файл системной сессии отсутствует"
fi

# 5. Хвост логов для визуальной проверки
log "---- последние $JOURNAL_LINES строк лога ----"
journalctl -u "$SERVICE" -n "$JOURNAL_LINES" --no-pager

exit $FAIL
