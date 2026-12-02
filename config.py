"""
Configuration module for AutoClaw Bot
Loads environment variables and provides application settings
"""

import os
from pathlib import Path

from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Base directory
BASE_DIR = Path(__file__).parent

# Telegram Bot Configuration
BOT_TOKEN = os.getenv("BOT_TOKEN")
if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN не найден в переменных окружения")

# Admin Configuration
ADMIN_ID = int(os.environ["ADMIN_ID"])

# Telethon API Credentials
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")

if not API_ID or not API_HASH:
    raise ValueError("API_ID и API_HASH должны быть установлены в переменных окружения")

# Support Link
SUPPORT_LINK = os.getenv("SUPPORT_LINK", "https://t.me/NeuroCash_Support_Bot")

# Обязательный канал для подписки (проверяется middleware).
# Значения по умолчанию сохранены для обратной совместимости — переопределяйте в .env.
SUBSCRIPTION_CHANNEL_ID = int(os.getenv("SUBSCRIPTION_CHANNEL_ID", "-1002443306268"))
SUBSCRIPTION_CHANNEL_LINK = os.getenv("SUBSCRIPTION_CHANNEL_LINK", "https://t.me/Novopoltsev_Pavel")

# Database Configuration
DATABASE_PATH = BASE_DIR / os.getenv("DATABASE_PATH", "database.db")

# FSM Storage (персистентное хранилище состояний — переживает рестарт)
FSM_DB_PATH = BASE_DIR / os.getenv("FSM_DB_PATH", "fsm.db")

# Session Storage
SESSIONS_DIR = BASE_DIR / os.getenv("SESSIONS_DIR", "sessions")
SESSIONS_DIR.mkdir(exist_ok=True)

# Parsing Configuration
PARSING_DELAY_MIN = 0.5  # Minimum delay between requests (seconds)
PARSING_DELAY_MAX = 2.0  # Maximum delay between requests (seconds)
PARSING_BATCH_SIZE = 50  # Размер пачки сообщений между паузами (антидетект)

# Лимиты сбора (выбираются кнопками 200/300/500)
MAX_POSTS_LIMIT = 500  # Максимум последних сообщений/участников за парсинг
POSTS_LIMIT_OPTIONS = (200, 300, 500)

# Bio-запросы (GetFullUserRequest): не более 12 в минуту на аккаунт — защита от бана
BIO_REQUESTS_PER_MINUTE = 12

# Telethon reliability
MAX_FLOOD_WAIT = 300        # Макс. ожидание FloodWait (сек), дольше — прерываем
MAX_RECONNECT_ATTEMPTS = 3  # Попытки переподключения клиента

# QR-вход с 2FA (облачный пароль запрашивается в чате после скана)
QR_2FA_TIMEOUT = 600        # Сколько ждём пароль от пользователя (сек)
QR_2FA_MAX_ATTEMPTS = 3     # Попыток ввода пароля до отмены

# Каталоги чатов и каналов (внешние источники)
CATALOG_LIMIT = 200            # Максимум записей за один сбор
CATALOG_PAGE_DELAY = 1.0       # Пауза между страницами/запросами (сек)
MAX_QUERY_WORDS = 5            # Максимум слов в поисковом запросе
TGSTAT_API_TOKEN = os.getenv("TGSTAT_API_TOKEN", "")  # api.tgstat.ru (платный)
VK_API_TOKEN = os.getenv("VK_API_TOKEN", "")          # api.vk.com (нужен токен)

# UI
PROGRESS_UPDATE_INTERVAL = 3.0  # Мин. интервал обновления прогресс-бара (сек)

# Time filters (days)
TIME_FILTERS = {
    "day": 1,
    "3days": 3,
    "week": 7,
    "month": 30,
    "3months": 90
}

# Telethon Client Settings
DEVICE_MODEL = "Desktop"
SYSTEM_VERSION = "Windows 10"
APP_VERSION = "1.0"

# System session (for admin/public parsing)
SYSTEM_SESSION_NAME = "system_session"
SYSTEM_SESSION_PATH = SESSIONS_DIR / f"{SYSTEM_SESSION_NAME}.session"

# Логотип бота (картинка в /start)
LOGO_PATH = BASE_DIR / "assets" / "autoclaw_logo.png"
