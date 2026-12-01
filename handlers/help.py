"""
Help & Limit Handlers
Раздел помощи и информация о лимите пользователя.
Вынесено из user_handlers — это изолированные leaf-хендлеры без FSM.
"""

import logging
from aiogram import Router, F
from aiogram.types import CallbackQuery

import keyboards
import premium

logger = logging.getLogger(__name__)

router = Router()


# Помощь
@router.callback_query(F.data == "help")
async def show_help(callback: CallbackQuery):
    """Показать меню помощи"""
    await callback.message.edit_text(
        f"{premium.tg('help')} <b><u>Раздел помощи</u></b>\n\n"
        f"{premium.tg('success')} <i>Выберите интересующую тему:</i>",
        reply_markup=keyboards.get_help_menu(),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "help_channels")
async def help_channels(callback: CallbackQuery):
    """Помощь по парсингу каналов"""
    text = f"""
{premium.tg("chart")} <b><u>Как парсить каналы</u></b>

{premium.tg("target")} <b>Что это?</b>
{premium.tg("success")} <i>Сбор активных пользователей из комментариев к постам в Telegram-каналах.</i>

{premium.tg("settings")} <b>Как это работает:</b>
<blockquote>1️⃣ Выберите «Парсинг каналов» в главном меню
2️⃣ Выберите временной фильтр (день/неделя/месяц/3 месяца)
3️⃣ Отправьте ссылку на канал (например: https://t.me/channel_name)
4️⃣ Дождитесь завершения парсинга
5️⃣ Получите два файла:
{premium.tg("chart")} Excel с полной информацией
{premium.tg("list")} TXT со списком юзернеймов</blockquote>

{premium.tg("premium")} <b>Что вы получите:</b>
<blockquote expandable>{premium.tg("success")} Список активных пользователей
{premium.tg("list")} Юзернеймы и ID
{premium.tg("settings")} Дата последней активности
{premium.tg("chart")} Количество сообщений
{premium.tg("premium")} Отдельный список админов</blockquote>

{premium.tg("help")} <b>Примечание:</b>
<i>Для парсинга публичных каналов используйте системную сессию.</i>
"""
    await callback.message.edit_text(
        text,
        reply_markup=keyboards.get_help_menu(),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "help_chats")
async def help_chats(callback: CallbackQuery):
    """Помощь по парсингу чатов"""
    text = f"""
{premium.tg("group")} <b><u>Как парсить чаты</u></b>

{premium.tg("target")} <b>Что это?</b>
{premium.tg("success")} <i>Сбор активных участников из групповых чатов Telegram.</i>

{premium.tg("settings")} <b>Как это работает:</b>
<blockquote>1️⃣ Выберите «Парсинг чатов» в главном меню
2️⃣ Выберите режим (участники / активные / мои чаты)
3️⃣ Выберите временной фильтр
4️⃣ Отправьте ссылку на чат
5️⃣ Получите отчёты</blockquote>

{premium.tg("group")} <b>Типы чатов:</b>
<blockquote expandable>{premium.tg("success")} <b>Публичные</b> — используйте системную сессию
{premium.tg("settings")} Формат: https://t.me/chat_username
{premium.tg("premium")} <b>Закрытые</b> — добавьте свой аккаунт, который состоит в чате, и используйте его</blockquote>

{premium.tg("premium")} <b>Что вы получите:</b>
<blockquote expandable>{premium.tg("success")} Активные участники за выбранный период
{premium.tg("list")} Полная информация о каждом
{premium.tg("premium")} Список администраторов
{premium.tg("chart")} Статистика активности</blockquote>
"""
    await callback.message.edit_text(
        text,
        reply_markup=keyboards.get_help_menu(),
        parse_mode="HTML"
    )
    await callback.answer()


@router.callback_query(F.data == "help_account")
async def help_account(callback: CallbackQuery):
    """Помощь по добавлению аккаунта"""
    text = f"""
{premium.tg("plus")} <b><u>Как добавить аккаунт</u></b>

{premium.tg("target")} <b>Зачем это нужно?</b>
<i>Для парсинга закрытых чатов, где состоит ваш аккаунт.</i>

{premium.tg("settings")} <b>Пошаговая инструкция:</b>
<blockquote expandable>1️⃣ Нажмите «Добавить аккаунт» в главном меню

2️⃣ Введите номер телефона в международном формате:
{premium.tg("success")} Пример: +79991234567

3️⃣ Получите код от Telegram на этот номер

4️⃣ Введите код в бота (5 цифр)

5️⃣ Если включена 2FA:
{premium.tg("premium")} Введите пароль двухфакторной аутентификации

6️⃣ Готово! Аккаунт добавлен</blockquote>

{premium.tg("premium")} <b>Безопасность:</b>
<blockquote>{premium.tg("success")} Все сессии хранятся локально
{premium.tg("success")} Данные не передаются третьим лицам
{premium.tg("success")} Используется официальное API Telegram</blockquote>

{premium.tg("settings")} <b>Управление аккаунтами:</b>
<i>В разделе «Мои аккаунты» вы можете просмотреть и удалить аккаунты.</i>
"""
    await callback.message.edit_text(
        text,
        reply_markup=keyboards.get_help_menu(),
        parse_mode="HTML"
    )
    await callback.answer()
