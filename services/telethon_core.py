"""
Telethon Core Service
Handles all Telegram parsing operations using Telethon MTProto client
"""

import asyncio
import logging
import random
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from aiolimiter import AsyncLimiter
from telethon import TelegramClient, errors, functions, types
from telethon.errors import (
    AuthKeyUnregisteredError,
    ChannelPrivateError,
    FloodWaitError,
    InviteHashExpiredError,
    InviteHashInvalidError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
    UserAlreadyParticipantError,
    UserBannedInChannelError,
    UserDeactivatedError,
)
from telethon.errors.rpcerrorlist import AuthKeyError
from telethon.password import compute_check as password_compute_check
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.tl.functions.messages import ImportChatInviteRequest
from telethon.tl.functions.users import GetFullUserRequest
from telethon.tl.types import (
    Chat,
    PeerChannel,
    User,
)
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

import config
from utils.link_parser import parse_post_link

logger = logging.getLogger(__name__)

# Параметры надёжности берём из config (единый источник магических чисел)
MAX_FLOOD_WAIT = config.MAX_FLOOD_WAIT
MAX_RECONNECT_ATTEMPTS = config.MAX_RECONNECT_ATTEMPTS


@dataclass
class ParsedUser:
    """Структура распарсенного пользователя"""
    user_id: int
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    last_activity: datetime | None = None
    message_count: int = 0
    is_bot: bool = False
    is_admin: bool = False
    phone: str | None = None
    # Новые поля для Advanced Features
    bio: str | None = None
    gender: str | None = None  # 'M', 'F', 'неизвестно'
    is_premium: bool = False


@dataclass
class ParsingResult:
    """Результат парсинга"""
    users: list[ParsedUser] = field(default_factory=list)
    admins: list[ParsedUser] = field(default_factory=list)
    raw_messages: list[dict[str, Any]] = field(default_factory=list)
    target_title: str | None = None
    total_messages_scanned: int = 0
    parsing_time: float = 0.0
    errors: list[str] = field(default_factory=list)


class TelethonCore:
    """Ядро для работы с Telethon и парсинга"""

    def __init__(self):
        self.clients: dict[str, TelegramClient] = {}
        self.active_sessions: dict[str, bool] = {}
        # Сессии, находящиеся в процессе QR-авторизации: клиент подключён и
        # держит файл, а сессия ещё не авторизована. Парсинг по ним выбирать
        # нельзя (get_smart_session их пропускает) — иначе конфликт блокировки
        # файла и нерабочая "пустая" сессия.
        self.qr_pending: set = set()
        # Блокировки по имени сессии: гарантируют, что с одним .session-файлом
        # одновременно работает только одна операция. Критично для общей
        # системной сессии, которую используют все пользователи без своего
        # аккаунта — иначе параллельные парсинги рвут друг другу соединение
        # и ловят "database is locked" на самом файле сессии.
        self._session_locks: dict[str, asyncio.Lock] = {}
        # Rate limiter для bio-запросов (GetFullUserRequest): не более
        # config.BIO_REQUESTS_PER_MINUTE запросов в минуту на весь процесс —
        # защита аккаунта от FloodWait/бана при массовым сборе био.
        self._bio_limiter = AsyncLimiter(config.BIO_REQUESTS_PER_MINUTE, 60)
        # Мемо ID владельца сессии (для _get_own_ids): ключ — имя файла сессии.
        # get_me() в Telethon не имеет cached-режима, а дёргать API на каждое
        # сообщение нельзя — резолвим один раз на клиента за жизнь процесса.
        self._own_ids_memo: dict[str, set[int]] = {}

    def _get_session_lock(self, session_name: str) -> asyncio.Lock:
        """Получить (или создать) блокировку для конкретной сессии."""
        lock = self._session_locks.get(session_name)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[session_name] = lock
        return lock

    def is_session_busy(self, session_name: str) -> bool:
        """Занята ли сессия другой операцией прямо сейчас (для индикатора очереди)."""
        lock = self._session_locks.get(session_name)
        return lock is not None and lock.locked()

    # ===== ПУБЛИЧНЫЕ ОБЁРТКИ С БЛОКИРОВКОЙ СЕССИИ =====
    # Каждая операция, работающая с TelegramClient, берёт блокировку по имени
    # сессии на всё время выполнения. Конкурентные вызовы по одной сессии
    # выстраиваются в очередь вместо взаимных дисконнектов.

    async def parse_channel_comments(self, session_name: str, *args, **kwargs) -> "ParsingResult":
        async with self._get_session_lock(session_name):
            return await self._parse_channel_comments(session_name, *args, **kwargs)

    async def parse_single_post(self, session_name: str, *args, **kwargs) -> "ParsingResult":
        async with self._get_session_lock(session_name):
            return await self._parse_single_post(session_name, *args, **kwargs)

    async def parse_chat_members(self, session_name: str, *args, **kwargs) -> "ParsingResult":
        async with self._get_session_lock(session_name):
            return await self._parse_chat_members(session_name, *args, **kwargs)

    async def parse_chat_participants(self, session_name: str, *args, **kwargs) -> "ParsingResult":
        async with self._get_session_lock(session_name):
            return await self._parse_chat_participants(session_name, *args, **kwargs)

    async def parse_chat_by_id(self, session_name: str, *args, **kwargs) -> "ParsingResult":
        async with self._get_session_lock(session_name):
            return await self._parse_chat_by_id(session_name, *args, **kwargs)

    async def join_chat(self, session_name: str, *args, **kwargs):
        async with self._get_session_lock(session_name):
            return await self._join_chat(session_name, *args, **kwargs)

    async def get_user_dialogs(self, session_name: str, *args, **kwargs):
        async with self._get_session_lock(session_name):
            return await self._get_user_dialogs(session_name, *args, **kwargs)

    def get_smart_session(self, user_id: int) -> tuple[str, bool]:
        """
        Умный выбор сессии: приоритет пользовательской над системной.

        Returns: (session_name, is_user_session)
        - session_name: имя сессии для использования
        - is_user_session: True если это пользовательская сессия
        """
        sessions_dir = config.SESSIONS_DIR
        user_prefix = f"user_{user_id}_"

        logger.debug(f"[SmartSession] Looking for sessions with prefix: {user_prefix}")
        logger.debug(f"[SmartSession] Sessions dir: {sessions_dir}")

        # Ищем сессию пользователя в папке sessions, пропуская те, что сейчас
        # заняты QR-авторизацией (файл заблокирован подключённым клиентом)
        for session_file in sessions_dir.glob(f"{user_prefix}*.session"):
            session_name = session_file.stem  # без .session
            if session_name in self.qr_pending:
                logger.debug(f"[SmartSession] skip {session_name} (QR login in progress)")
                continue
            logger.debug(f"[SmartSession] ✅ Found USER session: {session_name}")
            return session_name, True

        # Пользовательской сессии нет - используем системную
        logger.debug(f"[SmartSession] ⚠️ No user session for {user_id}, using SYSTEM session")
        return config.SYSTEM_SESSION_NAME, False

    async def create_client(
        self,
        session_name: str,
        phone: str | None = None
    ) -> TelegramClient:
        """Создать и инициализировать клиента Telethon"""
        # Если под этим именем уже есть клиент — гасим его: два экземпляра на
        # одном .session-файле дают SQLite "database is locked"
        old = self.clients.get(session_name)
        if old is not None:
            try:
                await old.disconnect()
            except Exception:
                logger.debug("Non-critical operation failed (ignored)", exc_info=True)

        session_path = config.SESSIONS_DIR / f"{session_name}.session"

        client = TelegramClient(
            str(session_path),
            config.API_ID,
            config.API_HASH,
            device_model=config.DEVICE_MODEL,
            system_version=config.SYSTEM_VERSION,
            app_version=config.APP_VERSION,
            # FloodWait обрабатываем явно: не допускаем скрытых долгих пауз
            # внутри запроса (особенно GetFullUserRequest для bio).
            flood_sleep_threshold=0
        )

        self.clients[session_name] = client
        return client

    async def send_code(self, phone: str, session_name: str) -> tuple[bool, str, Any]:
        """
        Отправить код авторизации на номер телефона
        Returns: (success, message, phone_code_hash)

        Специальные коды:
        - "ALREADY_AUTHORIZED" - сессия уже авторизована, можно использовать
        """
        try:
            client = await self.create_client(session_name, phone)
            await client.connect()

            if await client.is_user_authorized():
                # Сессия уже авторизована - можно использовать без ввода кода
                logger.info(f"Session already authorized for {phone}, reusing")
                await client.disconnect()
                return True, "ALREADY_AUTHORIZED", None

            # Отправляем код
            sent_code = await client.send_code_request(phone)
            phone_code_hash = sent_code.phone_code_hash

            logger.info(f"Code sent to {phone}")
            return True, "Код отправлен", phone_code_hash

        except PhoneNumberInvalidError:
            return False, "Неверный формат номера телефона. Используйте формат: +79991234567", None
        except FloodWaitError as e:
            wait_time = e.seconds
            return False, f"Слишком много попыток. Подождите {wait_time} секунд", None
        except Exception as e:
            logger.exception("Error sending code:")
            return False, f"Ошибка отправки кода: {e!s}", None

    async def sign_in(
        self,
        phone: str,
        code: str,
        phone_code_hash: str,
        session_name: str,
        password: str | None = None
    ) -> tuple[bool, str]:
        """
        Авторизация с кодом (и опционально с паролем 2FA)
        Returns: (success, message)
        """
        try:
            client = self.clients.get(session_name)
            if not client:
                return False, "Сессия не найдена. Начните авторизацию заново"

            # КРИТИЧНО: Жёсткая проверка и восстановление соединения перед ЛЮБОЙ операцией
            # Это исправляет ошибку "Cannot send requests while disconnected"
            for attempt in range(MAX_RECONNECT_ATTEMPTS):
                if not client.is_connected():
                    try:
                        logger.info(f"[SignIn] Reconnecting client (attempt {attempt + 1})...")
                        await client.connect()
                        logger.info("[SignIn] Client reconnected successfully")
                        break
                    except Exception as e:
                        logger.error(f"[SignIn] Failed to reconnect (attempt {attempt + 1}): {e}")
                        if attempt == MAX_RECONNECT_ATTEMPTS - 1:
                            return False, "Потеряно соединение. Попробуйте заново"
                        await asyncio.sleep(1)
                else:
                    break

            # Если передан пароль - это повторный вызов для 2FA
            if password:
                # КРИТИЧНО: Повторная проверка соединения перед 2FA
                if not client.is_connected():
                    logger.info("[SignIn 2FA] Client disconnected, reconnecting...")
                    await client.connect()

                try:
                    await client.sign_in(password=password)
                    self.active_sessions[session_name] = True
                    logger.info(f"Successfully signed in with 2FA: {phone}")
                    return True, "Авторизация с 2FA успешна!"
                except PasswordHashInvalidError:
                    return False, "Неверный пароль 2FA. Попробуйте ещё раз"
                finally:
                    await client.disconnect()

            # Первичная авторизация с кодом
            try:
                await client.sign_in(phone, code, phone_code_hash=phone_code_hash)
                self.active_sessions[session_name] = True
                logger.info(f"Successfully signed in: {phone}")
                await client.disconnect()
                return True, "Авторизация успешна!"

            except SessionPasswordNeededError:
                # Требуется 2FA пароль - НЕ отключаем клиента!
                logger.info(f"2FA required for {phone}")
                return False, "NEED_2FA"

        except PhoneCodeInvalidError:
            return False, "Неверный код. Попробуйте еще раз"
        except PhoneCodeExpiredError:
            logger.warning(f"Phone code expired for {phone}")
            return False, "CODE_EXPIRED"
        except PasswordHashInvalidError:
            return False, "Неверный пароль 2FA"
        except FloodWaitError as e:
            return False, f"Слишком много попыток. Подождите {e.seconds} секунд"
        except Exception as e:
            logger.error(f"Error signing in: {e}")
            return False, f"Ошибка авторизации: {e!s}"

    async def start_qr_login(self, session_name: str) -> tuple[bool, Any | None, str]:
        """
        Начать QR-авторизацию (аналог «Настройки → Устройства → Связать устройство»).

        Возвращает: (success, qr_login, message)
        - success=True, qr_login=QRLogin — показываем qr.url как QR и ждём qr.wait()
        - success=True, qr_login=None, message="ALREADY_AUTHORIZED" — сессия уже авторизована
        - success=False, message — текст ошибки для показа пользователю

        QR-логин авторизует устройство напрямую, облачный пароль (2FA) в этом
        потоке не запрашивается — это официальное поведение Telegram.
        """
        try:
            client = await self.create_client(session_name)
            await client.connect()

            if await client.is_user_authorized():
                logger.info(f"QR login: session {session_name} already authorized, reusing")
                await client.disconnect()
                return True, None, "ALREADY_AUTHORIZED"

            self.qr_pending.add(session_name)
            qr = await client.qr_login()
            logger.info(f"QR login started for session {session_name}")
            return True, qr, "QR_READY"

        except FloodWaitError as e:
            await self.abort_qr_login(session_name)
            return False, None, f"Слишком много попыток. Подождите {e.seconds} секунд"
        except Exception as e:
            logger.error(f"QR login start error for {session_name}: {e}")
            await self.abort_qr_login(session_name)
            return False, None, f"Ошибка запуска QR-авторизации: {e!s}"

    async def abort_qr_login(self, session_name: str) -> None:
        """Вычистить клиента и файл незавершённой QR-авторизации."""
        self.qr_pending.discard(session_name)
        client = self.clients.pop(session_name, None)
        if client:
            try:
                await client.disconnect()
            except Exception:
                logger.debug("Non-critical operation failed (ignored)", exc_info=True)
        await self.delete_session(session_name)

    async def finish_qr_login(
        self,
        session_name: str,
        qr: Any,
        timeout: float | None = None
    ) -> tuple[bool, str, str | None]:
        """
        Дождаться сканирования QR и завершить авторизацию.

        timeout=None (по умолчанию) — ждать до естественного истечения токена
        QR (qr.expires). Это важно для цикла автообновления: recreate() после
        истечения гарантированно выдаёт НОВЫЙ токен, а при recreate() живого
        токена Telegram возвращает тот же самый.

        Возвращает: (success, status, phone)
        - success=True, status="OK", phone="+7999..." — аккаунт добавлен,
          клиент отключён, .session-файл сохранён с данными авторизации
        - success=False, status="TIMEOUT" — не отсканирован до истечения,
          нужно qr.recreate() и повторить
        - success=False, status="PASSWORD_NEEDED" — на аккаунте включён
          облачный пароль (2FA): после скана Telegram требует пароль.
          Клиент QR-сессии остаётся подключённым; завершить вход —
          через complete_qr_login_password(session_name, password)
        - success=False, status=<текст ошибки>

        После TIMEOUT клиент остаётся подключённым — recreate() переиспользует
        его. Финальная чистка (abort_qr_login) на стороне вызывающего кода.
        """
        try:
            await qr.wait(timeout=timeout)
        except TimeoutError:
            return False, "TIMEOUT", None
        except errors.SessionPasswordNeededError:
            # На аккаунте включена 2FA: телефон подтвердил токен, но Telegram
            # требует облачный пароль, прежде чем выдать авторизацию
            # (ExportLoginTokenRequest → SESSION_PASSWORD_NEEDED).
            logger.info(f"QR login: 2FA password required for {session_name}")
            return False, "PASSWORD_NEEDED", None
        except Exception as e:
            logger.error(f"QR wait error for {session_name}: {e}")
            return False, str(e), None

        # Успешный вход: забираем номер и отключаем клиента
        client = self.clients.get(session_name)
        phone = None
        try:
            me = await client.get_me() if client else None
            phone = f"+{me.phone}" if me and me.phone else None
        except Exception as e:
            logger.warning(f"QR login: could not fetch phone for {session_name}: {e}")

        self.active_sessions[session_name] = True
        self.qr_pending.discard(session_name)
        logger.info(f"QR login success for session {session_name} (phone={phone})")

        client = self.clients.pop(session_name, None)
        if client:
            try:
                await client.disconnect()
            except Exception:
                logger.debug("Non-critical operation failed (ignored)", exc_info=True)

        return True, "OK", phone

    async def complete_qr_login_password(
        self, session_name: str, password: str
    ) -> tuple[bool, str, str | None]:
        """
        Завершить QR-вход при включённой 2FA (облачном пароле).

        Вызывается после finish_qr_login → "PASSWORD_NEEDED": клиент QR-сессии
        ещё подключён (qr_pending держит сессию), телефон токен подтвердил.

        Порядок по протоколу Telegram: account.getPassword → SRP-проверка
        пароля → auth.checkPassword → повторный auth.exportLoginToken →
        auth.loginTokenSuccess.

        Возвращает: (success, status, phone)
        - success=True, status="OK" — вход завершён, клиент отключён
        - success=False, status="WRONG_PASSWORD" — неверный пароль (можно
          повторить; клиент остаётся подключённым)
        - success=False, status=<текст ошибки>
        """
        client = self.clients.get(session_name)
        if not client:
            return False, "QR-сессия потеряна. Начните заново.", None

        try:
            pwd_info = await client(functions.account.GetPasswordRequest())
            check = password_compute_check(pwd_info, password)
            authz = await client(functions.auth.CheckPasswordRequest(check))
        except errors.PasswordHashInvalidError:
            logger.info(f"QR 2FA: wrong password for {session_name}")
            return False, "WRONG_PASSWORD", None
        except FloodWaitError as e:
            # Telegram ограничивает число попыток ввода пароля
            return False, f"Слишком много попыток. Подождите {e.seconds} сек", None
        except Exception as e:
            logger.error(f"QR 2FA check failed for {session_name}: {e}")
            return False, str(e), None

        # Пароль принят: доигрываем обмен токеном, чтобы подтверждение с
        # телефона закрылось. Повторный exportLoginToken обычно отдаёт
        # loginTokenSuccess; если Telegram снова просит пароль — авторизация
        # уже получена через CheckPassword, используем её.
        user = getattr(authz, "user", None)
        try:
            resp = await client(functions.auth.ExportLoginTokenRequest(
                config.API_ID, config.API_HASH, []
            ))
            if isinstance(resp, types.auth.LoginTokenMigrateTo):
                await client._switch_dc(resp.dc_id)
                resp = await client(functions.auth.ImportLoginTokenRequest(resp.token))
            if isinstance(resp, types.auth.LoginTokenSuccess):
                user = resp.authorization.user
        except errors.SessionPasswordNeededError:
            pass  # авторизация уже есть из CheckPassword
        except Exception as e:
            # Токен-обмен не критичен: пароль принят и сессия авторизована
            logger.warning(f"QR 2FA token re-export failed for {session_name}: {e}")

        if not user:
            return False, "Не удалось получить профиль после входа", None

        try:
            await client._on_login(user)
        except Exception:
            logger.debug("Non-critical operation failed (ignored)", exc_info=True)

        phone = f"+{user.phone}" if user.phone else None
        self.active_sessions[session_name] = True
        self.qr_pending.discard(session_name)
        logger.info(f"QR login success (2FA) for session {session_name} (phone={phone})")

        client = self.clients.pop(session_name, None)
        if client:
            try:
                await client.disconnect()
            except Exception:
                logger.debug("Non-critical operation failed (ignored)", exc_info=True)

        return True, "OK", phone

    async def get_client(self, session_name: str) -> TelegramClient | None:
        """Получить активного клиента по имени сессии с автоматическим переподключением"""
        session_path = config.SESSIONS_DIR / f"{session_name}.session"

        logger.debug(f"[GetClient] Requesting client for session: {session_name}")
        logger.debug(f"[GetClient] Session path: {session_path}")
        logger.debug(f"[GetClient] Session exists: {session_path.exists()}")

        if not session_path.exists():
            logger.error(f"[GetClient] ❌ Session file NOT FOUND: {session_path}")
            return None

        # Переиспользуем кэшированного клиента: создание нового экземпляра на
        # тот же .session-файл при живом старом даёт "database is locked"
        client = self.clients.get(session_name)
        if client is None:
            client = await self.create_client(session_name)
            logger.debug(f"[GetClient] Client created for: {session_name}")

        try:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(MAX_RECONNECT_ATTEMPTS),
                wait=wait_exponential(multiplier=1, min=1, max=4),
                retry=retry_if_exception_type((OSError, ConnectionError)),
                reraise=True,
            ):
                with attempt:
                    if not client.is_connected():
                        await client.connect()
        except (OSError, ConnectionError) as e:
            logger.error(f"Failed to connect {session_name} after retries: {e}")
            return None
        except (AuthKeyUnregisteredError, UserDeactivatedError, AuthKeyError) as e:
            logger.error(f"Session invalidated: {e}")
            await client.disconnect()
            return None

        if not await client.is_user_authorized():
            logger.error(f"Session not authorized: {session_name}")
            await client.disconnect()
            return None

        return client

    async def ensure_connected(self, client: TelegramClient) -> bool:
        """Проверить и восстановить соединение если нужно (tenacity backoff)"""
        if client.is_connected():
            return True
        try:
            async for attempt in AsyncRetrying(
                stop=stop_after_attempt(MAX_RECONNECT_ATTEMPTS),
                wait=wait_exponential(multiplier=1, min=1, max=4),
                retry=retry_if_exception_type((OSError, ConnectionError)),
                reraise=True,
            ):
                with attempt:
                    if not client.is_connected():
                        await client.connect()
            return True
        except (OSError, ConnectionError) as e:
            logger.error(f"Reconnect failed after retries: {e}")
            return False

    async def get_client_with_fallback(self, session_name: str) -> tuple[TelegramClient | None, str]:
        """
        Получить клиента с fallback на системную сессию.

        Returns: (client, actual_session_name)
        - Если user session не авторизована, пробует system session
        """
        # Пробуем основную сессию
        client = await self.get_client(session_name)
        if client:
            logger.debug(f"[Fallback] Using requested session: {session_name}")
            return client, session_name

        # Fallback на системную сессию
        if session_name != config.SYSTEM_SESSION_NAME:
            logger.warning(f"[Fallback] Session {session_name} failed, trying SYSTEM session")
            client = await self.get_client(config.SYSTEM_SESSION_NAME)
            if client:
                logger.debug("[Fallback] Using SYSTEM session as fallback")
                return client, config.SYSTEM_SESSION_NAME

        logger.error("[Fallback] All sessions failed!")
        return None, session_name

    async def _resolve_private_channel(self, client: TelegramClient, channel_id: int):
        """Надёжно получить entity приватного канала по числовому ID из ссылки t.me/c/<id>/...

        get_entity по числовому ID часто падает, если аккаунт ещё не «видел»
        канал в текущей сессии. Поэтому:
          1) пробуем PeerChannel(channel_id);
          2) при неудаче прогреваем кэш диалогов (iter_dialogs) и ищем канал там;
          3) при неудаче — последняя попытка PeerChannel.
        Возвращает entity или None.
        """
        # Шаг 1: прямой резолв
        try:
            return await client.get_entity(PeerChannel(channel_id))
        except (ValueError, errors.ChannelInvalidError, errors.ChannelPrivateError) as e:
            logger.debug(f"[SinglePost] Direct resolve failed for {channel_id}: {e}")

        # Шаг 2: прогрев кэша диалогами и поиск нужного канала
        try:
            async for dialog in client.iter_dialogs():
                ent = dialog.entity
                if getattr(ent, "id", None) == channel_id:
                    logger.debug(f"[SinglePost] Channel {channel_id} found via dialogs")
                    return ent
        except Exception as e:
            logger.debug(f"[SinglePost] Dialog warm-up failed: {e}")

        # Шаг 3: повторная попытка после прогрева
        try:
            return await client.get_entity(PeerChannel(channel_id))
        except Exception as e:
            logger.warning(f"[SinglePost] Could not resolve private channel {channel_id}: {e}")
            return None

    async def _parse_channel_comments(
        self,
        session_name: str,
        channel_link: str,
        time_filter_days: int | None = None,
        max_posts: int = 50,
        parse_bio: bool = False,
        detect_gender: bool = False,
        progress_callback=None
    ) -> ParsingResult:
        """
        Парсинг комментариев из канала
        """
        result = ParsingResult()
        client = None
        start_time = datetime.now()

        try:
            client, _ = await self.get_client_with_fallback(session_name)
            if not client:
                result.errors.append("Не удалось подключиться. Переподключите аккаунт.")
                return result

            # Circuit breaker для необязательного bio действует только в рамках
            # этого парсинга, а не навсегда для переиспользуемого клиента.
            client._bio_disabled_flood = False

            # Получаем канал
            try:
                entity = await client.get_entity(channel_link)
                result.target_title = getattr(entity, 'title', channel_link)
            except Exception as e:
                result.errors.append(f"Не удалось найти канал: {e!s}")
                return result

            logger.info(f"Parsing channel: {result.target_title}")

            # Время фильтра
            cutoff_date = None
            if time_filter_days:
                cutoff_date = datetime.now(UTC) - timedelta(days=time_filter_days)

            users_dict: dict[int, ParsedUser] = {}
            admins_dict: dict[int, ParsedUser] = {}
            posts_scanned = 0

            # Получаем администраторов канала
            try:
                admins = await self._get_channel_admins(client, entity)
                for admin in admins:
                    admins_dict[admin.user_id] = admin
                    admin.is_admin = True
            except Exception as e:
                logger.warning(f"Could not fetch admins: {e}")

            # ОПТИМИЗАЦИЯ: Батчинг - обрабатываем сообщения пачками
            BATCH_SIZE = config.PARSING_BATCH_SIZE
            batch_count = 0

            # Итерируемся по постам канала
            async for message in client.iter_messages(entity, limit=max_posts):
                posts_scanned += 1

                # Сразу показываем, что процесс жив, до разбора комментариев/bio.
                if progress_callback:
                    await progress_callback(
                        posts_scanned, max_posts, len(users_dict),
                        status="Читаю посты и комментарии…"
                    )

                # ВАЖНО: не останавливаемся на первом «старом» посте —
                # свежие комментарии могут быть и под постами старше cutoff
                # (например, канал не постил сутки, но комменты пишут сейчас).
                # Фильтр по дате применяется к самим комментариям (ниже),
                # объём работы ограничен лимитом max_posts.

                # Собираем комментарии к посту
                if message.replies and message.replies.replies > 0:
                    try:
                        comment_batch = 0

                        async for comment in client.iter_messages(
                            entity,
                            reply_to=message.id,
                            limit=None
                        ):
                            comment_batch += 1

                            # Комментарии в треде идут от новых к старым:
                            # первый «старый» означает, что дальше все старые.
                            if cutoff_date and comment.date < cutoff_date:
                                break

                            if comment.sender:
                                user = await self._process_user(
                                    client,
                                    comment.sender,
                                    comment.date,
                                    users_dict
                                )

                                if user and not user.is_bot:
                                    # Определяем пол если включено
                                    if detect_gender and not user.gender:
                                        user.gender = self._detect_gender(user.first_name)

                                    # Получаем био если включено
                                    if parse_bio and not user.bio and not getattr(client, "_bio_disabled_flood", False):
                                        user.bio = await self._get_user_bio(client, user.user_id)
                                        if getattr(client, "_bio_disabled_flood", False) and progress_callback:
                                            await progress_callback(
                                                posts_scanned, max_posts, len(users_dict),
                                                status="Telegram ограничил запросы bio; продолжаю без bio"
                                            )
                                        await asyncio.sleep(random.uniform(1.0, 2.0))

                                    # Сохраняем raw данные
                                    result.raw_messages.append({
                                        "user_id": user.user_id,
                                        "username": user.username,
                                        "text": comment.text[:200] if comment.text else "",
                                        "date": comment.date.isoformat(),
                                        "message_link": (
                                            f"https://t.me/{entity.username}/{message.id}?thread={comment.id}"
                                            if getattr(entity, "username", None) else ""
                                        )
                                    })

                            # БАТЧИНГ: пауза только после каждых N комментариев
                            if comment_batch >= BATCH_SIZE:
                                await asyncio.sleep(random.uniform(0.3, 0.6))
                                comment_batch = 0

                    except errors.MsgIdInvalidError:
                        logger.warning(f"Invalid message ID for replies: {message.id}")
                    except FloodWaitError as e:
                        # Автоматическое ожидание FloodWait с уведомлением
                        if e.seconds <= MAX_FLOOD_WAIT:
                            logger.warning(f"FloodWait in comments: waiting {e.seconds}s")
                            if progress_callback:
                                await progress_callback(
                                    posts_scanned, max_posts, len(users_dict),
                                    status=f"⏳ Пауза {e.seconds}с (защита от бана)"
                                )
                            await asyncio.sleep(e.seconds + 1)
                        else:
                            raise
                    except Exception as e:
                        logger.error(f"Error fetching comments for post {message.id}: {e}")

                batch_count += 1

                # Прогресс callback
                if progress_callback:
                    await progress_callback(posts_scanned, max_posts, len(users_dict))

                # БАТЧИНГ: пауза только после каждых N постов
                if batch_count >= BATCH_SIZE:
                    await asyncio.sleep(random.uniform(0.5, 1.0))
                    batch_count = 0

            # Финальная обработка
            result.users = list(users_dict.values())
            result.admins = list(admins_dict.values())
            result.total_messages_scanned = posts_scanned

            logger.info(
                f"Parsing completed. Scanned {posts_scanned} posts, "
                f"found {len(result.users)} users, {len(result.admins)} admins"
            )

        except FloodWaitError as e:
            # FloodWait на уровне канала - ждём и продолжаем с сохранённым прогрессом
            if e.seconds <= MAX_FLOOD_WAIT:
                logger.warning(f"FloodWait at channel level: waiting {e.seconds}s, keeping partial results")
                await asyncio.sleep(e.seconds + 1)
                # Сохраняем частичные результаты
                result.users = list(users_dict.values()) if 'users_dict' in dir() else []
                result.admins = list(admins_dict.values()) if 'admins_dict' in dir() else []
                result.errors.append(f"Парсинг частично завершён (FloodWait {e.seconds}с)")
            else:
                error_msg = f"FloodWait слишком долгий: {e.seconds} секунд"
                result.errors.append(error_msg)
                logger.warning(error_msg)
        except Exception as e:
            error_msg = f"Ошибка парсинга: {e!s}"
            result.errors.append(error_msg)
            logger.error(error_msg)
        finally:
            # Клиент остаётся подключённым в кэше (переиспользование).
            result.parsing_time = (datetime.now() - start_time).total_seconds()

        return result

    async def _parse_single_post(
        self,
        session_name: str,
        post_link: str,
        time_filter_days: int | None = None,  # ИГНОРИРУЕТСЯ для single post
        parse_bio: bool = False,
        detect_gender: bool = False,
        progress_callback=None
    ) -> ParsingResult:
        """
        Парсинг комментариев к одному конкретному посту.

        Поддерживаемые форматы ссылок:
        - https://t.me/channel_username/123 (публичный)
        - https://t.me/c/1234567890/123 (приватный по ID)
        - t.me/channel/123

        ВАЖНО: time_filter_days игнорируется - парсим ВСЕ комментарии к посту!
        """
        result = ParsingResult()
        client = None
        start_time = datetime.now()

        try:
            client, _ = await self.get_client_with_fallback(session_name)
            if not client:
                result.errors.append("Не удалось подключиться. Переподключите аккаунт.")
                return result

            # Разбор ссылки на пост вынесен в чистую функцию parse_post_link
            try:
                try:
                    link_info = parse_post_link(post_link)
                except ValueError as ve:
                    result.errors.append(f"Неверный формат ссылки: {ve!s}")
                    return result

                message_id = link_info.message_id
                entity = None

                if link_info.is_private:
                    # Приватный канал t.me/c/<id> — надёжный резолв с прогревом кэша
                    logger.debug(f"[SinglePost] Private channel id={link_info.channel_id}, msg={message_id}")
                    entity = await self._resolve_private_channel(client, link_info.channel_id)
                    if entity is None:
                        result.errors.append(
                            "Не удалось открыть приватный канал. Убедитесь, что "
                            "аккаунт, которым вы парсите, состоит в этом канале."
                        )
                        return result
                else:
                    # Публичный канал t.me/<username>
                    logger.debug(f"[SinglePost] Public channel: @{link_info.username}, msg: {message_id}")
                    entity = await client.get_entity(link_info.username)

                result.target_title = getattr(entity, 'title', str(entity.id))

                # Получаем конкретное сообщение
                message = await client.get_messages(entity, ids=message_id)
                if not message:
                    result.errors.append(f"Пост с ID {message_id} не найден")
                    return result

                logger.info(f"[SinglePost] Message found: {message.id}, replies: {message.replies}")

            except ValueError as ve:
                result.errors.append(f"Неверный формат ID в ссылке: {ve!s}")
                return result
            except Exception as e:
                result.errors.append(f"Не удалось получить пост: {e!s}")
                logger.exception("[SinglePost] Error getting post:")
                return result

            logger.info(f"Parsing single post from: {result.target_title} (msg ID: {message_id})")

            # ВАЖНО: Для режима single post ИГНОРИРУЕМ фильтр даты!
            # Мы парсим ВСЕ комментарии к конкретному посту (cutoff_date всегда None)

            users_dict: dict[int, ParsedUser] = {}
            admins_dict: dict[int, ParsedUser] = {}
            comments_scanned = 0

            # Получаем администраторов канала
            try:
                admins = await self._get_channel_admins(client, entity)
                for admin in admins:
                    admins_dict[admin.user_id] = admin
                    admin.is_admin = True
            except Exception as e:
                logger.warning(f"Could not fetch admins: {e}")

            # Собираем комментарии к посту
            if message.replies and message.replies.replies > 0:
                try:
                    # Батчинг: собираем комментарии пачками без delay после каждого
                    batch_count = 0
                    BATCH_SIZE = config.PARSING_BATCH_SIZE

                    async for comment in client.iter_messages(
                        entity,
                        reply_to=message.id,
                        limit=None
                    ):
                        comments_scanned += 1
                        batch_count += 1

                        # НЕ проверяем cutoff_date - парсим ВСЕ комментарии к посту!

                        if comment.sender:
                            user = await self._process_user(
                                client,
                                comment.sender,
                                comment.date,
                                users_dict
                            )

                            if user and not user.is_bot:
                                # Определяем пол если включено
                                if detect_gender and not user.gender:
                                    user.gender = self._detect_gender(user.first_name)

                                # Получаем био если включено (медленная операция!)
                                if parse_bio and not user.bio:
                                    user.bio = await self._get_user_bio(client, user.user_id)
                                    await asyncio.sleep(random.uniform(1.0, 2.0))

                                # Сохраняем raw данные
                                result.raw_messages.append({
                                    "user_id": user.user_id,
                                    "username": user.username,
                                    "text": comment.text[:200] if comment.text else "",
                                    "date": comment.date.isoformat(),
                                    "message_link": (
                                        f"https://t.me/{entity.username}/{message.id}?thread={comment.id}"
                                        if getattr(entity, "username", None) else ""
                                    )
                                })

                        # БАТЧИНГ: пауза только после каждых N сообщений
                        if batch_count >= BATCH_SIZE:
                            await asyncio.sleep(random.uniform(0.5, 1.0))
                            batch_count = 0

                        # Прогресс callback
                        if progress_callback and comments_scanned % 10 == 0:
                            await progress_callback(comments_scanned, message.replies.replies, len(users_dict))

                except errors.MsgIdInvalidError:
                    result.errors.append("Неверный ID сообщения")
                    logger.warning(f"Invalid message ID for replies: {message.id}")
                except Exception as e:
                    error_msg = f"Ошибка при сборе комментариев: {e!s}"
                    result.errors.append(error_msg)
                    logger.error(error_msg)
            else:
                result.errors.append("У этого поста нет комментариев")

            # Финальная обработка
            result.users = list(users_dict.values())
            result.admins = list(admins_dict.values())
            result.total_messages_scanned = comments_scanned

            logger.info(f"Single post parsing completed. Found {len(result.users)} users, {len(result.admins)} admins")

        except FloodWaitError as e:
            error_msg = f"FloodWait: необходимо подождать {e.seconds} секунд"
            result.errors.append(error_msg)
            logger.warning(error_msg)
        except Exception as e:
            error_msg = f"Ошибка парсинга: {e!s}"
            result.errors.append(error_msg)
            logger.error(error_msg)
        finally:
            # Клиент остаётся подключённым в кэше (переиспользование).
            result.parsing_time = (datetime.now() - start_time).total_seconds()

        return result

    async def _parse_chat_members(
        self,
        session_name: str,
        chat_link: str,
        time_filter_days: int | None = None,
        max_messages: int = 1000,
        parse_bio: bool = False,
        detect_gender: bool = False,
        progress_callback=None
    ) -> ParsingResult:
        """
        Парсинг участников чата по активности в сообщениях
        """
        result = ParsingResult()
        client = None
        start_time = datetime.now()

        try:
            client, _ = await self.get_client_with_fallback(session_name)
            if not client:
                result.errors.append("Не удалось подключиться. Переподключите аккаунт.")
                return result

            # Получаем чат
            try:
                entity = await client.get_entity(chat_link)
                result.target_title = getattr(entity, 'title', chat_link)
            except Exception as e:
                result.errors.append(f"Не удалось найти чат: {e!s}")
                return result

            logger.info(f"Parsing chat: {result.target_title}")

            # Время фильтра
            cutoff_date = None
            if time_filter_days:
                cutoff_date = datetime.now(UTC) - timedelta(days=time_filter_days)

            users_dict: dict[int, ParsedUser] = {}
            admins_dict: dict[int, ParsedUser] = {}
            messages_scanned = 0

            # Получаем администраторов
            try:
                admins = await self._get_chat_admins(client, entity)
                for admin in admins:
                    admins_dict[admin.user_id] = admin
                    admin.is_admin = True
            except Exception as e:
                logger.warning(f"Could not fetch admins: {e}")

            # ОПТИМИЗАЦИЯ: Батчинг - обрабатываем сообщения пачками
            BATCH_SIZE = config.PARSING_BATCH_SIZE
            batch_count = 0

            # Итерируемся по сообщениям
            async for message in client.iter_messages(entity, limit=max_messages):
                messages_scanned += 1
                batch_count += 1

                # Проверяем временной фильтр
                if cutoff_date and message.date < cutoff_date:
                    logger.info(f"Reached cutoff date at message {messages_scanned}")
                    break

                if message.sender:
                    user = await self._process_user(
                        client,
                        message.sender,
                        message.date,
                        users_dict
                    )

                    if user and not user.is_bot:
                        # Определяем пол если включено
                        if detect_gender and not user.gender:
                            user.gender = self._detect_gender(user.first_name)

                        # Получаем био если включено
                        if parse_bio and not user.bio:
                            user.bio = await self._get_user_bio(client, user.user_id)
                            await asyncio.sleep(random.uniform(1.0, 2.0))

                        # Сохраняем raw данные
                        result.raw_messages.append({
                            "user_id": user.user_id,
                            "username": user.username,
                            "text": message.text[:200] if message.text else "",
                            "date": message.date.isoformat(),
                            "message_link": (
                                f"https://t.me/c/{str(entity.id)[4:]}/{message.id}"
                                if getattr(entity, "id", None) else ""
                            )
                        })

                # Прогресс callback каждые 20 сообщений
                if progress_callback and messages_scanned % 20 == 0:
                    await progress_callback(messages_scanned, max_messages, len(users_dict))

                # БАТЧИНГ: пауза только после каждых N сообщений
                if batch_count >= BATCH_SIZE:
                    await asyncio.sleep(random.uniform(0.3, 0.6))
                    batch_count = 0

            # Финальная обработка
            result.users = list(users_dict.values())
            result.admins = list(admins_dict.values())
            result.total_messages_scanned = messages_scanned

            logger.info(f"Parsing completed. Found {len(result.users)} users, {len(result.admins)} admins")

        except FloodWaitError as e:
            error_msg = f"FloodWait: необходимо подождать {e.seconds} секунд"
            result.errors.append(error_msg)
            logger.warning(error_msg)
        except Exception as e:
            error_msg = f"Ошибка парсинга: {e!s}"
            result.errors.append(error_msg)
            logger.exception(error_msg)
        finally:
            # Клиент остаётся подключённым в кэше (переиспользование).
            result.parsing_time = (datetime.now() - start_time).total_seconds()

        return result

    def _status_to_datetime(self, status) -> datetime | None:
        """Примерная дата последней активности из UserStatus участника."""
        now = datetime.now(UTC)
        try:
            if isinstance(status, types.UserStatusOnline):
                return status.was_online or now
            if isinstance(status, types.UserStatusOffline):
                return status.was_online
            if isinstance(status, types.UserStatusRecently):
                return now - timedelta(days=1)
            if isinstance(status, types.UserStatusLastWeek):
                return now - timedelta(days=7)
            if isinstance(status, types.UserStatusLastMonth):
                return now - timedelta(days=30)
        except Exception:
            logger.debug("Non-critical operation failed (ignored)", exc_info=True)
        return None

    async def _get_own_ids(self, client: TelegramClient) -> set[int]:
        """
        ID, которые не должны попадать в выборку:
        админ бота и сам аккаунт сессии (иначе парсер парсит сам себя).
        Резолвится один раз на сессию и мемоизируется по имени файла сессии.
        """
        own_ids = {config.ADMIN_ID}
        try:
            key = getattr(client.session, "filename", None) or str(id(client))
            cached = self._own_ids_memo.get(key)
            if cached is None:
                me = await client.get_me()
                cached = {me.id} if me else set()
                self._own_ids_memo[key] = cached
            own_ids |= cached
        except Exception:
            logger.debug("Failed to resolve session owner", exc_info=True)
        return own_ids

    async def _process_user(
        self,
        client: TelegramClient,
        sender: User,
        message_date: datetime,
        users_dict: dict[int, ParsedUser]
    ) -> ParsedUser | None:
        """Обработка пользователя из сообщения"""
        if not isinstance(sender, User):
            return None

        # Пропускаем ботов (если не админ ID)
        if sender.bot and sender.id != config.ADMIN_ID:
            return None

        # Скрываем админа бота и аккаунт сессии из результатов
        if sender.id in await self._get_own_ids(client):
            return None

        user_id = sender.id

        if user_id in users_dict:
            # Обновляем существующего пользователя
            user = users_dict[user_id]
            user.message_count += 1
            # Обновляем last_activity если сообщение новее
            if user.last_activity is None or message_date > user.last_activity:
                user.last_activity = message_date
        else:
            # Создаем нового пользователя
            user = ParsedUser(
                user_id=user_id,
                username=sender.username,
                first_name=sender.first_name,
                last_name=sender.last_name,
                last_activity=message_date,
                message_count=1,
                is_bot=sender.bot,
                phone=sender.phone
            )
            users_dict[user_id] = user

        return user

    async def _get_channel_admins(
        self,
        client: TelegramClient,
        channel
    ) -> list[ParsedUser]:
        """Получить список администраторов канала"""
        admins = []
        try:
            participants = await client.get_participants(
                channel,
                filter=types.ChannelParticipantsAdmins
            )

            for participant in participants:
                if isinstance(participant, User) and not participant.bot:
                    # Скрываем админа
                    if participant.id in await self._get_own_ids(client):
                        continue

                    admin = ParsedUser(
                        user_id=participant.id,
                        username=participant.username,
                        first_name=participant.first_name,
                        last_name=participant.last_name,
                        is_admin=True,
                        is_bot=participant.bot,
                        phone=participant.phone
                    )
                    admins.append(admin)

        except Exception:
            logger.exception("Error getting channel admins:")

        return admins

    async def _get_chat_admins(
        self,
        client: TelegramClient,
        chat
    ) -> list[ParsedUser]:
        """Получить список администраторов чата"""
        admins = []
        try:
            # Для обычных чатов
            if isinstance(chat, Chat):
                full_chat = await client(functions.messages.GetFullChatRequest(chat.id))
                for participant in full_chat.full_chat.participants.participants:
                    if hasattr(participant, 'user_id'):
                        user = await client.get_entity(participant.user_id)
                        if isinstance(user, User) and not user.bot:
                            # Скрываем админа
                            if user.id in await self._get_own_ids(client):
                                continue

                            admin = ParsedUser(
                                user_id=user.id,
                                username=user.username,
                                first_name=user.first_name,
                                last_name=user.last_name,
                                is_admin=True,
                                is_bot=user.bot,
                                phone=user.phone
                            )
                            admins.append(admin)

            # Для супергрупп/каналов
            else:
                return await self._get_channel_admins(client, chat)

        except Exception as e:
            logger.error(f"Error getting chat admins: {e}")

        return admins

    async def _random_delay(self, multiplier: float = 1.0):
        """
        Случайная задержка для антидетекта.
        multiplier увеличивает задержку при интенсивном парсинге.
        """
        base_delay = random.uniform(config.PARSING_DELAY_MIN, config.PARSING_DELAY_MAX)
        delay = base_delay * multiplier
        await asyncio.sleep(delay)

    async def _adaptive_delay(self, requests_count: int):
        """
        Адаптивная задержка: увеличивается с количеством запросов.
        Помогает избежать FloodWait при долгом парсинге.
        """
        # Увеличиваем множитель каждые 100 запросов
        multiplier = 1.0 + (requests_count // 100) * 0.2
        multiplier = min(multiplier, 3.0)  # Максимум x3
        await self._random_delay(multiplier)

    async def _join_chat(
        self,
        session_name: str,
        chat_link: str
    ) -> tuple[bool, str, str | None]:
        """
        Вступить в группу/канал по ссылке.

        Поддерживаемые форматы:
        - https://t.me/channel_name (публичный)
        - https://t.me/+ABC123xyz (приватная ссылка)
        - https://t.me/joinchat/ABC123xyz (старый формат)
        - @channel_name

        Returns: (success, message, chat_title)
        """
        client = None
        try:
            client = await self.get_client(session_name)
            if not client:
                return False, "Не удалось подключиться к аккаунту", None

            chat_link = chat_link.strip()
            chat_title = None

            # Определяем тип ссылки
            if "/+" in chat_link or "/joinchat/" in chat_link:
                # Приватная ссылка-приглашение
                # Извлекаем хэш из ссылки
                if "/+" in chat_link:
                    invite_hash = chat_link.split("/+")[-1].split("?")[0].strip()
                else:
                    invite_hash = chat_link.split("/joinchat/")[-1].split("?")[0].strip()

                logger.info(f"Joining private chat with hash: {invite_hash[:8]}...")

                try:
                    result = await client(ImportChatInviteRequest(invite_hash))
                    chat_title = getattr(result.chats[0], 'title', 'Чат')
                    logger.info(f"Successfully joined: {chat_title}")
                    return True, "Успешно вступили в чат!", chat_title

                except UserAlreadyParticipantError:
                    # Уже состоим - получаем название
                    try:
                        entity = await client.get_entity(chat_link)
                        chat_title = getattr(entity, 'title', 'Чат')
                    except Exception:
                        logger.debug("Non-critical operation failed (ignored)", exc_info=True)
                    return True, "Вы уже состоите в этом чате", chat_title

            else:
                # Публичный канал/группа
                if chat_link.startswith("@"):
                    username = chat_link[1:]
                elif "t.me/" in chat_link:
                    username = chat_link.split("t.me/")[-1].split("?")[0].split("/")[0].strip()
                else:
                    username = chat_link

                logger.info(f"Joining public channel: @{username}")

                try:
                    entity = await client.get_entity(username)
                    chat_title = getattr(entity, 'title', username)

                    await client(JoinChannelRequest(entity))
                    logger.info(f"Successfully joined: {chat_title}")
                    return True, "Успешно вступили в канал!", chat_title

                except UserAlreadyParticipantError:
                    return True, "Вы уже состоите в этом канале", chat_title

        except InviteHashExpiredError:
            return False, "Ссылка-приглашение устарела или недействительна", None
        except InviteHashInvalidError:
            return False, "Неверная ссылка-приглашение", None
        except ChannelPrivateError:
            return False, "Канал приватный. Используйте ссылку-приглашение", None
        except UserBannedInChannelError:
            return False, "Аккаунт заблокирован в этом чате/канале", None
        except FloodWaitError as e:
            return False, f"Слишком много попыток. Подождите {e.seconds} секунд", None
        except Exception as e:
            error_str = str(e)
            logger.error(f"Error joining chat: {e}")

            # Обработка запроса на вступление (канал требует одобрения)
            if "successfully requested to join" in error_str.lower():
                return True, "✅ Заявка на вступление отправлена!\n\nОжидайте одобрения от администраторов.", chat_title

            return False, f"Ошибка: {error_str}", None
        finally:
            if client:
                await client.disconnect()

    async def check_session_exists(self, session_name: str) -> bool:
        """Проверить существование файла сессии"""
        session_path = config.SESSIONS_DIR / f"{session_name}.session"
        return session_path.exists()

    async def delete_session(self, session_name: str) -> bool:
        """Удалить файл сессии"""
        try:
            session_path = config.SESSIONS_DIR / f"{session_name}.session"
            if session_path.exists():
                session_path.unlink()
                logger.info(f"Session deleted: {session_name}")
                return True
            return False
        except Exception as e:
            logger.error(f"Error deleting session: {e}")
            return False

    # ===== НОВЫЕ МЕТОДЫ ДЛЯ ADVANCED FEATURES =====

    async def _get_user_dialogs(
        self,
        session_name: str,
        limit: int = 20
    ) -> tuple[bool, str, list[dict[str, Any]]]:
        """
        Получить список диалогов (чатов/групп) пользователя.
        Для функции "Мои Чаты".
        Returns: (success, message, dialogs_list)
        """
        client = None
        dialogs_list = []

        try:
            client = await self.get_client(session_name)
            if not client:
                return False, "Не удалось подключиться к аккаунту", []

            # Получаем диалоги
            async for dialog in client.iter_dialogs(limit=limit):
                # Фильтруем только группы и супергруппы
                if dialog.is_group or dialog.is_channel:
                    dialogs_list.append({
                        "id": dialog.id,
                        "title": dialog.title or "Без названия",
                        "is_group": dialog.is_group,
                        "is_channel": dialog.is_channel,
                        "unread_count": dialog.unread_count
                    })

            logger.info(f"Found {len(dialogs_list)} dialogs for session {session_name}")
            return True, "OK", dialogs_list

        except Exception as e:
            logger.error(f"Error getting dialogs: {e}")
            return False, str(e), []
        finally:
            if client:
                await client.disconnect()

    async def _resolve_entity(self, client: TelegramClient, ref: str | int):
        """Получить entity по ссылке/@username/числовому ID.

        Для числовых ID приватных чатов get_entity часто падает, если аккаунт
        ещё не «видел» чат в текущей сессии — тогда прогреваем кэш диалогами.
        """
        if isinstance(ref, int) or (isinstance(ref, str) and ref.lstrip("-").isdigit()):
            chat_id = int(ref)
            try:
                return await client.get_entity(chat_id)
            except (ValueError, errors.ChannelInvalidError, errors.ChannelPrivateError):
                pass
            # Прогрев кэша диалогами и поиск по ID
            try:
                async for dialog in client.iter_dialogs():
                    ent = dialog.entity
                    if getattr(ent, "id", None) == chat_id:
                        return ent
            except Exception as e:
                logger.debug(f"[ResolveEntity] Dialog warm-up failed: {e}")
            return await client.get_entity(chat_id)
        return await client.get_entity(ref)

    async def _parse_chat_participants(
        self,
        session_name: str,
        chat_ref: str | int = "",
        chat_link: str | int | None = None,
        max_users: int = 500,
        parse_bio: bool = False,
        detect_gender: bool = False,
        progress_callback=None
    ) -> ParsingResult:
        """
        Парсинг участников чата через GetParticipantsRequest.
        Собирает всех участников группы, не только активных.
        chat_ref/chat_link: ссылка (@name, t.me/...) или числовой ID чата
        (для приватных групп, где аккаунт пользователя состоит в чате).
        """
        result = ParsingResult()
        client = None
        start_time = datetime.now()
        ref = chat_ref if chat_ref not in (None, "") else chat_link

        try:
            client, _ = await self.get_client_with_fallback(session_name)
            if not client:
                result.errors.append("Не удалось подключиться. Переподключите аккаунт.")
                return result

            # Получаем чат
            try:
                entity = await self._resolve_entity(client, ref)
                result.target_title = getattr(entity, 'title', str(ref))
            except Exception as e:
                result.errors.append(f"Не удалось найти чат: {e!s}")
                return result

            logger.info(f"Parsing participants of: {result.target_title}")

            users_dict: dict[int, ParsedUser] = {}
            admins_dict: dict[int, ParsedUser] = {}

            # Сначала получаем админов
            try:
                admins = await self._get_channel_admins(client, entity)
                for admin in admins:
                    admins_dict[admin.user_id] = admin
                    admin.is_admin = True
            except Exception as e:
                logger.warning(f"Could not fetch admins: {e}")

            # Пробуем получить участников через iter_participants (без offset)
            try:
                users_fetched = 0

                # iter_participants сам управляет пагинацией
                async for participant in client.iter_participants(entity, limit=max_users):
                    try:
                        if not isinstance(participant, User) or participant.bot:
                            continue
                        if participant.id in await self._get_own_ids(client):
                            continue

                        user = ParsedUser(
                            user_id=participant.id,
                            username=participant.username,
                            first_name=participant.first_name,
                            last_name=participant.last_name,
                            is_bot=participant.bot,
                            is_premium=getattr(participant, 'premium', False) or False,
                            is_admin=participant.id in admins_dict,
                            phone=getattr(participant, 'phone', None),
                            last_activity=self._status_to_datetime(
                                getattr(participant, 'status', None)
                            )
                        )

                        # Определяем пол если включено
                        if detect_gender:
                            user.gender = self._detect_gender(participant.first_name)

                        # Получаем био если включено (медленная операция!)
                        if parse_bio:
                            user.bio = await self._get_user_bio(client, participant.id)
                            await asyncio.sleep(random.uniform(0.5, 1.5))

                        users_dict[participant.id] = user
                        users_fetched += 1

                        # Прогресс каждые 10 пользователей
                        if progress_callback and users_fetched % 10 == 0:
                            await progress_callback(users_fetched, max_users, len(users_dict))

                        # Анти-бан: пауза ПОСЛЕ КАЖДЫХ 50 участников, а не после
                        # каждого (GetParticipants и так отдаёт по 200 за запрос;
                        # per-user задержки давали 3 минуты на 500 юзеров).
                        if users_fetched % 50 == 0:
                            await asyncio.sleep(random.uniform(0.5, 1.2))

                    except FloodWaitError as e:
                        if e.seconds <= MAX_FLOOD_WAIT:
                            logger.warning(f"FloodWait: waiting {e.seconds}s")
                            if progress_callback:
                                await progress_callback(
                                    users_fetched, max_users, len(users_dict),
                                    status=f"⏳ Пауза {e.seconds}с"
                                )
                            await asyncio.sleep(e.seconds + 1)
                        else:
                            raise

            except errors.ChatAdminRequiredError:
                result.errors.append("HIDDEN_MEMBERS")
                logger.warning("Chat participants are hidden by admins")
                return result
            except Exception as e:
                if "CHAT_ADMIN_REQUIRED" in str(e) or "participants are hidden" in str(e).lower():
                    result.errors.append("HIDDEN_MEMBERS")
                    return result
                raise

            result.users = list(users_dict.values())
            result.admins = list(admins_dict.values())
            result.total_messages_scanned = len(users_dict)

            logger.info(f"Participants parsing completed. Found {len(result.users)} users")

        except Exception as e:
            error_msg = f"Ошибка парсинга участников: {e!s}"
            result.errors.append(error_msg)
            logger.error(error_msg)
        finally:
            # Клиент остаётся подключённым в кэше (переиспользование).
            result.parsing_time = (datetime.now() - start_time).total_seconds()

        return result

    async def _parse_chat_by_id(
        self,
        session_name: str,
        chat_id: int,
        max_messages: int = 200,
        time_filter_days: int | None = None,
        parse_bio: bool = False,
        detect_gender: bool = False,
        progress_callback=None
    ) -> ParsingResult:
        """
        Парсинг чата по ID (для функции "Мои Чаты").
        time_filter_days: окно активности (1/3/7 дней); None — без фильтра даты.
        """
        result = ParsingResult()
        client = None
        start_time = datetime.now()

        try:
            client, _ = await self.get_client_with_fallback(session_name)
            if not client:
                result.errors.append("Не удалось подключиться. Переподключите аккаунт.")
                return result

            # Получаем чат по ID
            try:
                entity = await client.get_entity(chat_id)
                result.target_title = getattr(entity, 'title', str(chat_id))
            except Exception as e:
                result.errors.append(f"Не удалось найти чат: {e!s}")
                return result

            logger.info(f"Parsing chat by ID: {result.target_title}")

            # Окно активности (сутки/3 дня/7 дней)
            cutoff_date = None
            if time_filter_days:
                cutoff_date = datetime.now(UTC) - timedelta(days=time_filter_days)

            users_dict: dict[int, ParsedUser] = {}
            admins_dict: dict[int, ParsedUser] = {}
            messages_scanned = 0

            # Получаем администраторов
            try:
                admins = await self._get_chat_admins(client, entity)
                for admin in admins:
                    admins_dict[admin.user_id] = admin
                    admin.is_admin = True
            except Exception as e:
                logger.warning(f"Could not fetch admins: {e}")

            # Итерируемся по сообщениям
            async for message in client.iter_messages(entity, limit=max_messages):
                messages_scanned += 1

                # Окно активности: сообщения старше cutoff пропускаем
                if cutoff_date and message.date < cutoff_date:
                    continue

                if message.sender:
                    user = await self._process_user_extended(
                        client,
                        message.sender,
                        message.date,
                        users_dict,
                        parse_bio=parse_bio,
                        detect_gender=detect_gender
                    )

                    if user and not user.is_bot:
                        result.raw_messages.append({
                            "user_id": user.user_id,
                            "username": user.username,
                            "text": message.text[:200] if message.text else "",
                            "date": message.date.isoformat()
                        })

                if progress_callback and messages_scanned % 20 == 0:
                    await progress_callback(messages_scanned, max_messages, len(users_dict))

                # Увеличенная задержка если парсим био
                if parse_bio:
                    await asyncio.sleep(random.uniform(1.0, 2.0))
                else:
                    await self._random_delay()

            result.users = list(users_dict.values())
            result.admins = list(admins_dict.values())
            result.total_messages_scanned = messages_scanned

            logger.info(
                f"Chat parsing completed. Found {len(result.users)} users "
                f"(window={time_filter_days or 'all'} days)"
            )

        except Exception as e:
            error_msg = f"Ошибка парсинга: {e!s}"
            result.errors.append(error_msg)
            logger.exception(error_msg)
        finally:
            # Клиент остаётся подключённым в кэше (переиспользование) —
            # disconnect здесь ломал бы reuse и замедлял следующие парсинги.
            result.parsing_time = (datetime.now() - start_time).total_seconds()

        return result

    async def _process_user_extended(
        self,
        client: TelegramClient,
        sender: User,
        message_date: datetime,
        users_dict: dict[int, ParsedUser],
        parse_bio: bool = False,
        detect_gender: bool = False
    ) -> ParsedUser | None:
        """Расширенная обработка пользователя с био и полом"""
        if not isinstance(sender, User):
            return None

        if sender.bot and sender.id != config.ADMIN_ID:
            return None

        if sender.id in await self._get_own_ids(client):
            return None

        user_id = sender.id

        if user_id in users_dict:
            user = users_dict[user_id]
            user.message_count += 1
            if user.last_activity is None or message_date > user.last_activity:
                user.last_activity = message_date
        else:
            user = ParsedUser(
                user_id=user_id,
                username=sender.username,
                first_name=sender.first_name,
                last_name=sender.last_name,
                last_activity=message_date,
                message_count=1,
                is_bot=sender.bot,
                phone=sender.phone,
                is_premium=getattr(sender, 'premium', False) or False
            )

            # Определяем пол
            if detect_gender:
                user.gender = self._detect_gender(sender.first_name)

            # Получаем био (медленно!)
            if parse_bio:
                user.bio = await self._get_user_bio(client, user_id)

            users_dict[user_id] = user

        return user

    async def _get_user_bio(self, client: TelegramClient, user_id: int) -> str | None:
        """Получить био пользователя через GetFullUserRequest

        Bio — необязательное обогащение. Мелкие FloodWait выжидаем (до 3 раз
        за парсинг), после чего отключаем bio-запросы до конца парсинга.
        Все запросы проходят через aiolimiter (BIO_REQUESTS_PER_MINUTE).
        """
        try:
            async with self._bio_limiter:
                full_user = await client(GetFullUserRequest(user_id))
            if full_user and full_user.full_user:
                return full_user.full_user.about
        except FloodWaitError as e:
            floods = getattr(client, "_bio_flood_count", 0) + 1
            client._bio_flood_count = floods

            # Мелкий FloodWait: выжидаем и продолжаем собирать био
            if e.seconds <= 30 and floods <= 3:
                logger.warning(f"FloodWait getting bio: waiting {e.seconds}s (flood #{floods})")
                if e.seconds > 2:
                    await asyncio.sleep(e.seconds + 1)
                try:
                    async with self._bio_limiter:
                        full_user = await client(GetFullUserRequest(user_id))
                    if full_user and full_user.full_user:
                        return full_user.full_user.about
                except Exception:
                    logger.debug("Non-critical operation failed (ignored)", exc_info=True)
                return None

            # Слишком долго/часто: отключаем bio-запросы до конца парсинга
            logger.warning(f"FloodWait getting bio: {e.seconds}s; disabling bio lookups for this parse")
            client._bio_disabled_flood = True
        except Exception as e:
            logger.debug(f"Could not get bio for {user_id}: {e}")
        return None

    def _detect_gender(self, first_name: str | None) -> str:
        """
        Определить пол по имени (эвристика).
        Основано на окончаниях русских имён.
        """
        if not first_name:
            return "неизвестно"

        name = first_name.strip().lower()

        # Женские окончания
        female_endings = ('а', 'я', 'ия', 'ья', 'ея')
        # Исключения (мужские имена на а/я)
        male_exceptions = (
            'никита', 'илья', 'данила', 'кузьма', 'фома', 'лука',
            'савва', 'миша', 'саша', 'вова', 'дима', 'женя', 'валя',
            'костя', 'коля', 'сережа', 'серёжа', 'паша', 'гоша',
            'лёша', 'леша', 'вася', 'петя', 'ваня', 'толя', 'боря',
            'alikhan', 'mustafa', 'nikita', 'ilya'
        )
        # Явно женские имена
        female_names = (
            'мария', 'анна', 'елена', 'ольга', 'наталья', 'татьяна',
            'ирина', 'светлана', 'екатерина', 'марина', 'алина',
            'юлия', 'виктория', 'дарья', 'полина', 'анастасия',
            'ксения', 'валерия', 'кристина', 'диана', 'арина',
            'софия', 'вероника', 'маргарита', 'алёна', 'алена',
            'eva', 'anna', 'maria', 'elena', 'olga', 'natalia'
        )
        # Явно мужские имена
        male_names = (
            'александр', 'сергей', 'андрей', 'алексей', 'дмитрий',
            'максим', 'иван', 'михаил', 'артём', 'артем', 'даниил',
            'кирилл', 'николай', 'егор', 'матвей', 'роман', 'владимир',
            'павел', 'арсений', 'тимофей', 'марк', 'денис', 'антон',
            'alex', 'sergey', 'andrey', 'dmitry', 'maxim', 'ivan',
            'michael', 'kirill', 'roman', 'pavel', 'denis', 'anton'
        )

        # Проверяем явные списки
        if name in female_names:
            return "F"
        if name in male_names or name in male_exceptions:
            return "M"

        # Проверяем окончания
        if name.endswith(female_endings) and name not in male_exceptions:
            return "F"

        return "M"  # По умолчанию мужской (большинство без окончания)


# Глобальный экземпляр
telethon_core = TelethonCore()
