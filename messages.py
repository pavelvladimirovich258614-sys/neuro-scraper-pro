"""
Messages module for NeuroScraper Pro Bot
Centralized storage for all bot text messages

Дизайн: Rich Text / расширенное форматирование (Bot API 9.4)
- HTML: <b>, <i>, <u>, <blockquote>, <blockquote expandable>, <tg-emoji>
"""

from dataclasses import dataclass
import config
import premium


@dataclass(frozen=True)
class BotMessages:
    """Все текстовые сообщения бота"""

    # === Главное меню ===
    WELCOME = f"""
{premium.tg("rocket")} <b><u>NeuroScraper Pro</u></b>

{premium.tg("chart")} <i>Профессиональный парсер аудитории Telegram</i>

<blockquote expandable>{premium.tg("chart")} <b>Парсинг каналов</b> — комментаторы постов
{premium.tg("group")} <b>Парсинг чатов</b> — участники и активные
{premium.tg("list")} <b>Мои Чаты</b> — закрытые группы
{premium.tg("settings")} <b>Фильтры</b> — день / неделя / месяц / 3 месяца
{premium.tg("premium")} <b>Отчёты</b> — Excel + TXT, статистика
{premium.tg("success")} <b>Многоаккаунтность</b> — закрытые чаты</blockquote>

{premium.tg("premium")} <b>Ваш лимит:</b> {{limit}} бесплатных парсингов

{premium.tg("success")} <i>Выберите действие в меню ниже:</i>
"""

    MAIN_MENU = f"""{premium.tg("back")} <b><u>Главное меню</u></b>

{premium.tg("success")} <i>Выберите действие:</i>"""

    # === Лимиты ===
    LIMIT_PREMIUM = f"""
{premium.tg("premium")} <b><u>Премиум активен!</u></b>

{premium.tg("success")} У вас <b>безлимитный</b> доступ ко всем функциям бота.
"""

    LIMIT_INFO = f"""
{premium.tg("chart")} <b><u>Ваш лимит</u></b>

{premium.tg("rocket")} Осталось парсингов: <b>{{remaining}}</b> из {{total}}

{premium.tg("success")} <i>Каждый парсинг — полный отчёт в Excel и TXT.</i>

{premium.tg("premium")} <i>Для безлимита — премиум подписка.</i>
"""

    LIMIT_EXCEEDED = f"""
{premium.tg("danger")} <b><u>Лимит исчерпан ({{used}}/{{total}})</u></b>

{premium.tg("danger")} Бесплатные парсинги закончились.

<blockquote>{premium.tg("premium")} Купить подписку
{premium.tg("ref")} Пригласить друга — <b>+2 парсинга</b></blockquote>
"""

    # === Парсинг ===
    PARSING_START = f"""{premium.tg("rocket")} <b><u>Начинаем парсинг...</u></b>

{premium.tg("settings")} Подготовка..."""

    PARSING_PROGRESS = f"""
{premium.tg("rocket")} <b><u>Парсинг в процессе...</u></b>

{premium.tg("chart")} Просканировано: <b>{{scanned}}</b>
{premium.tg("group")} Найдено пользователей: <b>{{users_found}}</b>

{premium.tg("settings")} <i>Пожалуйста, подождите...</i>
"""

    PARSING_PROGRESS_WITH_STATUS = f"""
{premium.tg("rocket")} <b><u>Парсинг в процессе...</u></b>

{premium.tg("chart")} Просканировано: <b>{{scanned}}</b>
{premium.tg("group")} Найдено пользователей: <b>{{users_found}}</b>

{premium.tg("danger")} {{status}}

{premium.tg("settings")} <i>Пожалуйста, подождите...</i>
"""

    PARSING_COMPLETE = f"""
{premium.tg("success")} <b><u>Парсинг завершён!</u></b>

<blockquote>{premium.tg("target")} Цель: <b>{{target}}</b>
{premium.tg("group")} Пользователей: <b>{{users}}</b>
{premium.tg("premium")} Администраторов: <b>{{admins}}</b>
{premium.tg("chart")} Сообщений просканировано: <b>{{messages}}</b>
{premium.tg("settings")} Время: <b>{{time}}</b> сек</blockquote>
"""

    PARSING_COMPLETE_WITH_LIMIT = f"""
{premium.tg("success")} <b><u>Парсинг завершён!</u></b>

<blockquote>{premium.tg("target")} Цель: <b>{{target}}</b>
{premium.tg("group")} Пользователей: <b>{{users}}</b>
{premium.tg("premium")} Администраторов: <b>{{admins}}</b>
{premium.tg("chart")} Сообщений просканировано: <b>{{messages}}</b>
{premium.tg("settings")} Время: <b>{{time}}</b> сек</blockquote>

{premium.tg("premium")} Осталось парсингов: <b>{{remaining}}</b>
"""

    CREATING_REPORTS = f"{premium.tg('settings')} Создаём отчёты..."
    SENDING_FILES = f"{premium.tg('rocket')} Отправляем файлы..."

    # === Ввод ссылок ===
    ENTER_CHANNEL_LINK = f"""
{premium.tg("target")} <b><u>Ссылка на канал</u></b>

{premium.tg("chart")} Бот соберёт комментаторов последних постов.

<blockquote>{premium.tg("success")} https://t.me/channel_name
{premium.tg("success")} @channel_name</blockquote>

{premium.tg("danger")} <i>Убедитесь, что ссылка правильная!</i>
"""

    ENTER_POST_LINK = f"""
{premium.tg("target")} <b><u>Ссылка на пост</u></b>

{premium.tg("chart")} Бот соберёт комментаторов только этого поста.

<blockquote>{premium.tg("settings")} Формат: https://t.me/channel_name/123
{premium.tg("success")} Пример: https://t.me/durov/283</blockquote>

{premium.tg("danger")} <i>Ссылка должна вести на конкретный пост!</i>
"""

    ENTER_CHAT_LINK = f"""
{premium.tg("group")} <b><u>Ссылка на чат</u></b>

<blockquote>{premium.tg("success")} https://t.me/chat_name
{premium.tg("success")} https://t.me/joinchat/xxxxx
{premium.tg("success")} @chat_name</blockquote>

{premium.tg("danger")} <i>Убедитесь, что ссылка правильная!</i>
"""

    # === Ошибки ===
    ERROR_GENERIC = f"{premium.tg('danger')} <b>Ошибка:</b> {{error}}"
    ERROR_PARSING = f"{premium.tg('danger')} <b>Ошибка парсинга:</b>\n\n{{error}}"
    ERROR_REPORTS = f"{premium.tg('danger')} Ошибка при создании отчётов"
    ERROR_SESSION_NOT_FOUND = "Не удалось подключиться к сессии"

    # === Добавление аккаунта ===
    ADD_ACCOUNT_START = f"""
{premium.tg("plus")} <b><u>Добавление аккаунта</u></b>

{premium.tg("settings")} Отправьте номер телефона в международном формате.

<blockquote>{premium.tg("success")} +79991234567
{premium.tg("success")} +380501234567
{premium.tg("success")} +77051234567</blockquote>

{premium.tg("danger")} <i>Убедитесь, что номер указан правильно!</i>
"""

    ADD_ACCOUNT_CODE_SENT = f"""
{premium.tg("success")} Код отправлен на номер <b>{{phone}}</b>

{premium.tg("settings")} Введите код из Telegram (5 цифр):
"""

    ADD_ACCOUNT_2FA_REQUIRED = f"""
{premium.tg("premium")} <b><u>Требуется пароль 2FA</u></b>

{premium.tg("settings")} Введите пароль двухфакторной аутентификации:
"""

    ADD_ACCOUNT_SUCCESS = f"""
{premium.tg("success")} <b><u>Аккаунт добавлен!</u></b>

{premium.tg("list")} Номер: <b>{{phone}}</b>
{premium.tg("success")} <i>Теперь этот аккаунт можно использовать для парсинга закрытых чатов.</i>
"""

    PHONE_FORMAT_ERROR = f"{premium.tg('danger')} Неверный формат номера!\n\n{premium.tg('settings')} Используйте формат: +79991234567"

    # === Прочее ===
    CANCELLED = f"{premium.tg('danger')} Действие отменено"

    NO_ACCOUNTS = f"""
{premium.tg("list")} <b><u>Мои аккаунты</u></b>

{premium.tg("danger")} У вас пока нет добавленных аккаунтов.

{premium.tg("success")} <i>Добавьте аккаунт для парсинга закрытых чатов.</i>
"""

    @classmethod
    def get_welcome(cls) -> str:
        return cls.WELCOME.format(limit=config.FREE_PARSING_LIMIT)

    @classmethod
    def get_limit_info(cls, remaining: int) -> str:
        return cls.LIMIT_INFO.format(
            remaining=remaining,
            total=config.FREE_PARSING_LIMIT
        )

    @classmethod
    def get_limit_exceeded(cls) -> str:
        return cls.LIMIT_EXCEEDED.format(
            used=config.FREE_PARSING_LIMIT,
            total=config.FREE_PARSING_LIMIT
        )


# Экспортируем как синглтон для удобства импорта
messages = BotMessages()
