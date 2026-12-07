"""Безопасное редактирование сообщений для всех хендлеров.

Единая точка правки текста сообщения: не роняет хендлер на известных
безобидных ошибках Telegram и умеет править медиа-сообщения (фото логотипа
в /start, QR-подсказки), у которых вместо текста — подпись.
"""


from aiogram.exceptions import TelegramBadRequest

_NOT_MODIFIED = "message is not modified"
_NO_TEXT = "no text in the message to edit"

# У edit_caption нет части kwargs редактирования текста — фильтруем.
_CAPTION_KWARGS = ("parse_mode", "reply_markup", "caption_entities")


async def safe_edit(msg, text: str, **kwargs) -> None:
    """edit_text, устойчивый к медиа-сообщениям и повторному контенту.

    - 'message is not modified' (контент не изменился) — молча пропускается.
    - 'no text in the message to edit' (фото/медиа с подписью) — текст уходит
      в подпись через edit_caption.
    - Остальные ошибки пробрасываются: это реальные сбои, их надо видеть.
    """
    try:
        await msg.edit_text(text, **kwargs)
        return
    except TelegramBadRequest as e:
        err = str(e)
        if _NOT_MODIFIED in err:
            return
        if _NO_TEXT not in err:
            raise

    caption_kwargs = {k: v for k, v in kwargs.items() if k in _CAPTION_KWARGS}
    try:
        await msg.edit_caption(caption=text, **caption_kwargs)
    except TelegramBadRequest as e:
        if _NOT_MODIFIED not in str(e):
            raise
