"""
AutoClaw - Main Entry Point
Professional Telegram Audience Parser Bot
"""

import asyncio
import logging
import os
import sys
from datetime import datetime
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest

import config
import premium
from database import db
from handlers import admin_handlers, user_handlers
from handlers import help as help_handlers
from middlewares.subscription_middleware import SubscriptionMiddleware
from middlewares.throttle_middleware import CallbackThrottleMiddleware
from storage import SQLiteStorage
from utils.safe_edit import safe_edit

# Настройка логирования
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(sys.stdout),
        # Ротация логов: новый файл в полночь, храним 14 дней
        TimedRotatingFileHandler('bot.log', when='midnight', backupCount=14, encoding='utf-8')
    ]
)
logger = logging.getLogger(__name__)


# Глобальная переменная для фоновых задач
_background_tasks: set = set()


async def daily_backup_task():
    """Фоновая задача для ежедневного бэкапа БД в 03:00"""
    from datetime import timedelta

    while True:
        try:
            now = datetime.now()
            # Следующий запуск в 03:00
            next_run = now.replace(hour=3, minute=0, second=0, microsecond=0)
            if now >= next_run:
                next_run = next_run + timedelta(days=1)

            wait_seconds = (next_run - now).total_seconds()
            logger.info(f"Next backup scheduled in {wait_seconds / 3600:.1f} hours")
            await asyncio.sleep(wait_seconds)

            # Выполняем бэкап
            backup_path = await db.backup_database()
            if backup_path:
                logger.info(f"Daily backup completed: {backup_path}")
            else:
                logger.exception("Daily backup failed!")
        except asyncio.CancelledError:
            logger.info("Backup task cancelled")
            break
        except Exception as e:
            logger.error(f"Backup task error: {e}")
            await asyncio.sleep(3600)  # Подождать час при ошибке


async def setup_bot_commands(bot: Bot):
    """Команды в меню Telegram (кнопка «Меню» слева от поля ввода)."""
    from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault

    # Команды для всех пользователей
    user_commands = [
        BotCommand(command="start", description="🏠 Главное меню"),
        BotCommand(command="help", description="❓ Помощь"),
        BotCommand(command="id", description="🆔 Мой Telegram ID"),
        BotCommand(command="cancel", description="❌ Отменить действие"),
    ]
    await bot.set_my_commands(user_commands, scope=BotCommandScopeDefault())

    # Расширенный набор для администратора (добавляется /admin)
    admin_commands = [BotCommand(command="admin", description="👑 Админ-панель"), *user_commands]
    try:
        await bot.set_my_commands(
            admin_commands,
            scope=BotCommandScopeChat(chat_id=config.ADMIN_ID)
        )
    except Exception as e:
        logger.warning(f"Could not set admin commands: {e}")

    logger.info("Bot commands menu configured")


async def on_startup(bot: Bot):
    """Действия при запуске бота"""
    logger.info("Starting AutoClaw Bot...")

    # Инициализация базы данных
    await db.init_db()
    logger.info("Database initialized")

    # Создание директорий
    config.SESSIONS_DIR.mkdir(exist_ok=True)
    Path("reports").mkdir(exist_ok=True)
    Path("backups").mkdir(exist_ok=True)
    logger.info("Directories created")

    # Команды в меню Telegram
    await setup_bot_commands(bot)

    # Запуск фоновой задачи бэкапа
    backup_task = asyncio.create_task(daily_backup_task())
    _background_tasks.add(backup_task)
    backup_task.add_done_callback(_background_tasks.discard)

    logger.info("Bot started successfully!")


async def on_shutdown():
    """Действия при остановке бота"""
    logger.info("Shutting down AutoClaw Bot...")

    # Graceful shutdown: даём активным парсингам завершиться (до 30 секунд)
    from handlers.user_handlers import _active_parsings
    waited = 0.0
    while _active_parsings and waited < 30.0:
        logger.info(f"Waiting for {len(_active_parsings)} active parsing(s) to finish...")
        await asyncio.sleep(1.0)
        waited += 1.0
    if _active_parsings:
        logger.warning(f"Forced shutdown with {len(_active_parsings)} parsing(s) still active")

    # Отменяем фоновые задачи
    for task in _background_tasks:
        task.cancel()

    # Закрываем соединение с БД
    await db.close()

    logger.info("Bot stopped")


async def on_error(event, bot: Bot = None):
    """Глобальный обработчик необработанных ошибок.

    Логирует исключение и старается вежливо уведомить пользователя, чтобы
    бот не «зависал» молча. event — aiogram ErrorEvent.
    """
    logger.error(f"Unhandled exception: {event.exception}", exc_info=event.exception)

    update = getattr(event, "update", None)
    if update is None:
        return True

    text = f"{premium.tg('danger')} <b>Произошла ошибка.</b> Попробуйте ещё раз или вернитесь в меню."
    try:
        from keyboards import get_main_menu
        if getattr(update, "callback_query", None):
            cq = update.callback_query
            try:
                await cq.answer("⚠️ Произошла ошибка", show_alert=True)
            except Exception:
                logger.debug("Non-critical operation failed (ignored)", exc_info=True)
            if cq.message:
                # Подменяем текущее сообщение, а не копим стопку новых
                try:
                    await safe_edit(cq.message, text, reply_markup=get_main_menu())
                except TelegramBadRequest:
                    # медиа-сообщение (например, QR) текстом не редактируется
                    try:
                        await cq.message.delete()
                    except Exception:
                        logger.debug("Non-critical operation failed (ignored)", exc_info=True)
                    await cq.message.answer(text, reply_markup=get_main_menu())
        elif getattr(update, "message", None):
            await update.message.answer(text, reply_markup=get_main_menu())
    except Exception as notify_err:
        logger.debug(f"Could not notify user about error: {notify_err}")

    # Возвращаем True — ошибка обработана, бот продолжает работу
    return True


def acquire_single_instance_lock():
    """Эксклюзивный lock на время работы процесса (борьба с двойным запуском).

    Два экземпляра бота на одной машине открывают одни и те же .session-файлы
    Telethon и ломают друг другу SQLite ("database is locked") и polling.

    Возвращает файловый дескриптор lock-файла, если lock взят;
    None — если платформа без fcntl (локальная разработка на Windows);
    бросает RuntimeError, если бот уже запущен.
    """
    try:
        import fcntl
    except ImportError:
        return None

    lock_path = config.BASE_DIR / "bot.lock"
    # Lock fd must stay open for the process lifetime — no context manager.
    fd = open(lock_path, "w")  # noqa: SIM115
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as err:
        fd.close()
        raise RuntimeError(
            "Bot is already running (bot.lock is held). "
            "Остановите существующий процесс: systemctl stop neuro-scraper"
        ) from err
    fd.write(str(os.getpid()))
    fd.flush()
    return fd


async def main():
    """Главная функция запуска бота"""
    lock_fd = acquire_single_instance_lock()
    if lock_fd is None:
        logger.info("fcntl недоступен — single-instance lock пропущен (dev-окружение)")

    try:
        await _run_bot()
    finally:
        if lock_fd is not None:
            try:
                import fcntl
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except Exception:
                logger.debug("Non-critical operation failed (ignored)", exc_info=True)
            lock_fd.close()


async def _run_bot():
    """Основной запуск бота (вызывается из main после взятия lock)"""

    # Создание бота и диспетчера
    bot = Bot(
        token=config.BOT_TOKEN,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML
        )
    )

    # FSM хранилище — персистентное (переживает рестарт бота)
    storage = SQLiteStorage(config.FSM_DB_PATH)
    dp = Dispatcher(storage=storage)

    # Регистрация роутеров (admin первый - приоритет для админских команд)
    dp.include_router(admin_handlers.router)
    dp.include_router(help_handlers.router)
    dp.include_router(user_handlers.router)

    # Throttle от двойных нажатий (раньше проверки подписки — гасим дубли первыми)
    dp.callback_query.middleware(CallbackThrottleMiddleware())

    # Регистрация middleware проверки подписки на канал
    dp.message.middleware(SubscriptionMiddleware())
    dp.callback_query.middleware(SubscriptionMiddleware())

    # Регистрация глобального обработчика ошибок
    dp.errors.register(on_error)

    # Регистрация startup/shutdown функций
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    # Запуск бота
    try:
        logger.info("Starting polling...")
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types()
        )
    except Exception as e:
        logger.error(f"Error during polling: {e}")
        # Аварийное завершение должно давать ненулевой код возврата:
        # иначе systemd (Restart=always) не перезапустит упавший процесс
        raise
    finally:
        await storage.close()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user (Ctrl+C)")
    except Exception:
        logger.exception("Fatal error:")
        sys.exit(1)
