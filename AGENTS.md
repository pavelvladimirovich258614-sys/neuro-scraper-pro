# AGENTS.md — NeuroScraper Pro

Боевой Telegram-бот парсер аудитории (@Paul_AutoClawbot). Актуальное состояние и
журнал контрольных точек — [CHECKPOINTS.md](CHECKPOINTS.md), статус «что готово /
что дальше» — [PROGRESS.md](PROGRESS.md) и [progress.json](progress.json),
история изменений — [CHANGELOG.md](CHANGELOG.md).

## Стек (не менять без обоснования)

- Python 3.12, aiogram 3.34 (бот), Telethon 1.46 (MTProto-парсинг), tenacity, aiolimiter.
- SQLite: единое соединение WAL + Lock; FSM — персистентный `storage/sqlite_storage.py`.
- Официальный репо Telethon — Codeberg (`codeberg.org/Lonami/Telethon`); GitHub-зеркало архивировано — не ссылаться на него.

## Структура

- `main.py` — точка входа (Bot, Dispatcher, роутеры, middleware, flock-гард).
- `config.py` — все настройки/секреты из `.env`; секреты в код не хардкодить и в чат не выводить.
- `services/telethon_core.py` — ядро парсинга: per-session locks, кэш клиентов, QR-логин, self-exclusion, FloodWait/aiolimiter.
- `handlers/` — user_handlers (парсинг, «Мои Чаты», QR-добавление аккаунта), admin_handlers, help.
- `utils/excel_generator.py` — Excel (Участники/Администраторы/Raw/Statistics) + TXT.
- `premium.py` — премиум-эмодзи (Bot API 9.4); `keyboards.py` — стили кнопок: только `primary`/`success`/`danger` (`secondary` отвергается Bot API 10.5).

## Проверки перед коммитом

```bash
pytest -q        # 47 тестов, должны быть зелёными
ruff check .     # 0 находок (конфиг в pyproject.toml)
```

- Live-тесты на сервере — только одноразовые скрипты из `/tmp`, с копией сессии
  (SQLite backup API), пока бот работает: два процесса на один `.session` дают
  `database is locked`.

## Деплой (только по явной команде пользователя)

- Сервер: `root@31.207.45.139` (ключ `~/.ssh/ozon_ads_vps_ed25519`), каталог
  `/opt/neuro-scraper-pro`, systemd-юнит `neuro-scraper` (CET).
- Порядок: `scp` изменённых файлов → `systemctl restart neuro-scraper` →
  проверить лог (`journalctl -u neuro-scraper -n 50`).
- Рестарт бота убивает незавершённые QR-авторизации — не рестартовать, пока
  пользователь ждёт сканирования.
- Пуш в GitHub и деплой — отдельным подтверждением, не по инерции.
