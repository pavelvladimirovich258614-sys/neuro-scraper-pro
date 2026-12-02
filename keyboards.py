"""
Keyboards module for NeuroScraper Pro Bot
Contains all inline keyboards for bot navigation

Дизайн (Bot API 9.4 / Rich Text):
- style: primary (синий) / success (зелёный) / danger (красный)
- icon_custom_emoji_id: премиум-иконка перед текстом кнопки
- стандартные эмодзи из текстов кнопок убраны
"""

from typing import Any

from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder

import config
import premium

# ===== ФАБРИКА КНОПОК (единый стиль) =====

def _btn(
    text: str,
    callback_data: str | None = None,
    url: str | None = None,
    style: str = "primary",
    icon: str | None = None,
) -> InlineKeyboardButton:
    """Кнопка в едином стиле: цвет + премиум-иконка.

    style: primary (синий) / success (зелёный) / danger (красный)
    icon:  ключ из premium.EMOJI
    """
    if url is not None:
        return InlineKeyboardButton(
            text=text,
            url=url,
            style=style,
            icon_custom_emoji_id=premium.icon(icon) if icon else None,
        )
    return InlineKeyboardButton(
        text=text,
        callback_data=callback_data,
        style=style,
        icon_custom_emoji_id=premium.icon(icon) if icon else None,
    )


# ===== ПРОВЕРКА ПОДПИСКИ НА КАНАЛ =====

# Константы для проверки подписки (источник правды — config/.env).
# Реэкспорт сохранён для обратной совместимости со старыми импортами.
SUBSCRIPTION_CHANNEL_ID = config.SUBSCRIPTION_CHANNEL_ID
SUBSCRIPTION_CHANNEL_LINK = config.SUBSCRIPTION_CHANNEL_LINK


def get_subscription_check_menu() -> InlineKeyboardMarkup:
    """Меню проверки подписки на канал"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Проверить подписку", callback_data="check_subscription",
             style="success", icon="success")
    )
    builder.row(
        _btn("Подписаться", url=SUBSCRIPTION_CHANNEL_LINK,
             style="primary", icon="channel")
    )
    return builder.as_markup()


def get_not_subscribed_menu() -> InlineKeyboardMarkup:
    """Меню когда пользователь не подписан"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Подписаться", url=SUBSCRIPTION_CHANNEL_LINK,
             style="success", icon="channel")
    )
    builder.row(
        _btn("Проверить снова", callback_data="check_subscription",
             style="primary", icon="success")
    )
    return builder.as_markup()


def get_unsubscribed_menu() -> InlineKeyboardMarkup:
    """Меню когда пользователь ОТПИСАЛСЯ от канала (был подписан, но отписался)"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Подписаться", url=SUBSCRIPTION_CHANNEL_LINK,
             style="success", icon="channel")
    )
    builder.row(
        _btn("Проверить подписку", callback_data="check_subscription",
             style="primary", icon="success")
    )
    return builder.as_markup()


def get_main_menu() -> InlineKeyboardMarkup:
    """Главное меню бота"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Парсинг каналов", callback_data="channel_menu",
             style="primary", icon="chart")
    )
    builder.row(
        _btn("Парсинг чатов (группы)", callback_data="parse_chat",
             style="primary", icon="group")
    )
    builder.row(
        _btn("Чаты и каналы (каталоги)", callback_data="catalog_menu",
             style="success", icon="globe")
    )
    builder.row(
        _btn("Добавить аккаунт", callback_data="add_account",
             style="success", icon="plus"),
        _btn("Мои аккаунты", callback_data="my_accounts",
             style="primary", icon="list"),
    )
    builder.row(
        _btn("Помощь", callback_data="help",
             style="primary", icon="help"),
    )
    return builder.as_markup()


def get_channel_parsing_menu() -> InlineKeyboardMarkup:
    """Меню выбора режима парсинга каналов"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Последние посты", callback_data="parse_channel_posts",
             style="primary", icon="chart")
    )
    builder.row(
        _btn("Конкретный пост", callback_data="parse_channel_single",
             style="primary", icon="target")
    )
    builder.row(
        _btn("Назад", callback_data="back_to_main",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_time_filter_menu() -> InlineKeyboardMarkup:
    """Меню выбора временного фильтра"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("За 1 день (24 часа)", callback_data="time_day",
             style="primary", icon="success")
    )
    builder.row(
        _btn("За неделю (7 дней)", callback_data="time_week",
             style="primary", icon="success")
    )
    builder.row(
        _btn("За месяц (30 дней)", callback_data="time_month",
             style="primary", icon="success")
    )
    builder.row(
        _btn("За 3 месяца (90 дней)", callback_data="time_3months",
             style="primary", icon="success")
    )
    builder.row(
        _btn("За всё время (Макс 500)", callback_data="time_alltime",
             style="primary", icon="premium")
    )
    builder.row(
        _btn("Назад", callback_data="back_to_main",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_parsing_options_menu(parse_bio: bool = False, detect_gender: bool = False) -> InlineKeyboardMarkup:
    """Меню настроек перед вводом ссылки (toggles Bio/Gender)"""
    builder = InlineKeyboardBuilder()

    builder.row(
        _btn(f"Парсить Био: {'ВКЛ' if parse_bio else 'ВЫКЛ'}",
             callback_data="toggle_bio",
             style="success" if parse_bio else "danger",
             icon="settings")
    )
    builder.row(
        _btn(f"Определять Пол: {'ВКЛ' if detect_gender else 'ВЫКЛ'}",
             callback_data="toggle_gender",
             style="success" if detect_gender else "danger",
             icon="settings")
    )
    builder.row(
        _btn("Начать парсинг", callback_data="confirm_parsing_options",
             style="success", icon="rocket")
    )
    builder.row(
        _btn("Назад", callback_data="back_to_main",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_session_selection_menu(sessions: list) -> InlineKeyboardMarkup:
    """Меню выбора сессии для парсинга"""
    builder = InlineKeyboardBuilder()

    # Системная сессия (всегда доступна)
    builder.row(
        _btn("Системная сессия", callback_data="session_system",
             style="primary", icon="premium")
    )

    # Сессии пользователя
    if sessions:
        for session in sessions:
            phone = session["phone_number"]
            session_name = session["session_name"]
            # Маскируем часть номера для безопасности
            masked_phone = phone[:4] + "***" + phone[-4:] if len(phone) > 8 else phone
            builder.row(
                _btn(f"{masked_phone} (ваш аккаунт)",
                     callback_data=f"session_{session_name}",
                     style="primary", icon="list")
            )

    builder.row(
        _btn("Добавить аккаунт", callback_data="add_account",
             style="success", icon="plus")
    )

    builder.row(
        _btn("Отмена", callback_data="back_to_main",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_back_button() -> InlineKeyboardMarkup:
    """Кнопка 'Назад'"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Назад", callback_data="back_to_main",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_cancel_button() -> InlineKeyboardMarkup:
    """Кнопка 'Отмена'"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Отмена", callback_data="cancel",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_admin_menu() -> InlineKeyboardMarkup:
    """Админ-панель"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Выдать премиум", callback_data="admin_give_premium",
             style="success", icon="premium"),
        _btn("Забрать премиум", callback_data="admin_revoke_premium",
             style="danger", icon="premium"),
    )
    builder.row(
        _btn("Добавить админа", callback_data="admin_add_admin",
             style="success", icon="plus"),
        _btn("Убрать админа", callback_data="admin_remove_admin",
             style="danger", icon="plus"),
    )
    builder.row(
        _btn("Список админов", callback_data="admin_list_admins",
             style="primary", icon="list")
    )
    builder.row(
        _btn("Общая статистика", callback_data="admin_stats",
             style="primary", icon="chart"),
        _btn("Пользователи", callback_data="admin_user_stats",
             style="primary", icon="group"),
    )
    # Кнопки рассылок
    builder.row(
        _btn("Массовая рассылка", callback_data="admin_broadcast_all",
             style="primary", icon="channel"),
        _btn("Рассылка по ID", callback_data="admin_broadcast_ids",
             style="primary", icon="target"),
    )
    builder.row(
        _btn("Главное меню", callback_data="back_to_main",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_parsing_progress_menu() -> InlineKeyboardMarkup:
    """Меню во время парсинга"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Остановить", callback_data="stop_parsing",
             style="danger", icon="danger")
    )
    return builder.as_markup()


def get_my_accounts_menu(sessions: list) -> InlineKeyboardMarkup:
    """Меню 'Мои аккаунты' со списком аккаунтов"""
    builder = InlineKeyboardBuilder()

    # Кнопка добавления аккаунта
    builder.row(
        _btn("Добавить аккаунт", callback_data="add_account",
             style="success", icon="plus")
    )

    # Кнопка вступления в чат (если есть аккаунты)
    if sessions:
        builder.row(
            _btn("Вступить в чат/канал", callback_data="join_chat_menu",
                 style="primary", icon="group")
        )

    # Список аккаунтов пользователя
    for session in sessions:
        phone = session["phone_number"]
        session_name = session["session_name"]
        builder.row(
            _btn(phone, callback_data=f"view_account_{session_name}",
                 style="primary", icon="list")
        )

    builder.row(
        _btn("Главное меню", callback_data="back_to_main",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_join_chat_session_menu(sessions: list) -> InlineKeyboardMarkup:
    """Меню выбора аккаунта для вступления в чат"""
    builder = InlineKeyboardBuilder()

    for session in sessions:
        phone = session["phone_number"]
        session_name = session["session_name"]
        masked_phone = phone[:4] + "***" + phone[-4:] if len(phone) > 8 else phone
        builder.row(
            _btn(masked_phone, callback_data=f"join_with_{session_name}",
                 style="primary", icon="list")
        )

    builder.row(
        _btn("Назад", callback_data="my_accounts",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_account_actions_menu(session_name: str, phone: str) -> InlineKeyboardMarkup:
    """Меню действий с конкретным аккаунтом"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Удалить аккаунт", callback_data=f"delete_session_{session_name}",
             style="danger", icon="danger")
    )
    builder.row(
        _btn("К списку аккаунтов", callback_data="my_accounts",
             style="primary", icon="back")
    )
    return builder.as_markup()


def get_confirm_delete_menu(session_name: str) -> InlineKeyboardMarkup:
    """Подтверждение удаления аккаунта"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Да, удалить", callback_data=f"confirm_delete_{session_name}",
             style="danger", icon="danger")
    )
    builder.row(
        _btn("Отмена", callback_data="my_accounts",
             style="primary", icon="back")
    )
    return builder.as_markup()


def get_help_menu() -> InlineKeyboardMarkup:
    """Меню помощи"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Как парсить каналы", callback_data="help_channels",
             style="primary", icon="chart")
    )
    builder.row(
        _btn("Как парсить чаты", callback_data="help_chats",
             style="primary", icon="group")
    )
    builder.row(
        _btn("Как добавить аккаунт", callback_data="help_account",
             style="primary", icon="plus")
    )
    builder.row(
        _btn("Связаться с поддержкой", url=config.SUPPORT_LINK,
             style="success", icon="help")
    )
    builder.row(
        _btn("Главное меню", callback_data="back_to_main",
             style="danger", icon="back")
    )
    return builder.as_markup()


# ===== НОВЫЕ РЕЖИМЫ ПАРСИНГА ЧАТОВ (Feature 1) =====

def get_chat_parsing_mode_menu() -> InlineKeyboardMarkup:
    """Меню выбора режима парсинга чатов"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Участники (из списка)", callback_data="chat_mode_members",
             style="primary", icon="group")
    )
    builder.row(
        _btn("Активные (кто писал)", callback_data="chat_mode_active",
             style="primary", icon="chart")
    )
    builder.row(
        _btn("Мои Чаты", callback_data="chat_mode_dialogs",
             style="primary", icon="list")
    )
    builder.row(
        _btn("Назад", callback_data="back_to_main",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_dialogs_menu(dialogs: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    """Меню выбора чата из списка диалогов пользователя"""
    builder = InlineKeyboardBuilder()

    for dialog in dialogs[:20]:  # Максимум 20 чатов
        title = dialog.get("title", "Без названия")
        chat_id = dialog.get("id")
        # Обрезаем длинные названия
        if len(title) > 30:
            title = title[:27] + "..."

        builder.row(
            _btn(title, callback_data=f"dialog_{chat_id}",
                 style="primary", icon="group")
        )

    builder.row(
        _btn("Назад", callback_data="parse_chat",
             style="danger", icon="back")
    )
    return builder.as_markup()


# ===== НАСТРОЙКИ ПАРСИНГА (Feature 2) =====

def get_parsing_settings_menu(
    parse_bio: bool = False,
    detect_gender: bool = False,
    limit: int = 200
) -> InlineKeyboardMarkup:
    """Меню настроек перед парсингом"""
    builder = InlineKeyboardBuilder()

    # Переключатель Био
    builder.row(
        _btn(f"Парсить Био: {'ВКЛ' if parse_bio else 'ВЫКЛ'}",
             callback_data="toggle_bio",
             style="success" if parse_bio else "danger",
             icon="settings")
    )

    # Переключатель Пола
    builder.row(
        _btn(f"Определять Пол: {'ВКЛ' if detect_gender else 'ВЫКЛ'}",
             callback_data="toggle_gender",
             style="success" if detect_gender else "danger",
             icon="settings")
    )

    # Лимит
    limit_text = f"Лимит: {limit}" if limit < 500 else "Лимит: Макс (500)"
    builder.row(
        _btn(limit_text, callback_data="set_limit",
             style="primary", icon="premium")
    )

    # Кнопка начала парсинга
    builder.row(
        _btn("Начать парсинг", callback_data="start_parsing_with_settings",
             style="success", icon="rocket")
    )

    builder.row(
        _btn("Назад", callback_data="back_to_main",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_active_time_menu() -> InlineKeyboardMarkup:
    """Меню выбора окна активности: сутки / 3 дня / 7 дней"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("За сутки (24 часа)", callback_data="time_day",
             style="primary", icon="success")
    )
    builder.row(
        _btn("За 3 дня", callback_data="time_3days",
             style="primary", icon="success")
    )
    builder.row(
        _btn("За 7 дней", callback_data="time_week",
             style="primary", icon="success")
    )
    builder.row(
        _btn("◀️ Назад", callback_data="parse_chat",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_dialog_mode_menu() -> InlineKeyboardMarkup:
    """Меню режима парсинга выбранного диалога (Мои Чаты)"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("👥 Все участники (список)", callback_data="dmode_members",
             style="primary", icon="group")
    )
    builder.row(
        _btn("⚡️ Активные за сутки", callback_data="dmode_active_1",
             style="primary", icon="chart")
    )
    builder.row(
        _btn("⚡️ Активные за 3 дня", callback_data="dmode_active_3",
             style="primary", icon="chart")
    )
    builder.row(
        _btn("⚡️ Активные за 7 дней", callback_data="dmode_active_7",
             style="primary", icon="chart")
    )
    builder.row(
        _btn("◀️ Назад к чатам", callback_data="parse_chat",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_posts_limit_menu() -> ReplyKeyboardMarkup:
    """Reply-клавиатура быстрого выбора лимита постов/участников"""
    builder = ReplyKeyboardBuilder()
    builder.row(
        KeyboardButton(text="200"),
        KeyboardButton(text="300"),
        KeyboardButton(text="500")
    )
    return builder.as_markup(resize_keyboard=True, one_time_keyboard=True)


def get_limit_input_keyboard() -> ReplyKeyboardMarkup:
    """Reply-клавиатура для ввода лимита"""
    builder = ReplyKeyboardBuilder()
    builder.row(
        KeyboardButton(text="200"),
        KeyboardButton(text="300"),
        KeyboardButton(text="500")
    )
    return builder.as_markup(resize_keyboard=True, one_time_keyboard=True)


def get_remove_keyboard():
    """Убрать Reply-клавиатуру"""
    from aiogram.types import ReplyKeyboardRemove
    return ReplyKeyboardRemove()


# ===== ВЫБОР ДЛЯ СКРЫТЫХ УЧАСТНИКОВ =====

def get_hidden_members_menu() -> InlineKeyboardMarkup:
    """Меню когда участники чата скрыты"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Спарсить активных (кто писал)", callback_data="parse_active_instead",
             style="success", icon="chart")
    )
    builder.row(
        _btn("Назад", callback_data="back_to_main",
             style="danger", icon="back")
    )
    return builder.as_markup()


# ===== КАТАЛОГИ ЧАТОВ И КАНАЛОВ =====

def get_catalog_menu() -> InlineKeyboardMarkup:
    """Меню раздела «Чаты и каналы» (каталоги)"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Каналы", callback_data="catalog_channels",
             style="primary", icon="tv"),
        _btn("Чаты", callback_data="catalog_chats",
             style="primary", icon="chat"),
    )
    builder.row(
        _btn("Искать каналы", callback_data="catalog_search_channels",
             style="success", icon="search"),
    )
    builder.row(
        _btn("Искать чаты", callback_data="catalog_search_chats",
             style="success", icon="search"),
    )
    builder.row(
        _btn("Назад", callback_data="back_to_main",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_catalog_source_menu(kind: str) -> InlineKeyboardMarkup:
    """Меню выбора источника каталога для каналов/чатов.

    Источники с платными API (TgStat, VK) показываются только если
    настроены токены в .env.
    """
    builder = InlineKeyboardBuilder()
    if kind == "channel":
        builder.row(
            _btn("tgsearch.org — каталог + топ", callback_data="catalog_src_tgsearch_channel",
                 style="primary", icon="globe")
        )
        builder.row(
            _btn("telegram.menu — топ каналов", callback_data="catalog_src_tmenu_channel",
                 style="primary", icon="star2")
        )
        builder.row(
            _btn("Каталоги в Telegram", callback_data="catalog_src_tg_cats_channel",
                 style="primary", icon="list")
        )
        if config.TGSTAT_API_TOKEN:
            builder.row(
                _btn("TgStat API (поиск)", callback_data="catalog_src_tgstat_channel",
                     style="success", icon="premium")
            )
        if config.VK_API_TOKEN:
            builder.row(
                _btn("VK — сообщества", callback_data="catalog_src_vk_channel",
                     style="success", icon="globe")
            )
    else:
        builder.row(
            _btn("tgsearch.org — каталог", callback_data="catalog_src_tgsearch_chat",
                 style="primary", icon="globe")
        )
        builder.row(
            _btn("Каталоги в Telegram", callback_data="catalog_src_tg_cats_chat",
                 style="primary", icon="list")
        )
    builder.row(
        _btn("Назад", callback_data="catalog_menu",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_catalog_cancel_menu() -> InlineKeyboardMarkup:
    """Кнопка отмены при вводе поискового запроса"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Отмена", callback_data="catalog_menu",
             style="danger", icon="back")
    )
    return builder.as_markup()


# ===== КЛАВИАТУРЫ РАССЫЛКИ (Admin Broadcast) =====

def get_broadcast_photo_menu() -> InlineKeyboardMarkup:
    """Меню для шага 'Картинка' в рассылке"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Пропустить", callback_data="broadcast_skip_photo",
             style="primary", icon="success")
    )
    builder.row(
        _btn("Отмена", callback_data="broadcast_cancel",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_broadcast_photo_edit_menu() -> InlineKeyboardMarkup:
    """Меню после загрузки фото"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Далее", callback_data="broadcast_photo_next",
             style="success", icon="rocket")
    )
    builder.row(
        _btn("Заменить фото", callback_data="broadcast_replace_photo",
             style="primary", icon="settings")
    )
    builder.row(
        _btn("Удалить фото", callback_data="broadcast_delete_photo",
             style="danger", icon="danger")
    )
    builder.row(
        _btn("Отмена", callback_data="broadcast_cancel",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_broadcast_text_menu() -> InlineKeyboardMarkup:
    """Меню для шага 'Текст' в рассылке"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Отмена", callback_data="broadcast_cancel",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_broadcast_text_edit_menu() -> InlineKeyboardMarkup:
    """Меню после ввода текста"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Далее", callback_data="broadcast_text_next",
             style="success", icon="rocket")
    )
    builder.row(
        _btn("Редактировать текст", callback_data="broadcast_edit_text",
             style="primary", icon="settings")
    )
    builder.row(
        _btn("Отмена", callback_data="broadcast_cancel",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_broadcast_button_menu() -> InlineKeyboardMarkup:
    """Меню для шага 'URL-кнопка' в рассылке"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Добавить кнопку", callback_data="broadcast_add_button",
             style="success", icon="plus")
    )
    builder.row(
        _btn("Пропустить", callback_data="broadcast_skip_button",
             style="primary", icon="success")
    )
    builder.row(
        _btn("Отмена", callback_data="broadcast_cancel",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_broadcast_button_input_menu() -> InlineKeyboardMarkup:
    """Меню для ввода данных кнопки"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Назад", callback_data="broadcast_button_back",
             style="primary", icon="back")
    )
    builder.row(
        _btn("Отмена", callback_data="broadcast_cancel",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_broadcast_button_edit_menu() -> InlineKeyboardMarkup:
    """Меню после добавления кнопки"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Далее", callback_data="broadcast_button_next",
             style="success", icon="rocket")
    )
    builder.row(
        _btn("Изменить кнопку", callback_data="broadcast_add_button",
             style="primary", icon="settings")
    )
    builder.row(
        _btn("Удалить кнопку", callback_data="broadcast_delete_button",
             style="danger", icon="danger")
    )
    builder.row(
        _btn("Отмена", callback_data="broadcast_cancel",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_broadcast_pin_menu(pin_enabled: bool = False) -> InlineKeyboardMarkup:
    """Меню для шага 'Закрепление' в рассылке (Toggle)"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn(f"Закрепить: {'ВКЛ' if pin_enabled else 'ВЫКЛ'}",
             callback_data="broadcast_toggle_pin",
             style="success" if pin_enabled else "danger",
             icon="settings")
    )
    builder.row(
        _btn("Далее (Предпросмотр)", callback_data="broadcast_preview",
             style="success", icon="rocket")
    )
    builder.row(
        _btn("Отмена", callback_data="broadcast_cancel",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_broadcast_preview_menu() -> InlineKeyboardMarkup:
    """Меню предпросмотра перед отправкой"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Отправить", callback_data="broadcast_send",
             style="success", icon="rocket")
    )
    builder.row(
        _btn("Редактировать", callback_data="broadcast_edit",
             style="primary", icon="settings")
    )
    builder.row(
        _btn("Отмена", callback_data="broadcast_cancel",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_broadcast_edit_menu() -> InlineKeyboardMarkup:
    """Меню выбора что редактировать"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Картинка", callback_data="broadcast_edit_photo_step",
             style="primary", icon="target")
    )
    builder.row(
        _btn("Текст", callback_data="broadcast_edit_text_step",
             style="primary", icon="chart")
    )
    builder.row(
        _btn("Кнопка", callback_data="broadcast_edit_button_step",
             style="primary", icon="plus")
    )
    builder.row(
        _btn("Закрепление", callback_data="broadcast_edit_pin_step",
             style="primary", icon="settings")
    )
    builder.row(
        _btn("К предпросмотру", callback_data="broadcast_preview",
             style="danger", icon="back")
    )
    return builder.as_markup()


def get_broadcast_url_button(text: str, url: str) -> InlineKeyboardMarkup:
    """Создать клавиатуру с URL-кнопкой для рассылки"""
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text=text,
            url=url
        )
    )
    return builder.as_markup()


def get_broadcast_confirm_cancel_menu() -> InlineKeyboardMarkup:
    """Подтверждение отмены рассылки"""
    builder = InlineKeyboardBuilder()
    builder.row(
        _btn("Да, отменить", callback_data="broadcast_confirm_cancel",
             style="danger", icon="danger")
    )
    builder.row(
        _btn("Вернуться", callback_data="broadcast_preview",
             style="primary", icon="back")
    )
    return builder.as_markup()
