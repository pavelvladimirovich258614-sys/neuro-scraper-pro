"""
User Handlers Module
Handles all user interactions, FSM states, and parsing logic
"""

import asyncio
import contextlib
import html
import io
import logging
import time

import qrcode
from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    FSInputFile,
    InputMediaPhoto,
    Message,
)

import config
import keyboards
import premium
from database import db
from services.telethon_core import telethon_core
from utils.excel_generator import excel_generator

logger = logging.getLogger(__name__)

# Минимальный интервал между обновлениями прогресса (секунды) — из config
PROGRESS_UPDATE_INTERVAL = config.PROGRESS_UPDATE_INTERVAL

# Реестр пользователей с активным парсингом — не даём одному юзеру запускать
# два парсинга одновременно (иначе конкурируют за одну сессию и путают FSM).
_active_parsings: set = set()

router = Router()


# ===== ОБЩИЕ ХЕЛПЕРЫ ЗАВЕРШЕНИЯ ПАРСИНГА =====

async def _record_parsing(user_id: int, target_link: str, parse_type: str,
                          time_filter, result) -> None:
    """Записать парсинг в историю (общее для всех режимов).

    Доступ регулируется только подпиской на канал (middleware), лимиты убраны.
    """
    await db.add_parsing_history(
        user_id=user_id,
        target_link=target_link,
        parse_type=parse_type,
        time_filter=time_filter,
        users_found=len(result.users),
        admins_found=len(result.admins)
    )


# ===== ПРОВЕРКА ПОДПИСКИ НА КАНАЛ =====

async def check_subscription(bot, user_id: int, skip_cache: bool = False) -> bool:
    """Проверяет подписку пользователя на обязательный канал.

    Делегирует в единую функцию is_user_subscribed (общий TTL-кэш + Telegram
    API + синхронизация БД), чтобы хендлеры и middleware использовали одну и ту
    же логику. skip_cache=True форсирует проверку через API (минуя кэш).
    """
    from middlewares.subscription_middleware import is_user_subscribed
    return await is_user_subscribed(bot, user_id, force=skip_cache)


# FSM States
class AddAccountStates(StatesGroup):
    """Состояния для добавления аккаунта (QR-авторизация)"""
    waiting_for_qr = State()
    waiting_for_2fa = State()  # облачный пароль запрошен после скана QR


class ParsingStates(StatesGroup):
    """Состояния для парсинга"""
    select_time_filter = State()
    select_session = State()
    enter_link = State()
    parsing = State()
    # Новые состояния для Advanced Features
    select_chat_mode = State()  # Выбор режима парсинга чата
    select_dialog = State()  # Выбор чата из "Мои чаты"
    parsing_settings = State()  # Настройки перед парсингом
    enter_limit = State()  # Ввод лимита вручную
    enter_custom_posts = State()  # Ввод количества постов (до 500)
    select_dialog_mode = State()  # Выбор режима парсинга диалога (участники/активные)


class JoinChatStates(StatesGroup):
    """Состояния для вступления в чат"""
    enter_link = State()


class CatalogStates(StatesGroup):
    """Состояния для каталогов чатов и каналов"""
    enter_query = State()  # ввод поискового запроса


# Команда /start
@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    """Обработчик команды /start"""
    await state.clear()

    user_id = message.from_user.id
    username = message.from_user.username
    first_name = message.from_user.first_name
    last_name = message.from_user.last_name

    # Создаем или обновляем пользователя в БД
    user = await db.get_user(user_id)

    if not user:
        await db.create_user(user_id, username, first_name, last_name)
    else:
        await db.update_user_activity(user_id)

    # ===== ПРОВЕРКА ПОДПИСКИ НА КАНАЛ =====
    is_subscribed = await check_subscription(message.bot, user_id)

    if not is_subscribed:
        # Пользователь НЕ подписан - показываем сообщение с просьбой подписаться
        user_name = first_name or username or "Пользователь"
        subscribe_text = f"""
{premium.tg("group")} <b><u>{html.escape(user_name)}</u></b>, для того чтобы пользоваться ботом подпишись на канал

{premium.tg("channel")} Подпишитесь на наш канал, чтобы получить доступ ко всем функциям бота.
"""
        try:
            await message.answer_photo(
                FSInputFile(config.LOGO_PATH),
                caption=subscribe_text,
                reply_markup=keyboards.get_subscription_check_menu(),
                parse_mode="HTML"
            )
        except Exception:
            await message.answer(
                subscribe_text,
                reply_markup=keyboards.get_subscription_check_menu(),
                parse_mode="HTML"
            )
        return  # Прерываем выполнение, не показываем главное меню

    # ===== ПОЛЬЗОВАТЕЛЬ ПОДПИСАН - показываем главное меню =====
    welcome_text = f"""
{premium.tg("rocket")} <b><u>AutoClaw</u></b>

{premium.tg("chart")} <i>Профессиональный парсер аудитории Telegram</i>

<blockquote expandable>{premium.tg("chart")} <b>Парсинг каналов</b> — комментаторы из постов
{premium.tg("group")} <b>Парсинг чатов</b> — участники и активные
{premium.tg("list")} <b>Мои Чаты</b> — парсинг закрытых групп
{premium.tg("premium")} <b>Умная выгрузка</b> — 4 файла (админы, премиум, обычные, полный отчёт)
{premium.tg("settings")} <b>Фильтры:</b> день / неделя / месяц / 3 месяца
{premium.tg("success")} <b>Многоаккаунтность</b> — свои Telegram аккаунты</blockquote>

{premium.tg("channel")} <b>Доступ:</b> пока вы подписаны на канал
{premium.tg("danger")} <i>Отписались — доступ к парсеру сразу закрывается</i>

{premium.tg("success")} <i>Выберите действие в меню ниже:</i>
"""

    try:
        await message.answer_photo(
            FSInputFile(config.LOGO_PATH),
            caption=welcome_text,
            reply_markup=keyboards.get_main_menu(),
            parse_mode="HTML"
        )
    except Exception:
        # Логотип недоступен — отправляем текстом
        await message.answer(
            welcome_text,
            reply_markup=keyboards.get_main_menu(),
            parse_mode="HTML"
        )


# ===== CALLBACK ДЛЯ ПРОВЕРКИ ПОДПИСКИ =====

@router.callback_query(F.data == "check_subscription")
async def check_subscription_callback(callback: CallbackQuery):
    """Обработчик кнопки 'Проверить подписку'"""
    user_id = callback.from_user.id

    # Очищаем кэш middleware для этого пользователя
    from middlewares.subscription_middleware import clear_subscription_cache
    clear_subscription_cache(user_id)

    # Проверяем подписку напрямую (skip_cache=True)
    is_subscribed = await check_subscription(callback.bot, user_id, skip_cache=True)

    if is_subscribed:
        # Пользователь подписан - показываем главное меню
        await callback.message.edit_text(
            f"""
{premium.tg("rocket")} <b><u>AutoClaw</u></b>

{premium.tg("chart")} <i>Профессиональный парсер аудитории Telegram</i>

<blockquote expandable>{premium.tg("chart")} <b>Парсинг каналов</b> — комментаторы из постов
{premium.tg("group")} <b>Парсинг чатов</b> — участники и активные
{premium.tg("list")} <b>Мои Чаты</b> — парсинг закрытых групп
{premium.tg("premium")} <b>Умная выгрузка</b> — 4 файла (админы, премиум, обычные, полный отчёт)
{premium.tg("settings")} <b>Фильтры:</b> день / неделя / месяц / 3 месяца
{premium.tg("success")} <b>Многоаккаунтность</b> — свои Telegram аккаунты</blockquote>

{premium.tg("channel")} <b>Доступ:</b> пока вы подписаны на канал
{premium.tg("danger")} <i>Отписались — доступ к парсеру сразу закрывается</i>

{premium.tg("success")} <i>Выберите действие в меню ниже:</i>
""",
            reply_markup=keyboards.get_main_menu(),
            parse_mode="HTML"
        )
        await callback.answer(f"{premium.tg('success')} Подписка подтверждена!")
    else:
        # Пользователь НЕ подписан
        await callback.message.edit_text(
            f"{premium.tg('danger')} <b><u>Вы не подписаны на канал</u></b>\n\n"
            f"{premium.tg('channel')} Подпишитесь на канал и нажмите кнопку проверки снова.",
            reply_markup=keyboards.get_not_subscribed_menu(),
            parse_mode="HTML"
        )
        await callback.answer("❌ Вы не подписаны на канал", show_alert=True)


# Главное меню
@router.callback_query(F.data == "back_to_main")
async def back_to_main(callback: CallbackQuery, state: FSMContext):
    """Возврат в главное меню"""
    await state.clear()
    await callback.message.edit_text(
        f"{premium.tg('back')} <b><u>Главное меню</u></b>\n\n"
        f"{premium.tg('success')} <i>Выберите действие:</i>",
        reply_markup=keyboards.get_main_menu(),
        parse_mode="HTML"
    )
    await callback.answer()


# ===== ДОБАВЛЕНИЕ АККАУНТА =====

# ===== ДОБАВЛЕНИЕ АККАУНТА: QR-АВТОРИЗАЦИЯ =====
# Флоу как в официальном Telegram: бот показывает QR, пользователь сканирует
# его через Настройки → Устройства → Связать устройство. QR обновляется
# автоматически, пока пользователь не отсканирует или не отменит.

# Сколько раз обновляем QR (токен живёт ~30с, 12 попыток ≈ 6 минут на сканирование)
QR_MAX_ATTEMPTS = 12

# Активные QR-авторизации: {user_id: asyncio.Task} — одна на пользователя
_qr_login_tasks: dict[int, asyncio.Task] = {}

# Очереди облачных паролей 2FA: {user_id: asyncio.Queue} — хендлер сообщения
# кладёт пароль, фоновый QR-цикл забирает (FSM-хранилище не сериализуемо).
_qr_password_inputs: dict[int, asyncio.Queue] = {}


def _qr_caption() -> str:
    """Подпись под QR-кодом."""
    return (
        f"{premium.tg('plus')} <b><u>Добавление аккаунта</u></b>\n\n"
        f"{premium.tg('settings')} Отсканируйте QR-код в Telegram:\n"
        f"<blockquote>Настройки → Устройства → Связать устройство</blockquote>\n\n"
        f"{premium.tg('list')} Код обновляется автоматически, не нужно ничего вводить.\n"
        f"{premium.tg('danger')} <i>QR-код одноразовый — не пересылайте его никому.</i>"
    )


async def _cancel_qr_login(user_id: int) -> None:
    """Отменить активную QR-авторизацию пользователя (если была)."""
    task = _qr_login_tasks.pop(user_id, None)
    if task and not task.done():
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


async def _edit_qr_caption(bot: Bot, chat_id: int, message_id: int,
                           caption: str, reply_markup=None) -> bool:
    """Безопасно поменять подпись у сообщения с QR (его могли удалить)."""
    try:
        await bot.edit_message_caption(
            chat_id=chat_id,
            message_id=message_id,
            caption=caption,
            reply_markup=reply_markup,
            parse_mode="HTML"
        )
        return True
    except Exception as e:
        logger.warning(f"QR caption edit failed: {e}")
        return False


def _render_qr_bytes(url: str) -> bytes:
    """PNG-байты QR-кода из tg://login URL."""
    buf = io.BytesIO()
    qrcode.make(url).save(buf, format="PNG")
    return buf.getvalue()


async def _rerender_qr(bot: Bot, chat_id: int, message_id: int, url: str) -> bool:
    """Заменить QR-картинку в сообщении (edit_media, подпись обновляем)."""
    try:
        await bot.edit_message_media(
            chat_id=chat_id,
            message_id=message_id,
            media=InputMediaPhoto(
                media=BufferedInputFile(_render_qr_bytes(url), filename="qr.png"),
                caption=_qr_caption(),
                parse_mode="HTML"
            ),
            reply_markup=keyboards.get_cancel_button()
        )
        return True
    except TelegramBadRequest as e:
        # Токен не изменился (редкий случай) — QR ещё валиден, это не ошибка
        if "message is not modified" in str(e):
            return True
        logger.warning(f"QR media edit failed: {e}")
        return False
    except Exception as e:
        logger.warning(f"QR media edit failed: {e}")
        return False


async def _handle_2fa_password(bot: Bot, user_id: int, chat_id: int, message_id: int,
                               session_name: str, state: FSMContext) -> bool:
    """Спросить облачный пароль 2FA и завершить QR-вход. True — аккаунт добавлен.

    Пароль приходит из _qr_password_inputs (хендлер waiting_for_2fa) и сразу
    удаляется из чата. Клиент QR-сессии остаётся подключённым до успеха.
    """
    queue = _qr_password_inputs.setdefault(user_id, asyncio.Queue())
    remaining = config.QR_2FA_MAX_ATTEMPTS

    while remaining > 0:
        await _edit_qr_caption(
            bot, chat_id, message_id,
            f"{premium.tg('settings')} <b><u>Облачный пароль (2FA)</u></b>\n\n"
            f"На аккаунте включена двухфакторная защита — Telegram требует пароль "
            f"после подтверждения QR-кода.\n\n"
            f"{premium.tg('list')} Пришлите пароль следующим сообщением.\n"
            f"{premium.tg('danger')} <i>Сообщение с паролем будет удалено сразу после проверки.</i>",
            reply_markup=keyboards.get_cancel_button()
        )
        await state.set_state(AddAccountStates.waiting_for_2fa)

        try:
            password = await asyncio.wait_for(queue.get(), timeout=config.QR_2FA_TIMEOUT)
        except TimeoutError:
            await _edit_qr_caption(
                bot, chat_id, message_id,
                f"{premium.tg('danger')} <b><u>Время на ввод пароля истекло</u></b>\n\n"
                f"Нажмите «Отмена» и добавьте аккаунт заново.",
                reply_markup=keyboards.get_cancel_button()
            )
            await state.clear()
            return False

        ok, status, phone = await telethon_core.complete_qr_login_password(session_name, password)

        if ok:
            await db.save_user_session(user_id, phone, session_name)
            await _edit_qr_caption(
                bot, chat_id, message_id,
                f"{premium.tg('success')} <b><u>Аккаунт успешно добавлен!</u></b>\n\n"
                f"{premium.tg('list')} Номер: <code>{html.escape(phone or 'неизвестен')}</code>\n\n"
                f"Теперь вы можете использовать этот аккаунт для парсинга закрытых чатов.",
                reply_markup=keyboards.get_main_menu()
            )
            await state.clear()
            return True

        remaining -= 1
        if status == "WRONG_PASSWORD" and remaining > 0:
            await _edit_qr_caption(
                bot, chat_id, message_id,
                f"{premium.tg('danger')} <b><u>Неверный пароль</u></b>\n\n"
                f"{premium.tg('list')} Осталось попыток: <b>{remaining}</b>. Пришлите пароль ещё раз.",
                reply_markup=keyboards.get_cancel_button()
            )
            continue

        await _edit_qr_caption(
            bot, chat_id, message_id,
            f"{premium.tg('danger')} <b><u>Ошибка авторизации</u></b>\n\n"
            f"{html.escape(str(status))}\n\n"
            f"Нажмите «Отмена» и попробуйте ещё раз.",
            reply_markup=keyboards.get_cancel_button()
        )
        await state.clear()
        return False

    await _edit_qr_caption(
        bot, chat_id, message_id,
        f"{premium.tg('danger')} <b><u>Попытки пароля исчерпаны</u></b>\n\n"
        f"Нажмите «Отмена» и добавьте аккаунт заново.",
        reply_markup=keyboards.get_cancel_button()
    )
    await state.clear()
    return False


async def _qr_login_loop(bot: Bot, user_id: int, chat_id: int, message_id: int,
                         session_name: str, state: FSMContext, qr) -> None:
    """Фоновый цикл QR-авторизации: ждёт сканирование, обновляет код, завершает вход."""
    success = False
    try:
        for _attempt in range(1, QR_MAX_ATTEMPTS + 1):
            # Ждём до естественного истечения токена QR (~30с): после истечения
            # recreate() гарантированно выдаёт новый токен
            ok, status, phone = await telethon_core.finish_qr_login(session_name, qr)

            if ok:
                success = True
                await db.save_user_session(user_id, phone, session_name)
                await _edit_qr_caption(
                    bot, chat_id, message_id,
                    f"{premium.tg('success')} <b><u>Аккаунт успешно добавлен!</u></b>\n\n"
                    f"{premium.tg('list')} Номер: <code>{html.escape(phone or 'неизвестен')}</code>\n\n"
                    f"Теперь вы можете использовать этот аккаунт для парсинга закрытых чатов.",
                    reply_markup=keyboards.get_main_menu()
                )
                await state.clear()
                return

            if status == "PASSWORD_NEEDED":
                # 2FA: клиент QR-сессии остаётся подключённым; спрашиваем
                # облачный пароль в чате и завершаем вход. success=True
                # отменяет abort в finally — сессия уже авторизована.
                success = await _handle_2fa_password(
                    bot, user_id, chat_id, message_id, session_name, state
                )
                return

            if status != "TIMEOUT":
                # Ошибка Telethon/API (не таймаут) — показываем и прекращаем
                await _edit_qr_caption(
                    bot, chat_id, message_id,
                    f"{premium.tg('danger')} <b><u>Ошибка авторизации</u></b>\n\n"
                    f"{html.escape(str(status))}\n\n"
                    f"Нажмите «Отмена» и попробуйте ещё раз.",
                    reply_markup=keyboards.get_cancel_button()
                )
                await state.clear()
                return

            # TIMEOUT — токен протух: выпускаем новый и перерисовываем QR
            try:
                await qr.recreate()
            except Exception:
                logger.exception(f"QR recreate failed for {session_name}:")
                await _edit_qr_caption(
                    bot, chat_id, message_id,
                    f"{premium.tg('danger')} <b><u>Не удалось обновить QR-код</u></b>\n\n"
                    f"Нажмите «Отмена» и попробуйте ещё раз.",
                    reply_markup=keyboards.get_cancel_button()
                )
                await state.clear()
                return

            if not await _rerender_qr(bot, chat_id, message_id, qr.url):
                # Сообщение удалили/потеряли — прекращаем цикл
                await state.clear()
                return

        # Попытки исчерпаны (~5 минут сканирования)
        await _edit_qr_caption(
            bot, chat_id, message_id,
            f"{premium.tg('danger')} <b><u>QR-код истёк</u></b>\n\n"
            f"Нажмите «Отмена» и добавьте аккаунт заново.",
            reply_markup=keyboards.get_cancel_button()
        )
        await state.clear()
    finally:
        _qr_login_tasks.pop(user_id, None)
        _qr_password_inputs.pop(user_id, None)
        if not success:
            # Незавершённая авторизация: отключаем клиента и удаляем пустой .session
            try:
                await telethon_core.abort_qr_login(session_name)
            except Exception as e:
                logger.warning(f"QR abort cleanup failed for {session_name}: {e}")


@router.message(AddAccountStates.waiting_for_2fa)
async def receive_2fa_password(message: Message, state: FSMContext):
    """Принять облачный пароль 2FA: удалить сообщение и передать в QR-цикл."""
    queue = _qr_password_inputs.get(message.from_user.id)
    # Пароль не должен оставаться в чате — удаляем независимо от того,
    # жив ли QR-процесс
    with contextlib.suppress(Exception):
        await message.delete()
    if queue is None:
        await state.clear()
        await message.answer(
            f"{premium.tg('danger')} QR-сессия не активна. Начните заново: "
            f"«Добавить аккаунт» в главном меню.",
            reply_markup=keyboards.get_main_menu()
        )
        return
    queue.put_nowait(message.text or "")


@router.callback_query(F.data == "add_account")
async def start_add_account(callback: CallbackQuery, state: FSMContext):
    """Начало добавления аккаунта: показываем QR-код"""
    user_id = callback.from_user.id
    await state.set_state(AddAccountStates.waiting_for_qr)

    # Гасим прошлый QR-процесс этого пользователя, если он ещё жив
    await _cancel_qr_login(user_id)

    session_name = f"user_{user_id}_{int(time.time())}"

    ok, qr, msg = await telethon_core.start_qr_login(session_name)

    if not ok:
        await state.clear()
        await callback.message.edit_text(
            f"{premium.tg('danger')} <b>Ошибка:</b> {html.escape(str(msg))}",
            reply_markup=keyboards.get_cancel_button(),
            parse_mode="HTML"
        )
        await callback.answer()
        return

    if msg == "ALREADY_AUTHORIZED":
        # Свежая сессия не может быть авторизована; защитный вариант —
        # сохраняем как есть и сообщаем об успехе
        await db.save_user_session(user_id, None, session_name)
        await callback.message.edit_text(
            f"{premium.tg('success')} <b><u>Аккаунт успешно добавлен!</u></b>\n\n"
            f"Сессия восстановлена. Можно парсить закрытые чаты.",
            reply_markup=keyboards.get_main_menu(),
            parse_mode="HTML"
        )
        await state.clear()
        await callback.answer()
        return

    # Показываем QR как фото
    try:
        photo_msg = await callback.message.answer_photo(
            BufferedInputFile(_render_qr_bytes(qr.url), filename="qr.png"),
            caption=_qr_caption(),
            reply_markup=keyboards.get_cancel_button(),
            parse_mode="HTML"
        )
    except Exception as e:
        logger.error(f"QR photo send failed: {e}")
        await state.clear()
        await telethon_core.abort_qr_login(session_name)
        await callback.message.edit_text(
            f"{premium.tg('danger')} <b>Не удалось показать QR-код.</b> Попробуйте ещё раз.",
            reply_markup=keyboards.get_cancel_button(),
            parse_mode="HTML"
        )
        await callback.answer()
        return

    # Фоновый цикл: сканирование / обновление QR / завершение
    task = asyncio.create_task(_qr_login_loop(
        callback.bot, user_id, photo_msg.chat.id, photo_msg.message_id,
        session_name, state, qr
    ))
    _qr_login_tasks[user_id] = task
    await callback.answer()



# Мои аккаунты
@router.callback_query(F.data == "my_accounts")
async def show_my_accounts(callback: CallbackQuery):
    """Показать список аккаунтов пользователя"""
    user_id = callback.from_user.id
    sessions = await db.get_user_sessions(user_id)

    if not sessions:
        text = f"""
{premium.tg("list")} <b><u>Мои аккаунты</u></b>

{premium.tg("danger")} У вас пока нет добавленных аккаунтов.

{premium.tg("settings")} <b>Зачем добавлять аккаунт?</b>
Для парсинга закрытых чатов, в которых состоит ваш аккаунт.

{premium.tg("plus")} <i>Нажмите кнопку ниже, чтобы добавить аккаунт:</i>
"""
    else:
        text = f"{premium.tg('list')} <b><u>Ваши аккаунты ({len(sessions)})</u></b>\n\n"
        for idx, session in enumerate(sessions, 1):
            text += f"  {idx}. <code>{session['phone_number']}</code>\n"

        text += "\n<i>Нажмите на номер для управления</i>"

    await callback.message.edit_text(
        text,
        reply_markup=keyboards.get_my_accounts_menu(sessions),
        parse_mode="HTML"
    )
    await callback.answer()


# Просмотр конкретного аккаунта
@router.callback_query(F.data.startswith("view_account_"))
async def view_account(callback: CallbackQuery):
    """Просмотр информации об аккаунте"""
    session_name = callback.data.replace("view_account_", "")
    user_id = callback.from_user.id

    # Получаем сессии пользователя
    sessions = await db.get_user_sessions(user_id)
    session_info = None
    for s in sessions:
        if s["session_name"] == session_name:
            session_info = s
            break

    if not session_info:
        await callback.answer("❌ Аккаунт не найден", show_alert=True)
        return

    phone = session_info["phone_number"]
    created = session_info.get("created_at", "N/A")

    text = f"""
{premium.tg("list")} <b><u>Информация об аккаунте</u></b>

<blockquote>{premium.tg("list")} Номер: <code>{phone}</code>
{premium.tg("settings")} Добавлен: {created[:10] if created != "N/A" else "N/A"}
{premium.tg("success")} Статус: Активен</blockquote>

<b>Действия:</b>
"""

    await callback.message.edit_text(
        text,
        reply_markup=keyboards.get_account_actions_menu(session_name, phone),
        parse_mode="HTML"
    )
    await callback.answer()


# Удаление аккаунта - запрос подтверждения
@router.callback_query(F.data.startswith("delete_session_"))
async def delete_session_confirm(callback: CallbackQuery):
    """Запрос подтверждения удаления аккаунта"""
    session_name = callback.data.replace("delete_session_", "")
    user_id = callback.from_user.id

    # Получаем информацию о сессии
    sessions = await db.get_user_sessions(user_id)
    phone = "неизвестно"
    for s in sessions:
        if s["session_name"] == session_name:
            phone = s["phone_number"]
            break

    text = f"""
{premium.tg("danger")} <b><u>Подтверждение удаления</u></b>

Вы уверены, что хотите удалить аккаунт?

{premium.tg("list")} Номер: <code>{phone}</code>

<b>Внимание:</b> После удаления для повторного добавления потребуется заново ввести код из Telegram.
"""

    await callback.message.edit_text(
        text,
        reply_markup=keyboards.get_confirm_delete_menu(session_name),
        parse_mode="HTML"
    )
    await callback.answer()


# Подтверждение удаления аккаунта
@router.callback_query(F.data.startswith("confirm_delete_"))
async def confirm_delete_session(callback: CallbackQuery):
    """Удалить аккаунт после подтверждения"""
    session_name = callback.data.replace("confirm_delete_", "")
    user_id = callback.from_user.id

    # Удаляем сессию из БД
    await db.deactivate_session(session_name)

    # Удаляем файл сессии
    await telethon_core.delete_session(session_name)

    await callback.message.edit_text(
        f"{premium.tg('success')} <b><u>Аккаунт успешно удалён!</u></b>\n\n"
        "Теперь вы можете добавить его заново при необходимости.",
        parse_mode="HTML"
    )

    # Показываем обновлённый список
    sessions = await db.get_user_sessions(user_id)
    await callback.message.answer(
        f"{premium.tg('list')} <b><u>Мои аккаунты</u></b>",
        reply_markup=keyboards.get_my_accounts_menu(sessions),
        parse_mode="HTML"
    )
    await callback.answer()


# ===== ВСТУПЛЕНИЕ В ЧАТ/КАНАЛ =====

@router.callback_query(F.data == "join_chat_menu")
async def join_chat_menu(callback: CallbackQuery, state: FSMContext):
    """Меню вступления в чат - выбор аккаунта"""
    user_id = callback.from_user.id
    sessions = await db.get_user_sessions(user_id)

    if not sessions:
        await callback.answer("❌ Сначала добавьте аккаунт!", show_alert=True)
        return

    await callback.message.edit_text(
        f"{premium.tg('group')} <b><u>Вступление в чат/канал</u></b>\n\n"
        f"{premium.tg('success')} <i>Выберите аккаунт, с которого нужно вступить:</i>\n\n"
        f"{premium.tg('settings')} <i>Аккаунт автоматически присоединится к указанной группе/каналу по ссылке.</i>",
        reply_markup=keyboards.get_join_chat_session_menu(sessions),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data.startswith("join_with_"))
async def join_with_account(callback: CallbackQuery, state: FSMContext):
    """Выбран аккаунт для вступления"""
    session_name = callback.data.replace("join_with_", "")

    await state.update_data(join_session_name=session_name)

    await callback.message.edit_text(
        f"{premium.tg('target')} <b><u>Ссылка на чат/канал</u></b>\n\n"
        f"{premium.tg('settings')} <b>Поддерживаемые форматы:</b>\n"
        f"<blockquote>{premium.tg('success')} https://t.me/channel_name — публичный\n"
        f"{premium.tg('success')} https://t.me/+ABC123xyz — приватный\n"
        f"{premium.tg('success')} https://t.me/joinchat/ABC123 — старый формат\n"
        f"{premium.tg('success')} @channel_name</blockquote>\n\n"
        f"{premium.tg('settings')} <i>Аккаунт автоматически вступит в указанный чат.</i>",
        reply_markup=keyboards.get_cancel_button(),
        parse_mode="HTML"
    )
    await state.set_state(JoinChatStates.enter_link)
    await callback.answer()


@router.message(JoinChatStates.enter_link)
async def process_join_link(message: Message, state: FSMContext):
    """Обработка ссылки для вступления"""
    link = message.text.strip()
    data = await state.get_data()
    session_name = data.get("join_session_name")

    if not session_name:
        await message.answer(
            f"{premium.tg('danger')} Ошибка: аккаунт не выбран. Начните заново.",
            reply_markup=keyboards.get_main_menu()
        )
        await state.clear()
        return

    # Валидация ссылки
    if not any(x in link for x in ["t.me/", "@"]):
        await message.answer(
            "❌ <b>Неверный формат ссылки!</b>\n\n"
            "Отправьте корректную ссылку на чат/канал.",
            reply_markup=keyboards.get_cancel_button(),
            parse_mode="HTML"
        )
        return

    wait_msg = await message.answer("⏳ Вступаем в чат...")

    success, msg, chat_title = await telethon_core.join_chat(session_name, link)

    await wait_msg.delete()

    if success:
        title_text = f"\n{premium.tg('target')} Название: <b>{html.escape(str(chat_title))}</b>" if chat_title else ""
        await message.answer(
            f"{premium.tg('success')} <b>{msg}</b>{title_text}\n\n"
            f"Теперь вы можете парсить этот чат, выбрав этот аккаунт.",
            reply_markup=keyboards.get_main_menu(),
            parse_mode="HTML"
        )
    else:
        await message.answer(
            f"{premium.tg('danger')} <b><u>Не удалось вступить</u></b>\n\n{html.escape(str(msg))}",
            reply_markup=keyboards.get_main_menu(),
            parse_mode="HTML"
        )

    await state.clear()


# ===== ПАРСИНГ КАНАЛОВ =====

@router.callback_query(F.data == "channel_menu")
async def show_channel_menu(callback: CallbackQuery, state: FSMContext):
    """Показать меню выбора режима парсинга каналов"""
    await callback.message.edit_text(
        f"{premium.tg('chart')} <b><u>Парсинг каналов</u></b>\n\n"
        f"{premium.tg('settings')} <i>Выберите режим парсинга:</i>",
        reply_markup=keyboards.get_channel_parsing_menu(),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "parse_channel_posts")
async def start_parse_channel_posts(callback: CallbackQuery, state: FSMContext):
    """Начало парсинга последних постов канала"""
    await state.update_data(parse_type="channel_posts", parsing_mode="multiple")
    await callback.message.edit_text(
        f"{premium.tg('chart')} <b><u>Парсинг последних постов</u></b>\n\n"
        f"{premium.tg('settings')} <i>Выберите временной фильтр активности:</i>",
        reply_markup=keyboards.get_time_filter_menu(),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "parse_channel_single")
async def start_parse_channel_single(callback: CallbackQuery, state: FSMContext):
    """Начало парсинга конкретного поста"""
    await state.update_data(parse_type="channel_single", parsing_mode="single")
    await callback.message.edit_text(
        f"{premium.tg('target')} <b><u>Парсинг конкретного поста</u></b>\n\n"
        f"{premium.tg('settings')} <i>Выберите временной фильтр активности:</i>",
        reply_markup=keyboards.get_time_filter_menu(),
        parse_mode="HTML"
    )
    await callback.answer()


# ===== ПАРСИНГ ЧАТОВ (Обновлённый с новыми режимами) =====

@router.callback_query(F.data == "parse_chat")
async def start_parse_chat(callback: CallbackQuery, state: FSMContext):
    """Начало парсинга чата - показываем выбор режима"""

    await state.update_data(parse_type="chat")
    await callback.message.edit_text(
        f"{premium.tg('group')} <b><u>Парсинг чатов (группы)</u></b>\n\n"
        f"{premium.tg('settings')} <i>Выберите режим парсинга:</i>\n\n"
        f"{premium.tg('group')} <b>Участники (список)</b> — полный список членов группы\n"
        f"{premium.tg('danger')} <i>Может быть скрыт настройками чата</i>\n\n"
        f"{premium.tg('chart')} <b>Активные (кто писал)</b> — те, кто отправлял сообщения\n"
        f"{premium.tg('success')} <i>Работает всегда, если есть доступ к чату</i>\n\n"
        f"{premium.tg('list')} <b>Мои Чаты</b> — выбрать из ваших групп",
        reply_markup=keyboards.get_chat_parsing_mode_menu(),
        parse_mode="HTML"
    )
    await state.set_state(ParsingStates.select_chat_mode)
    await callback.answer()


# Выбор режима "Парсить Участников"
@router.callback_query(F.data == "chat_mode_members", ParsingStates.select_chat_mode)
async def chat_mode_members(callback: CallbackQuery, state: FSMContext):
    """Режим парсинга участников группы"""
    await state.update_data(chat_mode="members")
    await callback.message.edit_text(
        f"{premium.tg('group')} <b><u>Парсинг участников</u></b>\n\n"
        f"{premium.tg('settings')} <i>Выберите временной фильтр:</i>",
        reply_markup=keyboards.get_time_filter_menu(),
        parse_mode="HTML"
    )
    await callback.answer()


# Выбор режима "Парсить Активных"
@router.callback_query(F.data == "chat_mode_active", ParsingStates.select_chat_mode)
async def chat_mode_active(callback: CallbackQuery, state: FSMContext):
    """Режим парсинга активных пользователей: сутки / 3 дня / 7 дней"""
    await state.update_data(chat_mode="active")
    await callback.message.edit_text(
        f"{premium.tg('chart')} <b><u>Парсинг активных</u></b>\n\n"
        f"{premium.tg('settings')} <i>За какой период собрать тех, кто писал в чат:</i>",
        reply_markup=keyboards.get_active_time_menu(),
        parse_mode="HTML"
    )
    await callback.answer()


# Выбор режима "Мои Чаты"
@router.callback_query(F.data == "chat_mode_dialogs", ParsingStates.select_chat_mode)
async def chat_mode_dialogs(callback: CallbackQuery, state: FSMContext):
    """Режим выбора из своих чатов"""
    user_id = callback.from_user.id

    # Получаем сессии пользователя
    sessions = await db.get_user_sessions(user_id)

    if not sessions:
        await callback.message.edit_text(
            f"{premium.tg('danger')} <b><u>Нет добавленных аккаунтов</u></b>\n\n"
            f"Для использования функции «Мои Чаты» нужно добавить свой Telegram аккаунт.\n\n"
            f"{premium.tg('plus')} Нажмите «Добавить аккаунт» в главном меню.",
            reply_markup=keyboards.get_back_button(),
            parse_mode="HTML"
        )
        await callback.answer()
        return

    # Используем первую активную сессию
    session_name = sessions[0]["session_name"]
    await state.update_data(session_name=session_name, chat_mode="dialogs")

    await callback.message.edit_text(
        f"{premium.tg('settings')} Загружаем список ваших чатов...",
        parse_mode="HTML"
    )

    # Получаем диалоги
    success, msg, dialogs = await telethon_core.get_user_dialogs(session_name, limit=20)

    if not success or not dialogs:
        await callback.message.edit_text(
            f"{premium.tg('danger')} <b><u>Не удалось загрузить чаты</u></b>\n\n{html.escape(msg)}",
            reply_markup=keyboards.get_back_button(),
            parse_mode="HTML"
        )
        await callback.answer()
        return

    await state.update_data(dialogs=dialogs)

    await callback.message.edit_text(
        f"{premium.tg('list')} <b><u>Ваши чаты</u></b>\n\n"
        f"{premium.tg('success')} <i>Выберите чат для парсинга:</i>",
        reply_markup=keyboards.get_dialogs_menu(dialogs),
        parse_mode="HTML"
    )
    await state.set_state(ParsingStates.select_dialog)
    await callback.answer()


# Выбор конкретного диалога
@router.callback_query(F.data.startswith("dialog_"), ParsingStates.select_dialog)
async def select_dialog_for_parsing(callback: CallbackQuery, state: FSMContext):
    """Выбран конкретный чат из списка диалогов"""
    chat_id = int(callback.data.replace("dialog_", ""))

    data = await state.get_data()
    dialogs = data.get("dialogs", [])

    # Находим название чата
    chat_title = "Чат"
    for dialog in dialogs:
        if dialog.get("id") == chat_id:
            chat_title = dialog.get("title", "Чат")
            break

    await state.update_data(
        selected_chat_id=chat_id,
        selected_chat_title=chat_title,
        # Настройки по умолчанию
        parse_bio=False,
        detect_gender=False,
        parse_limit=config.MAX_POSTS_LIMIT
    )

    # Показываем меню режима парсинга (участники / активные за период)
    await callback.message.edit_text(
        f"{premium.tg('target')} <b><u>Чат выбран</u></b>\n\n"
        f"{premium.tg('group')} Чат: <b>{html.escape(chat_title)}</b>\n\n"
        f"{premium.tg('settings')} <i>Что собираем:</i>",
        reply_markup=keyboards.get_dialog_mode_menu(),
        parse_mode="HTML"
    )
    await state.set_state(ParsingStates.select_dialog_mode)
    await callback.answer()


# Выбор режима парсинга диалога (Мои Чаты)
@router.callback_query(F.data.startswith("dmode_"), ParsingStates.select_dialog_mode)
async def select_dialog_mode(callback: CallbackQuery, state: FSMContext):
    """Выбран режим: участники или активные за период"""
    mode = callback.data.replace("dmode_", "")  # members | active_1 | active_3 | active_7

    if mode == "members":
        await state.update_data(chat_mode="members", time_filter=None, time_days=None)
    else:
        _, _, days_str = callback.data.partition("dmode_active_")
        try:
            days = max(1, min(7, int(days_str)))
        except ValueError:
            days = 1
        await state.update_data(chat_mode="active", time_filter=f"{days}d", time_days=days)

    data = await state.get_data()
    chat_title = data.get("selected_chat_title", "Чат")

    await callback.message.edit_text(
        f"{premium.tg('settings')} <b><u>Настройки парсинга</u></b>\n\n"
        f"{premium.tg('target')} Чат: <b>{html.escape(chat_title)}</b>\n\n"
        f"{premium.tg('settings')} <i>Настройте параметры и нажмите «Начать»:</i>",
        reply_markup=keyboards.get_parsing_settings_menu(
            parse_bio=data.get("parse_bio", False),
            detect_gender=data.get("detect_gender", False),
            limit=data.get("parse_limit", config.MAX_POSTS_LIMIT)
        ),
        parse_mode="HTML"
    )
    await state.set_state(ParsingStates.parsing_settings)
    await callback.answer()


# Переключатели настроек
@router.callback_query(F.data == "toggle_bio", ParsingStates.parsing_settings)
async def toggle_bio_setting(callback: CallbackQuery, state: FSMContext):
    """Переключить парсинг био"""
    data = await state.get_data()
    current = data.get("parse_bio", False)
    new_value = not current
    await state.update_data(parse_bio=new_value)

    chat_title = data.get("selected_chat_title", "Чат")

    # Предупреждение о скорости
    warning = ""
    if new_value:
        warning = f"\n\n{premium.tg('danger')} <i>Парсинг био замедляет процесс (задержки 0.5-1.5 сек)</i>"

    await callback.message.edit_text(
        f"{premium.tg('settings')} <b><u>Настройки парсинга</u></b>\n\n"
        f"{premium.tg('target')} Чат: <b>{html.escape(chat_title)}</b>{warning}\n\n"
        f"{premium.tg('settings')} <i>Настройте параметры и нажмите «Начать»:</i>",
        reply_markup=keyboards.get_parsing_settings_menu(
            parse_bio=new_value,
            detect_gender=data.get("detect_gender", False),
            limit=data.get("parse_limit", config.MAX_POSTS_LIMIT)
        ),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "toggle_gender", ParsingStates.parsing_settings)
async def toggle_gender_setting(callback: CallbackQuery, state: FSMContext):
    """Переключить определение пола"""
    data = await state.get_data()
    current = data.get("detect_gender", False)
    new_value = not current
    await state.update_data(detect_gender=new_value)

    chat_title = data.get("selected_chat_title", "Чат")

    await callback.message.edit_text(
        f"{premium.tg('settings')} <b><u>Настройки парсинга</u></b>\n\n"
        f"{premium.tg('target')} Чат: <b>{html.escape(chat_title)}</b>\n\n"
        f"{premium.tg('settings')} <i>Настройте параметры и нажмите «Начать»:</i>",
        reply_markup=keyboards.get_parsing_settings_menu(
            parse_bio=data.get("parse_bio", False),
            detect_gender=new_value,
            limit=data.get("parse_limit", config.MAX_POSTS_LIMIT)
        ),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "set_limit", ParsingStates.parsing_settings)
async def set_limit_prompt(callback: CallbackQuery, state: FSMContext):
    """Запрос ввода лимита"""
    await callback.message.edit_text(
        f"{premium.tg('chart')} <b><u>Установка лимита</u></b>\n\n"
        f"{premium.tg('settings')} Введите количество последних постов для парсинга\n"
        f"(любое число от 1 до {config.MAX_POSTS_LIMIT}) или выберите кнопкой:\n\n"
        f"{premium.tg('success')} <i>Кнопки: 200 / 300 / 500.</i>",
        parse_mode="HTML"
    )

    await callback.message.answer(
        f"{premium.tg('success')} Введите число или нажмите кнопку:",
        reply_markup=keyboards.get_limit_input_keyboard()
    )

    await state.set_state(ParsingStates.enter_limit)
    await callback.answer()


@router.message(ParsingStates.enter_limit)
async def process_limit_input(message: Message, state: FSMContext):
    """Обработка ввода лимита"""
    text = message.text.strip()

    # Быстрый выбор кнопкой (200/300/500)
    if text.isdigit() and int(text) in config.POSTS_LIMIT_OPTIONS:
        limit = int(text)
    else:
        try:
            limit = int(text)
            if limit <= 0 or limit > config.MAX_POSTS_LIMIT:
                await message.answer(
                    f"{premium.tg('danger')} Ошибка: Введите число от 1 до {config.MAX_POSTS_LIMIT}.",
                    reply_markup=keyboards.get_limit_input_keyboard()
                )
                return
        except ValueError:
            await message.answer(
                f"{premium.tg('danger')} Ошибка: Введите число от 1 до {config.MAX_POSTS_LIMIT}.",
                reply_markup=keyboards.get_limit_input_keyboard()
            )
            return

    await state.update_data(parse_limit=limit)

    # Убираем reply клавиатуру
    await message.answer(
        f"{premium.tg('success')} Лимит установлен: <b>{limit}</b>",
        reply_markup=keyboards.get_remove_keyboard()
    )

    # Возвращаемся к настройкам
    data = await state.get_data()
    chat_title = data.get("selected_chat_title", "Чат")

    await message.answer(
        f"{premium.tg('settings')} <b><u>Настройки парсинга</u></b>\n\n"
        f"{premium.tg('target')} Чат: <b>{html.escape(chat_title)}</b>\n\n"
        f"{premium.tg('settings')} <i>Настройте параметры и нажмите «Начать»:</i>",
        reply_markup=keyboards.get_parsing_settings_menu(
            parse_bio=data.get("parse_bio", False),
            detect_gender=data.get("detect_gender", False),
            limit=limit
        ),
        parse_mode="HTML"
    )
    await state.set_state(ParsingStates.parsing_settings)


# Начать парсинг с настройками (для "Мои Чаты")
@router.callback_query(F.data == "start_parsing_with_settings", ParsingStates.parsing_settings)
async def start_parsing_with_settings(callback: CallbackQuery, state: FSMContext):
    """Запуск парсинга с выбранными настройками (только для 'Мои Чаты')"""
    user_id = callback.from_user.id
    data = await state.get_data()

    chat_id = data.get("selected_chat_id")
    session_name = data.get("session_name")
    parse_bio = data.get("parse_bio", False)
    detect_gender = data.get("detect_gender", False)
    parse_limit = data.get("parse_limit", config.MAX_POSTS_LIMIT)

    # Проверяем наличие данных для "Мои Чаты" flow
    if not chat_id:
        # Может быть это обычный flow с link - перенаправляем
        link = data.get("link")
        if link:
            logger.warning(f"[start_parsing_with_settings] Redirecting to start_parsing, link found: {link}")
            # Вызываем правильный хэндлер напрямую
            await start_parsing(callback, state)
            return

        await callback.message.edit_text(
            f"{premium.tg('danger')} Ошибка: сессия истекла. Начните заново из главного меню.",
            reply_markup=keyboards.get_main_menu(),
            parse_mode="HTML"
        )
        await state.clear()
        await callback.answer()
        return

    if not session_name:
        # Пробуем получить сессию автоматически
        session_name, _ = telethon_core.get_smart_session(user_id)
        await state.update_data(session_name=session_name)

    # Guard: не запускаем второй параллельный парсинг для того же пользователя
    if user_id in _active_parsings:
        await callback.answer(
            "⏳ У вас уже идёт парсинг. Дождитесь его завершения.",
            show_alert=True
        )
        return

    _active_parsings.add(user_id)
    # Индикатор очереди: если сессия занята другим парсингом — предупреждаем
    if telethon_core.is_session_busy(session_name):
        prep_text = (
            f"{premium.tg('settings')} <b><u>В очереди...</u></b>\n\n"
            "Эта сессия сейчас занята другим парсингом. "
            "Ваш запустится автоматически, как только освободится."
        )
    else:
        prep_text = (
            f"{premium.tg('rocket')} <b><u>Начинаем парсинг...</u></b>\n\n"
            f"{premium.tg('settings')} Подготовка..."
        )
    progress_msg = await callback.message.edit_text(prep_text, parse_mode="HTML")

    last_update_time = [0.0]
    last_text = [""]

    async def progress_callback(scanned, total, users_found, status: str | None = None):
        current_time = time.time()
        if current_time - last_update_time[0] < PROGRESS_UPDATE_INTERVAL:
            return

        status_line = f"\n\n{premium.tg('danger')} {status}" if status else ""
        new_text = (
            f"{premium.tg('rocket')} <b><u>Парсинг в процессе...</u></b>\n\n"
            f"{premium.tg('chart')} Просканировано: <b>{scanned}</b>\n"
            f"{premium.tg('group')} Найдено пользователей: <b>{users_found}</b>"
            f"{status_line}\n\n"
            f"{premium.tg('settings')} <i>Пожалуйста, подождите...</i>"
        )

        if new_text == last_text[0]:
            return

        try:
            await progress_msg.edit_text(new_text, parse_mode="HTML")
            last_update_time[0] = current_time
            last_text[0] = new_text
        except Exception:
            logger.debug("Non-critical operation failed (ignored)", exc_info=True)

    try:
        # Роутинг по режиму, выбранному в меню диалога
        chat_mode = data.get("chat_mode", "active")
        time_days = data.get("time_days")

        if chat_mode == "members":
            # Список всех участников (GetParticipants) — работает и для
            # приватных групп, где аккаунт пользователя состоит в чате
            result = await telethon_core.parse_chat_participants(
                session_name=session_name,
                chat_ref=chat_id,
                max_users=parse_limit,
                parse_bio=parse_bio,
                detect_gender=detect_gender,
                progress_callback=progress_callback
            )
        else:
            # Активные участники: собираем по сообщениям за окно time_days
            result = await telethon_core.parse_chat_by_id(
                session_name=session_name,
                chat_id=chat_id,
                max_messages=parse_limit,
                time_filter_days=time_days,
                parse_bio=parse_bio,
                detect_gender=detect_gender,
                progress_callback=progress_callback
            )

        if result.errors:
            error_text = "\n".join(result.errors)
            await progress_msg.edit_text(
                f"{premium.tg('danger')} <b><u>Ошибка парсинга</u></b>\n\n{html.escape(error_text)}",
                reply_markup=keyboards.get_main_menu(),
                parse_mode="HTML"
            )
            await state.clear()
            await callback.answer()
            return

        # Генерируем выгрузку (Excel + TXT)
        await progress_msg.edit_text(f"{premium.tg('settings')} Создаём отчёты...", parse_mode="HTML")

        excel_path, txt_path = excel_generator.generate_reports(
            result,
            parse_type="chat_dialogs",
            time_filter=data.get("time_filter"),
            include_bio=parse_bio,
            include_gender=detect_gender
        )

        if not excel_path or not txt_path:
            await progress_msg.edit_text(
                f"{premium.tg('danger')} Ошибка при создании отчётов",
                reply_markup=keyboards.get_main_menu(),
                parse_mode="HTML"
            )
            await state.clear()
            await callback.answer()
            return

        # Пишем историю парсинга
        await _record_parsing(user_id, f"dialog:{chat_id}", "chat_dialogs", None, result)

        # Отправляем файлы
        await progress_msg.edit_text(f"{premium.tg('rocket')} Отправляем файлы...", parse_mode="HTML")

        # Excel (админы отделены и выделены)
        await callback.message.answer_document(
            FSInputFile(excel_path),
            caption=f"{premium.tg('chart')} <b><u>Excel отчёт</u></b>\n\n"
                    f"{premium.tg('group')} Найдено пользователей: <b>{len(result.users)}</b>\n"
                    f"{premium.tg('premium')} Администраторов: <b>{len(result.admins)}</b>\n"
                    f"{premium.tg('star')} Premium: <b>{len([u for u in result.users if u.is_premium])}</b>",
            parse_mode="HTML"
        )

        # TXT (админы в самом верху)
        await callback.message.answer_document(
            FSInputFile(txt_path),
            caption=f"{premium.tg('list')} <b><u>Список юзернеймов</u></b>\n\n"
                    f"<i>{premium.tg('premium')} Админы в самом верху файла!</i>",
            parse_mode="HTML"
        )

        # Итоговое сообщение
        premium_count = len([u for u in result.users if u.is_premium])

        await progress_msg.edit_text(
            f"{premium.tg('success')} <b><u>Парсинг завершён!</u></b>\n\n"
            f"<blockquote>{premium.tg('target')} Цель: <b>{html.escape(str(result.target_title))}</b>\n"
            f"{premium.tg('group')} Пользователей: <b>{len(result.users)}</b>\n"
            f"{premium.tg('premium')} Администраторов: <b>{len(result.admins)}</b>\n"
            f"{premium.tg('premium')} Premium: <b>{premium_count}</b>\n"
            f"{premium.tg('settings')} Время: <b>{round(result.parsing_time, 2)}</b> сек</blockquote>",
            parse_mode="HTML"
        )

        await callback.message.answer(
            f"{premium.tg('back')} <b><u>Главное меню</u></b>\n\n"
        f"{premium.tg('success')} <i>Выберите следующее действие:</i>",
            reply_markup=keyboards.get_main_menu(),
            parse_mode="HTML"
        )

        # Удаляем файлы
        try:
            excel_path.unlink()
            txt_path.unlink()
        except Exception:
            logger.debug("Non-critical operation failed (ignored)", exc_info=True)

    except Exception as e:
        logger.error(f"Parsing error: {e}")
        await progress_msg.edit_text(
            f"{premium.tg('danger')} <b>Ошибка:</b> {html.escape(str(e))}",
            reply_markup=keyboards.get_main_menu(),
            parse_mode="HTML"
        )
    finally:
        # Снимаем флаг активного парсинга в любом случае
        _active_parsings.discard(user_id)

    await state.clear()
    await callback.answer()


# Обработчик скрытых участников - переключение на парсинг активных
@router.callback_query(F.data == "parse_active_instead")
async def parse_active_instead(callback: CallbackQuery, state: FSMContext):
    """Переключиться на парсинг активных вместо участников"""
    data = await state.get_data()
    link = data.get("link")

    if link:
        # Если ссылка уже есть - сразу парсим активных
        await state.update_data(chat_mode="active")
        await callback.message.edit_text(
            "💬 <b>Переключаемся на парсинг активных...</b>\n\n"
            "За какой период собрать тех, кто писал в чат:",
            reply_markup=keyboards.get_active_time_menu(),
            parse_mode="HTML"
        )
    else:
        # Если ссылки нет - запрашиваем
        await state.update_data(chat_mode="active")
        await callback.message.edit_text(
            "💬 <b>Парсинг активных</b>\n\n"
            "Выберите временной фильтр:",
            reply_markup=keyboards.get_time_filter_menu(),
            parse_mode="HTML"
        )
    await callback.answer()


# Выбор временного фильтра
@router.callback_query(F.data.startswith("time_"))
async def select_time_filter(callback: CallbackQuery, state: FSMContext):
    """Выбор временного фильтра -> переход к выбору аккаунта"""
    time_key = callback.data.split("_", 1)[1]

    # Обработка "За всё время" - запрос количества постов
    if time_key == "alltime":
        await state.update_data(time_filter="alltime", time_days=None)
        await callback.message.edit_text(
            f"{premium.tg('premium')} <b><u>Парсинг за всё время</u></b>\n\n"
            f"{premium.tg('settings')} Введите количество последних постов "
            f"(не более {config.MAX_POSTS_LIMIT}).\n\n"
            f"{premium.tg('danger')} <i>Учитывайте, что сервисные сообщения тоже считаются!</i>",
            reply_markup=keyboards.get_cancel_button(),
            parse_mode="HTML"
        )
        await callback.message.answer(
            f"{premium.tg('success')} Быстрый выбор:",
            reply_markup=keyboards.get_posts_limit_menu()
        )
        await state.set_state(ParsingStates.enter_custom_posts)
        await callback.answer()
        return

    time_days = config.TIME_FILTERS.get(time_key)

    await state.update_data(
        time_filter=time_key,
        time_days=time_days
    )

    user_id = callback.from_user.id

    # 🧠 Smart Session Selection - автоматический выбор лучшей сессии
    session_name, is_user_session = telethon_core.get_smart_session(user_id)

    # Сохраняем сессию и инициализируем опции
    await state.update_data(
        session_name=session_name,
        is_user_session=is_user_session,
        parse_bio=False,
        detect_gender=False
    )

    # Информируем пользователя какая сессия будет использована
    if is_user_session:
        session_info = f"{premium.tg('success')} Используется ваш аккаунт (доступ к приватным чатам)"
    else:
        session_info = f"{premium.tg('danger')} Используется системный аккаунт (только публичные)"

    data = await state.get_data()
    parse_type = data.get("parse_type", "channel_posts")

    # ШАГ 2: Запрос ссылки (ПЕРЕД настройками!)
    if parse_type == "channel_posts":
        link_prompt = (
            f"{premium.tg('target')} <b><u>Ссылка на канал</u></b>\n\n"
            f"{premium.tg('chart')} Бот спарсит последние посты и соберёт комментаторов.\n\n"
            f"<blockquote>{premium.tg('success')} https://t.me/channel_name\n"
            f"{premium.tg('success')} @channel_name</blockquote>\n\n"
            f"{premium.tg('settings')} {session_info}"
        )
    elif parse_type == "channel_single":
        link_prompt = (
            f"{premium.tg('target')} <b><u>Ссылка на пост</u></b>\n\n"
            f"{premium.tg('settings')} Формат: https://t.me/channel_name/123\n\n"
            f"{premium.tg('settings')} {session_info}"
        )
    else:
        link_prompt = (
            f"{premium.tg('group')} <b><u>Ссылка на чат</u></b>\n\n"
            f"<blockquote>{premium.tg('success')} https://t.me/chat_name\n"
            f"{premium.tg('success')} @chat_name</blockquote>\n\n"
            f"{premium.tg('settings')} {session_info}"
        )

    await callback.message.edit_text(
        link_prompt,
        reply_markup=keyboards.get_cancel_button(),
        parse_mode="HTML"
    )
    await state.set_state(ParsingStates.enter_link)
    await callback.answer()


# Обработка ввода количества постов (для "За всё время")
@router.message(ParsingStates.enter_custom_posts)
async def process_custom_posts(message: Message, state: FSMContext):
    """Обработка ввода количества постов"""
    text = message.text.strip()

    # Валидация
    if not text.isdigit():
        await message.answer(
            f"{premium.tg('danger')} Введите число от 1 до {config.MAX_POSTS_LIMIT}.",
            reply_markup=keyboards.get_cancel_button(),
            parse_mode="HTML"
        )
        return

    count = int(text)

    # Автоматическое ограничение до MAX_POSTS_LIMIT с предупреждением
    warning_msg = ""
    if count > config.MAX_POSTS_LIMIT:
        warning_msg = (
            f"\n\n{premium.tg('danger')} <i>Лимит ограничен {config.MAX_POSTS_LIMIT} сообщениями. "
            f"Ваш ввод ({count}) сокращён до {config.MAX_POSTS_LIMIT}.</i>"
        )
        count = config.MAX_POSTS_LIMIT
    elif count < 1:
        await message.answer(
            f"{premium.tg('danger')} <b>Минимум 1 пост.</b>\n\nВведите число от 1 до {config.MAX_POSTS_LIMIT}.",
            reply_markup=keyboards.get_cancel_button(),
            parse_mode="HTML"
        )
        return

    # Сохраняем max_posts
    await state.update_data(max_posts=count)

    user_id = message.from_user.id

    # 🧠 Smart Session Selection - автоматический выбор лучшей сессии
    session_name, is_user_session = telethon_core.get_smart_session(user_id)

    await state.update_data(
        session_name=session_name,
        is_user_session=is_user_session,
        parse_bio=False,
        detect_gender=False
    )

    # Информируем пользователя какая сессия будет использована
    if is_user_session:
        session_info = f"{premium.tg('success')} Используется ваш аккаунт (доступ к приватным чатам)"
    else:
        session_info = f"{premium.tg('danger')} Используется системный аккаунт (только публичные)"


    # ШАГ 2: Запрос ссылки (ПЕРЕД настройками!)
    await message.answer(
        f"{premium.tg('success')} Будет спарсено до <b>{count}</b> постов.{warning_msg}\n\n"
        f"{premium.tg('target')} <b><u>Теперь отправьте ссылку на канал</u></b>\n\n"
        f"<blockquote>{premium.tg('success')} https://t.me/channel_name\n"
        f"{premium.tg('success')} @channel_name</blockquote>\n\n"
        f"{premium.tg('settings')} {session_info}",
        reply_markup=keyboards.get_remove_keyboard(),
        parse_mode="HTML"
    )
    await state.set_state(ParsingStates.enter_link)


# Выбор сессии для парсинга
@router.callback_query(F.data.startswith("session_"), ParsingStates.select_session)
async def select_session(callback: CallbackQuery, state: FSMContext):
    """Выбор сессии для парсинга -> показываем опции Bio/Gender"""
    session_key = callback.data.replace("session_", "")

    session_name = config.SYSTEM_SESSION_NAME if session_key == "system" else session_key

    # Инициализируем опции парсинга (по умолчанию выключены)
    await state.update_data(
        session_name=session_name,
        parse_bio=False,
        detect_gender=False
    )


    # Показываем меню настроек перед парсингом
    await callback.message.edit_text(
        f"{premium.tg('settings')} <b><u>Настройки парсинга</u></b>\n\n"
        f"{premium.tg('success')} <i>Выберите дополнительные опции:</i>\n\n"
        f"{premium.tg('list')} <b>Парсить Био</b> — собирать описание профиля (медленнее)\n"
        f"{premium.tg('group')} <b>Определять Пол</b> — определение по имени",
        reply_markup=keyboards.get_parsing_options_menu(False, False),
        parse_mode="HTML"
    )
    await state.set_state(ParsingStates.parsing_settings)
    await callback.answer()


# Вспомогательная функция для формирования текста настроек
def _get_settings_text(link: str, is_user_session: bool, parse_bio: bool) -> str:
    """Формирует текст меню настроек"""
    session_info = f"{premium.tg('success')} Ваш аккаунт" if is_user_session else f"{premium.tg('danger')} Системный"
    bio_warning = f"\n\n{premium.tg('danger')} <i>Парсинг био увеличивает время работы!</i>" if parse_bio else ""

    return (
        f"{premium.tg('settings')} <b><u>Настройки парсинга</u></b>\n\n"
        f"{premium.tg('target')} <b>Цель:</b> <code>{html.escape(link)}</code>\n"
        f"{premium.tg('list')} <b>Сессия:</b> {session_info}\n\n"
        f"{premium.tg('success')} <i>Выберите опции:</i>"
        f"{bio_warning}"
    )


# Toggle: Парсить Био
@router.callback_query(F.data == "toggle_bio", ParsingStates.parsing_settings)
async def toggle_bio(callback: CallbackQuery, state: FSMContext):
    """Переключить опцию парсинга био"""
    data = await state.get_data()
    parse_bio = not data.get("parse_bio", False)
    detect_gender = data.get("detect_gender", False)
    link = data.get("link", "—")
    is_user_session = data.get("is_user_session", False)

    await state.update_data(parse_bio=parse_bio)

    await callback.message.edit_text(
        _get_settings_text(link, is_user_session, parse_bio),
        reply_markup=keyboards.get_parsing_options_menu(parse_bio, detect_gender),
        parse_mode="HTML"
    )
    await callback.answer()


# Toggle: Определять Пол
@router.callback_query(F.data == "toggle_gender", ParsingStates.parsing_settings)
async def toggle_gender(callback: CallbackQuery, state: FSMContext):
    """Переключить опцию определения пола"""
    data = await state.get_data()
    parse_bio = data.get("parse_bio", False)
    detect_gender = not data.get("detect_gender", False)
    link = data.get("link", "—")
    is_user_session = data.get("is_user_session", False)

    await state.update_data(detect_gender=detect_gender)

    await callback.message.edit_text(
        _get_settings_text(link, is_user_session, parse_bio),
        reply_markup=keyboards.get_parsing_options_menu(parse_bio, detect_gender),
        parse_mode="HTML"
    )
    await callback.answer()


# Ввод ссылки для парсинга -> показываем настройки
@router.message(ParsingStates.enter_link)
async def process_link_input(message: Message, state: FSMContext):
    """ШАГ 3: Получение ссылки -> переход к настройкам"""
    link = message.text.strip()

    # Базовая валидация ссылки
    if not link.startswith(("https://t.me/", "http://t.me/", "@", "t.me/")):
        await message.answer(
            f"{premium.tg('danger')} <b><u>Неверный формат ссылки</u></b>\n\n"
            f"{premium.tg('settings')} Отправьте ссылку в одном из форматов:\n"
            f"<blockquote>{premium.tg('success')} https://t.me/channel_name\n"
            f"{premium.tg('success')} @channel_name</blockquote>",
            reply_markup=keyboards.get_cancel_button(),
            parse_mode="HTML"
        )
        return

    # Сохраняем ссылку
    await state.update_data(link=link)

    data = await state.get_data()
    is_user_session = data.get("is_user_session", False)
    parse_bio = data.get("parse_bio", False)
    detect_gender = data.get("detect_gender", False)

    # Информация о сессии
    if is_user_session:
        session_info = f"{premium.tg('success')} Используется ваш аккаунт"
    else:
        session_info = f"{premium.tg('danger')} Используется системный аккаунт"

    # ШАГ 4: Показываем настройки с целевой ссылкой
    await message.answer(
        f"{premium.tg('settings')} <b><u>Настройки парсинга</u></b>\n\n"
        f"{premium.tg('target')} <b>Цель:</b> <code>{html.escape(link)}</code>\n"
        f"{premium.tg('list')} <b>Сессия:</b> {session_info}\n\n"
        f"{premium.tg('success')} <i>Выберите дополнительные опции:</i>",
        reply_markup=keyboards.get_parsing_options_menu(parse_bio, detect_gender),
        parse_mode="HTML"
    )
    await state.set_state(ParsingStates.parsing_settings)


# ШАГ 5: Запуск парсинга по кнопке "Начать"
@router.callback_query(F.data == "confirm_parsing_options", ParsingStates.parsing_settings)
async def start_parsing(callback: CallbackQuery, state: FSMContext):
    """Запуск парсинга после подтверждения настроек"""
    user_id = callback.from_user.id
    data = await state.get_data()

    link = data.get("link")
    if not link:
        await callback.message.edit_text(
            f"{premium.tg('danger')} Ссылка не найдена. Начните заново.",
            reply_markup=keyboards.get_main_menu(),
            parse_mode="HTML"
        )
        await state.clear()
        await callback.answer()
        return

    # Guard: не запускаем второй параллельный парсинг для того же пользователя
    if user_id in _active_parsings:
        await callback.answer(
            "⏳ У вас уже идёт парсинг. Дождитесь его завершения.",
            show_alert=True
        )
        return

    parse_type = data.get("parse_type", "channel_posts")
    time_filter = data.get("time_filter")
    time_days = data.get("time_days")
    session_name = data.get("session_name", config.SYSTEM_SESSION_NAME)
    is_user_session = data.get("is_user_session", False)
    parse_bio = data.get("parse_bio", False)
    detect_gender = data.get("detect_gender", False)
    max_posts = data.get("max_posts", 50)

    logger.debug(
        f"[StartParsing] user={user_id} session={session_name} "
        f"is_user={is_user_session} type={parse_type} link={link}"
    )

    _active_parsings.add(user_id)
    # Индикатор очереди: если сессия занята другим парсингом — предупреждаем
    if telethon_core.is_session_busy(session_name):
        prep_text = (
            f"{premium.tg('settings')} <b><u>В очереди...</u></b>\n\n"
            "Эта сессия сейчас занята другим парсингом. "
            "Ваш запустится автоматически, как только освободится."
        )
    else:
        prep_text = (
            f"{premium.tg('rocket')} <b><u>Начинаем парсинг...</u></b>\n\n"
            f"{premium.tg('settings')} Подготовка..."
        )
    progress_msg = await callback.message.edit_text(prep_text, parse_mode="HTML")
    await callback.answer()

    # Состояние для throttling обновлений прогресса
    last_update_time = [0.0]
    last_text = [""]

    async def progress_callback(scanned, total, users_found, status: str | None = None):
        current_time = time.time()
        if current_time - last_update_time[0] < PROGRESS_UPDATE_INTERVAL:
            return

        status_line = f"\n\n{premium.tg('danger')} {status}" if status else ""
        new_text = (
            f"{premium.tg('rocket')} <b><u>Парсинг в процессе...</u></b>\n\n"
            f"{premium.tg('chart')} Просканировано: <b>{scanned}</b>\n"
            f"{premium.tg('group')} Найдено пользователей: <b>{users_found}</b>"
            f"{status_line}\n\n"
            f"{premium.tg('settings')} <i>Пожалуйста, подождите...</i>"
        )

        if new_text == last_text[0]:
            return

        try:
            await progress_msg.edit_text(new_text, parse_mode="HTML")
            last_update_time[0] = current_time
            last_text[0] = new_text
        except TelegramRetryAfter as e:
            logger.warning(f"Progress update rate limited, waiting {e.retry_after}s")
            await asyncio.sleep(e.retry_after)
        except TelegramBadRequest as e:
            if "message is not modified" not in str(e):
                logger.warning(f"Progress update failed: {e}")
        except Exception as e:
            logger.debug(f"Progress update error: {e}")

    try:
        if parse_type == "channel_posts":
            # Парсинг последних постов канала
            result = await telethon_core.parse_channel_comments(
                session_name=session_name,
                channel_link=link,
                time_filter_days=time_days,
                max_posts=max_posts,
                parse_bio=parse_bio,
                detect_gender=detect_gender,
                progress_callback=progress_callback
            )
        elif parse_type == "channel_single":
            # Парсинг конкретного поста
            result = await telethon_core.parse_single_post(
                session_name=session_name,
                post_link=link,
                time_filter_days=time_days,
                parse_bio=parse_bio,
                detect_gender=detect_gender,
                progress_callback=progress_callback
            )
        else:
            # Парсинг чата - проверяем режим (members/active)
            chat_mode = data.get("chat_mode", "active")

            if chat_mode == "members":
                # Парсинг участников (GetParticipantsRequest)
                result = await telethon_core.parse_chat_participants(
                    session_name=session_name,
                    chat_link=link,
                    max_users=config.MAX_POSTS_LIMIT,
                    parse_bio=parse_bio,
                    detect_gender=detect_gender,
                    progress_callback=progress_callback
                )
            else:
                # Парсинг активных (по сообщениям)
                result = await telethon_core.parse_chat_members(
                    session_name=session_name,
                    chat_link=link,
                    time_filter_days=time_days,
                    parse_bio=parse_bio,
                    detect_gender=detect_gender,
                    progress_callback=progress_callback
                )

        # Проверка на ошибки
        if result.errors:
            error_text = "\n".join(result.errors)

            # Проверяем на скрытых участников
            if "HIDDEN_MEMBERS" in error_text:
                await progress_msg.edit_text(
                    f"{premium.tg('danger')} <b><u>Список участников скрыт настройками чата</u></b>\n\n"
                    "Администраторы этого чата скрыли список членов группы.\n\n"
                    f"{premium.tg('premium')} <b>Решение:</b>\n"
                    "Попробуйте режим <b>«Парсить Активных (по переписке)»</b> — "
                    "он соберёт всех, кто писал сообщения в чат.\n\n"
                    f"{premium.tg('success')} <i>Нажмите кнопку ниже:</i>",
                    reply_markup=keyboards.get_hidden_members_menu(),
                    parse_mode="HTML"
                )
                # Сохраняем ссылку для повторного парсинга
                await state.update_data(link=link, chat_mode="active")
                return

            # Проверяем на типичные ошибки и даём понятные советы
            is_user_session = data.get("is_user_session", False)

            if "not part of" in error_text or "Join the group" in error_text or "ChannelPrivate" in error_text:
                if is_user_session:
                    # У пользователя есть аккаунт, но он не состоит в чате
                    await progress_msg.edit_text(
                        f"{premium.tg('danger')} <b><u>Нет доступа к чату</u></b>\n\n"
                        "Ваш подключённый аккаунт не состоит в этом чате/группе.\n\n"
                        f"{premium.tg('premium')} <b>Решение:</b>\n"
                        "1️⃣ Вступите в этот чат с вашего аккаунта\n"
                        "2️⃣ Повторите попытку парсинга",
                        reply_markup=keyboards.get_main_menu(),
                        parse_mode="HTML"
                    )
                else:
                    # Системная сессия не имеет доступа
                    await progress_msg.edit_text(
                        f"{premium.tg('danger')} <b><u>Нет доступа к чату</u></b>\n\n"
                        "Это приватный чат/канал. Системная сессия не имеет к нему доступа.\n\n"
                        f"{premium.tg('premium')} <b>Решение:</b>\n"
                        "1️⃣ Нажмите <b>Добавить аккаунт</b> в главном меню\n"
                        "2️⃣ Добавьте аккаунт, который состоит в этом чате\n"
                        "3️⃣ Повторите попытку — бот автоматически использует ваш аккаунт",
                        reply_markup=keyboards.get_main_menu(),
                        parse_mode="HTML"
                    )
            elif "Cannot find any entity" in error_text or "No user has" in error_text:
                await progress_msg.edit_text(
                    f"{premium.tg('danger')} <b><u>Чат/канал не найден</u></b>\n\n"
                    "Проверьте правильность ссылки.\n\n"
                    f"{premium.tg('premium')} <b>Правильные форматы:</b>\n"
                    "• https://t.me/channel_name\n"
                    "• https://t.me/+ABC123xyz\n"
                    "• @channel_name",
                    reply_markup=keyboards.get_main_menu(),
                    parse_mode="HTML"
                )
            else:
                await progress_msg.edit_text(
                    f"{premium.tg('danger')} <b><u>Ошибка парсинга</u></b>\n\n{html.escape(error_text)}",
                    reply_markup=keyboards.get_main_menu(),
                    parse_mode="HTML"
                )
            await state.clear()
            return

        # Генерируем отчеты
        await progress_msg.edit_text(
            f"{premium.tg('settings')} Создаём отчёты...",
            parse_mode="HTML"
        )

        excel_path, txt_path = excel_generator.generate_reports(
            result,
            parse_type,
            time_filter
        )

        if not excel_path or not txt_path:
            await progress_msg.edit_text(
                f"{premium.tg('danger')} Ошибка при создании отчётов",
                reply_markup=keyboards.get_main_menu(),
                parse_mode="HTML"
            )
            await state.clear()
            return

        # Пишем историю парсинга
        await _record_parsing(user_id, link, parse_type, time_filter, result)

        # Отправляем файлы
        await progress_msg.edit_text(
            f"{premium.tg('rocket')} Отправляем файлы...",
            parse_mode="HTML"
        )

        # Excel
        await callback.message.answer_document(
            FSInputFile(excel_path),
            caption=f"{premium.tg('chart')} <b><u>Excel отчёт</u></b>\n\n"
                    f"{premium.tg('group')} Найдено пользователей: <b>{len(result.users)}</b>\n"
                    f"{premium.tg('premium')} Администраторов: <b>{len(result.admins)}</b>",
            parse_mode="HTML"
        )

        # TXT
        await callback.message.answer_document(
            FSInputFile(txt_path),
            caption=f"{premium.tg('list')} <b><u>Список юзернеймов</u></b>\n\n"
                    f"<i>{premium.tg('premium')} Админы в самом верху файла!</i>",
            parse_mode="HTML"
        )

        # Итоговое сообщение
        await progress_msg.edit_text(
            f"{premium.tg('success')} <b><u>Парсинг завершён!</u></b>\n\n"
            f"<blockquote>{premium.tg('target')} Цель: <b>{html.escape(str(result.target_title))}</b>\n"
            f"{premium.tg('group')} Пользователей: <b>{len(result.users)}</b>\n"
            f"{premium.tg('premium')} Администраторов: <b>{len(result.admins)}</b>\n"
            f"{premium.tg('chart')} Сообщений просканировано: <b>{result.total_messages_scanned}</b>\n"
            f"{premium.tg('settings')} Время: <b>{round(result.parsing_time, 2)}</b> сек</blockquote>",
            parse_mode="HTML"
        )

        # Отправляем главное меню отдельным сообщением
        await callback.message.answer(
            f"{premium.tg('back')} <b><u>Главное меню</u></b>\n\n"
        f"{premium.tg('success')} <i>Выберите следующее действие:</i>",
            reply_markup=keyboards.get_main_menu(),
            parse_mode="HTML"
        )

        # Удаляем файлы
        try:
            excel_path.unlink()
            txt_path.unlink()
        except Exception:
            logger.debug("Non-critical operation failed (ignored)", exc_info=True)

    except Exception as e:
        logger.exception("Parsing error:")
        await progress_msg.edit_text(
            f"{premium.tg('danger')} <b>Ошибка:</b> {html.escape(str(e))}",
            reply_markup=keyboards.get_main_menu(),
            parse_mode="HTML"
        )
    finally:
        # Снимаем флаг активного парсинга в любом случае
        _active_parsings.discard(user_id)

    await state.clear()


# Отмена
@router.callback_query(F.data == "cancel")
async def cancel_action(callback: CallbackQuery, state: FSMContext):
    """Отмена текущего действия"""
    # Гасим активную QR-авторизацию, если она была
    await _cancel_qr_login(callback.from_user.id)
    await state.clear()
    text = f"{premium.tg('danger')} Действие отменено"
    try:
        await callback.message.edit_text(
            text,
            reply_markup=keyboards.get_main_menu()
        )
    except TelegramBadRequest:
        # Сообщение-медиа (например, QR-код) нельзя редактировать текстом
        try:
            await callback.message.delete()
        except Exception:
            logger.debug("Non-critical operation failed (ignored)", exc_info=True)
        await callback.message.answer(
            text,
            reply_markup=keyboards.get_main_menu()
        )
    await callback.answer()


# Команда /cancel — выход из любого FSM-сценария
@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    """Сбросить текущий сценарий и вернуться в меню."""
    await _cancel_qr_login(message.from_user.id)
    await state.clear()
    await message.answer(
        f"{premium.tg('danger')} Действие отменено. Вы в главном меню.",
        reply_markup=keyboards.get_main_menu()
    )


# ===== КАТАЛОГИ ЧАТОВ И КАНАЛОВ =====

CATALOG_MENU_TEXT = f"""{premium.tg('globe')} <b><u>Чаты и каналы — каталоги</u></b>

{premium.tg('clipboard')} <b><u>Инструкция:</u></b>
<blockquote expandable>{premium.tg('clipboard')} 1. Нажмите <b>Каналы</b> или <b>Чаты</b>
{premium.tg('clipboard')} 2. Напишите тему или ключевое слово
{premium.tg('clipboard')} 3. Соберём со всех источников сразу — получите Excel-таблицу
(название, описание, ссылка, подписчики) и TXT со ссылками</blockquote>

{premium.tg('search')} <b>Источники:</b> поиск Telegram, tgsearch.org, каталоги Telegram, TgStat (если подключён)

{premium.tg('link')} <i>Собираются публичные сообщества из открытых каталогов</i>
{premium.tg('success')} <i>Выберите режим ниже:</i>
"""

CATALOG_ASK_QUERY_TEXT = f"""{premium.tg('search')} <b><u>Поиск по теме</u></b>

{premium.tg('clipboard')} Напишите тему — <b>до 5 слов</b> (через запятую или пробел)
{premium.tg('link')} Примеры: <i>маркетинг, фриланс</i> · <i>крипта, инвестиции, трейдинг</i>

{premium.tg('settings')} <i>Ищем по любому из слов во всех источниках, до {{limit}} записей</i>
"""


def _catalog_progress_text(scanned: int, status: str | None = None) -> str:
    status_line = f"\n\n{premium.tg('danger')} {status}" if status else ""
    return (
        f"{premium.tg('rocket')} <b><u>Сбор каталога...</u></b>\n\n"
        f"{premium.tg('link')} Найдено: <b>{scanned}</b>"
        f"{status_line}\n\n"
        f"{premium.tg('settings')} <i>Пожалуйста, подождите...</i>"
    )


async def _safe_edit(msg, text: str, **kwargs) -> None:
    """edit_text, который молча пропускает 'message is not modified'."""
    with contextlib.suppress(TelegramBadRequest):
        await msg.edit_text(text, **kwargs)


async def _run_catalog_collection(
    callback: CallbackQuery,
    state: FSMContext,
    sources: list[str],
    kind: str,
    query: str | None,
) -> None:
    """Общий сбор каталога из одного или нескольких источников.

    Прогресс обновляется редактированием сообщения; результат — Excel + TXT.
    """
    user_id = callback.from_user.id
    if user_id in _active_parsings:
        await callback.answer("Дождитесь завершения текущего сбора", show_alert=True)
        return
    _active_parsings.add(user_id)

    limit = config.CATALOG_LIMIT
    try:
        progress_msg = callback.message
        await _safe_edit(
            progress_msg, _catalog_progress_text(0),
            reply_markup=keyboards.get_parsing_progress_menu(),
            parse_mode="HTML",
        )

        last_update = [0.0]
        found_total = [0]

        async def progress(found: int, status: str | None = None) -> None:
            now = time.time()
            found_total[0] = max(found_total[0], found)
            if now - last_update[0] < config.PROGRESS_UPDATE_INTERVAL:
                return
            last_update[0] = now
            try:
                await progress_msg.edit_text(
                    _catalog_progress_text(found_total[0], status),
                    parse_mode="HTML",
                )
            except Exception:
                logger.debug("Progress update skipped", exc_info=True)

        from services import catalog_service

        items: list = []
        seen: set[str] = set()
        errors: list[str] = []

        session_name, _is_user = telethon_core.get_smart_session(user_id)

        for source in sources:
            source_name = catalog_service.SOURCES.get(source, source)
            await progress(found_total[0], f"Источник: {source_name}")
            result = await catalog_service.collect(
                source=source, kind=kind, query=query, limit=limit,
                session_name=session_name, progress=progress,
            )
            errors.extend(result.errors)
            for item in result.items:
                key = item.username or item.link
                if key and key not in seen:
                    seen.add(key)
                    items.append(item)
            await progress(len(items))
            if len(items) >= limit:
                break

        items = items[:limit]

        if not items:
            error_text = "\n".join(errors) or "Ничего не найдено"
            await _safe_edit(
                progress_msg,
                f"{premium.tg('danger')} <b><u>Ничего не собрали</u></b>\n\n"
                f"{html.escape(error_text)}",
                reply_markup=keyboards.get_catalog_menu(),
                parse_mode="HTML",
            )
            return

        # Отчёты
        await _safe_edit(
            progress_msg,
            f"{premium.tg('doc')} Создаём отчёты...", parse_mode="HTML"
        )
        source_name = " + ".join(
            catalog_service.SOURCES.get(s, s) for s in sources
        )
        excel_path, txt_path = excel_generator.generate_catalog_reports(
            items, kind=kind, source_name=source_name, query=query
        )
        if not excel_path or not txt_path:
            await _safe_edit(
                progress_msg,
                f"{premium.tg('danger')} Ошибка при создании отчётов",
                reply_markup=keyboards.get_catalog_menu(),
                parse_mode="HTML",
            )
            return

        # Запись в историю
        await db.add_parsing_history(
            user_id=user_id,
            target_link=f"catalog:{'+'.join(sources)}:{query or ''}",
            parse_type=f"catalog_{kind}",
            time_filter=None,
            users_found=len(items),
            admins_found=0,
        )

        kind_word = "каналов" if kind == "channel" else "чатов"
        with_members = len([i for i in items if i.members])

        # Excel
        await callback.message.answer_document(
            FSInputFile(excel_path),
            caption=(
                f"{premium.tg('doc')} <b><u>Каталог {kind_word}</u></b>\n\n"
                f"{premium.tg('globe')} Источник: <b>{html.escape(source_name)}</b>\n"
                f"{premium.tg('link')} Найдено: <b>{len(items)}</b>\n"
                f"{premium.tg('group')} С числом подписчиков: <b>{with_members}</b>"
                + (f"\n{premium.tg('search')} Запрос: <b>{html.escape(query)}</b>" if query else "")
            ),
            parse_mode="HTML",
        )

        # TXT (только ссылки)
        await callback.message.answer_document(
            FSInputFile(txt_path),
            caption=f"{premium.tg('link')} <b><u>Ссылки</u></b>\n\n<i>По одной на строку — готово к рассылке</i>",
            parse_mode="HTML",
        )

        await _safe_edit(
            progress_msg,
            f"{premium.tg('success')} <b><u>Готово!</u></b>\n\n"
            f"<blockquote>{premium.tg('globe')} Источники: <b>{html.escape(source_name)}</b>\n"
            f"{premium.tg('link')} Собрано: <b>{len(items)}</b> {kind_word}\n"
            f"{premium.tg('doc')} Файлы: Excel + TXT</blockquote>",
            parse_mode="HTML",
        )

        # Удаляем файлы после отправки
        try:
            excel_path.unlink()
            txt_path.unlink()
        except Exception:
            logger.debug("Non-critical operation failed (ignored)", exc_info=True)

    except Exception as e:
        logger.error("Catalog collection error: %s", e)
        with contextlib.suppress(TelegramBadRequest):
            await callback.message.edit_text(
                f"{premium.tg('danger')} <b>Ошибка:</b> {html.escape(str(e))}",
                reply_markup=keyboards.get_catalog_menu(),
                parse_mode="HTML",
            )
    finally:
        _active_parsings.discard(user_id)
        await state.clear()
        await callback.answer()


@router.callback_query(F.data == "catalog_menu")
async def show_catalog_menu(callback: CallbackQuery, state: FSMContext):
    """Раздел «Чаты и каналы»: инструкция сверху + выбор режима"""
    await state.clear()
    try:
        await callback.message.edit_text(
            CATALOG_MENU_TEXT,
            reply_markup=keyboards.get_catalog_menu(),
            parse_mode="HTML",
        )
    except TelegramBadRequest:
        await callback.message.answer(
            CATALOG_MENU_TEXT,
            reply_markup=keyboards.get_catalog_menu(),
            parse_mode="HTML",
        )
    await callback.answer()


@router.callback_query(F.data == "catalog_channels")
async def catalog_channels_menu(callback: CallbackQuery, state: FSMContext):
    """Каталог каналов: сразу просим тему, собираем со всех источников"""
    await state.clear()
    await state.set_state(CatalogStates.enter_query)
    await state.update_data(catalog_kind="channel")
    await callback.message.edit_text(
        CATALOG_ASK_QUERY_TEXT.format(limit=config.CATALOG_LIMIT),
        reply_markup=keyboards.get_catalog_cancel_menu(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.callback_query(F.data == "catalog_chats")
async def catalog_chats_menu(callback: CallbackQuery, state: FSMContext):
    """Каталог чатов: сразу просим тему, собираем со всех источников"""
    await state.clear()
    await state.set_state(CatalogStates.enter_query)
    await state.update_data(catalog_kind="chat")
    await callback.message.edit_text(
        CATALOG_ASK_QUERY_TEXT.format(limit=config.CATALOG_LIMIT),
        reply_markup=keyboards.get_catalog_cancel_menu(),
        parse_mode="HTML",
    )
    await callback.answer()


@router.message(CatalogStates.enter_query)
async def process_catalog_query(message: Message, state: FSMContext):
    """Ввод темы: собираем со ВСЕХ источников сразу, дедуп, файлы.

    Запрос — до 5 слов; ищем по совпадению любого слова (OR).
    """
    query = (message.text or "").strip()
    if message.from_user.id in _active_parsings:
        await message.answer("Дождитесь завершения текущего сбора")
        return
    if not (2 <= len(query) <= 120):
        await message.answer(
            f"{premium.tg('danger')} Запрос должен быть от 2 до 120 символов. Попробуйте ещё раз:"
        )
        return

    from services.catalog_service import split_query

    # Все слова без обрезки — лимит применяем здесь, чтобы показать уведомление
    words = split_query(query, limit=None)
    if not words:
        await message.answer(
            f"{premium.tg('danger')} Каждое слово — минимум 2 символа. Попробуйте ещё раз:"
        )
        return
    if len(words) > config.MAX_QUERY_WORDS:
        words = words[:config.MAX_QUERY_WORDS]
        await message.answer(
            f"{premium.tg('settings')} Больше 5 слов не берём — ищем по первым пяти: "
            f"<b>{html.escape(', '.join(words))}</b>",
            parse_mode="HTML",
        )
    query = " ".join(words)

    data = await state.get_data()
    kind = data.get("catalog_kind", "channel")

    # Все источники сразу; TgStat — если настроен API-ключ
    sources = ["tg_search", "tgsearch", "tg_cats"]
    if config.TGSTAT_API_TOKEN:
        sources.append("tgstat")

    # Служебное сообщение прогресса: текст-заглушка (НЕ совпадающий с
    # _catalog_progress_text(0), иначе Telegram отклонит правку
    # «message is not modified»)
    status_msg = await message.answer(
        f"{premium.tg('rocket')} Запускаем поиск...",
        reply_markup=keyboards.get_parsing_progress_menu(),
    )

    class _Cb:
        """Адаптер под _run_catalog_collection (ожидает callback.message)."""
        def __init__(self, msg: Message):
            self.message = msg
            self.from_user = message.from_user

        async def answer(self, *args, **kwargs):
            return None

    await state.update_data(catalog_kind=kind)
    await _run_catalog_collection(
        _Cb(status_msg), state, sources, kind, query
    )
