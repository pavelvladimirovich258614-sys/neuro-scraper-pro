"""Регрессионные тесты utils.safe_edit.

Контекст: после появления фото-сообщения с логотипом в /start сырые
edit_text по нему падали ('there is no text in the message to edit') —
пользователь видел «Произошла ошибка» при первом же клике.
"""

from __future__ import annotations

import asyncio

import pytest
from aiogram.exceptions import TelegramBadRequest

from utils.safe_edit import safe_edit

NOT_MODIFIED = TelegramBadRequest(
    method=None, message="Bad Request: message is not modified"
)
NO_TEXT = TelegramBadRequest(
    method=None, message="Bad Request: there is no text in the message to edit"
)
OTHER = TelegramBadRequest(method=None, message="Bad Request: message to edit not found")


class FakeMessage:
    def __init__(self, edit_text_error: Exception | None = None) -> None:
        self.edit_text_calls: list[tuple[str, dict]] = []
        self.caption_calls: list[tuple[str, dict]] = []
        self._edit_text_error = edit_text_error

    async def edit_text(self, text: str, **kwargs) -> None:
        self.edit_text_calls.append((text, kwargs))
        if self._edit_text_error is not None:
            raise self._edit_text_error

    async def edit_caption(self, caption: str, **kwargs) -> None:
        self.caption_calls.append((caption, kwargs))


def test_plain_edit_no_fallback():
    msg = FakeMessage()
    asyncio.run(safe_edit(msg, "текст", parse_mode="HTML"))
    assert len(msg.edit_text_calls) == 1
    assert msg.caption_calls == []


def test_not_modified_silently_skipped():
    msg = FakeMessage(edit_text_error=NOT_MODIFIED)
    asyncio.run(safe_edit(msg, "текст"))
    assert msg.caption_calls == []


def test_photo_message_falls_back_to_caption():
    msg = FakeMessage(edit_text_error=NO_TEXT)
    asyncio.run(
        safe_edit(
            msg,
            "меню",
            parse_mode="HTML",
            reply_markup=object(),
            disable_web_page_preview=True,
        )
    )
    assert msg.caption_calls, "edit_caption должен быть вызван"
    caption, kwargs = msg.caption_calls[0]
    assert caption == "меню"
    # disable_web_page_preview у edit_caption нет — отфильтрован
    assert "disable_web_page_preview" not in kwargs
    assert "parse_mode" in kwargs and "reply_markup" in kwargs


def test_caption_not_modified_also_skipped():
    class CaptionNotModified(FakeMessage):
        async def edit_caption(self, caption: str, **kwargs) -> None:
            raise NOT_MODIFIED

    msg = CaptionNotModified(edit_text_error=NO_TEXT)
    asyncio.run(safe_edit(msg, "меню"))
    assert msg.caption_calls == []


def test_other_bad_request_reraised():
    msg = FakeMessage(edit_text_error=OTHER)
    with pytest.raises(TelegramBadRequest):
        asyncio.run(safe_edit(msg, "текст"))
