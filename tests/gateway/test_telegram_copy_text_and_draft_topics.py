"""Tests for Telegram copy-text buttons and draft topic routing.

These cover high-value Bot API 7.11+/9.x behavior for Addison's
mobile-heavy personal Telegram gateway.
"""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from gateway.config import PlatformConfig
import gateway.platforms.telegram as telegram_adapter_module
from gateway.platforms.telegram import TelegramAdapter


class _FakeCopyTextButton:
    def __init__(self, text):
        self.text = text


class _FakeInlineKeyboardButton:
    def __init__(self, text, callback_data=None, copy_text=None):
        self.text = text
        self.callback_data = callback_data
        self.copy_text = copy_text


class _FakeInlineKeyboardMarkup:
    def __init__(self, inline_keyboard):
        self.inline_keyboard = tuple(tuple(row) for row in inline_keyboard)


class _FakeBadRequest(Exception):
    pass


def _install_copy_text_fakes(monkeypatch):
    monkeypatch.setattr(telegram_adapter_module, "InlineKeyboardButton", _FakeInlineKeyboardButton)
    monkeypatch.setattr(telegram_adapter_module, "InlineKeyboardMarkup", _FakeInlineKeyboardMarkup)
    monkeypatch.setattr(telegram_adapter_module, "CopyTextButton", _FakeCopyTextButton)


def _make_adapter(monkeypatch, extra=None):
    _install_copy_text_fakes(monkeypatch)
    config = PlatformConfig(enabled=True, token="test-token", extra=extra or {})
    adapter = TelegramAdapter(config)
    adapter._bot = AsyncMock()
    adapter._app = MagicMock()
    return adapter


def _flatten_buttons(reply_markup_or_rows):
    rows = getattr(reply_markup_or_rows, "inline_keyboard", reply_markup_or_rows)
    return [button for row in rows for button in row]


@pytest.mark.asyncio
async def test_exec_approval_adds_copy_text_button_for_short_command(monkeypatch):
    adapter = _make_adapter(monkeypatch)
    adapter._bot.send_message = AsyncMock(return_value=SimpleNamespace(message_id=42))

    command = "python -m pytest tests/gateway/test_telegram_copy_text_and_draft_topics.py -q"

    result = await adapter.send_exec_approval(
        chat_id="12345",
        command=command,
        session_key="session-key",
        description="run targeted tests",
    )

    assert result.success is True
    kwargs = adapter._bot.send_message.call_args.kwargs
    rows = kwargs["reply_markup"].inline_keyboard

    copy_button = rows[0][0]
    assert copy_button.text == "📋 Copy command"
    assert copy_button.callback_data is None
    assert copy_button.copy_text.text == command

    assert rows[1][0].callback_data.startswith("ea:once:")
    assert rows[1][1].callback_data.startswith("ea:session:")
    assert rows[2][0].callback_data.startswith("ea:always:")
    assert rows[2][1].callback_data.startswith("ea:deny:")


@pytest.mark.asyncio
async def test_exec_approval_omits_copy_button_for_overlong_command(monkeypatch):
    adapter = _make_adapter(monkeypatch)
    adapter._bot.send_message = AsyncMock(return_value=SimpleNamespace(message_id=42))

    await adapter.send_exec_approval(
        chat_id="12345",
        command="x" * 300,
        session_key="session-key",
    )

    rows = adapter._bot.send_message.call_args.kwargs["reply_markup"].inline_keyboard
    assert all(getattr(button, "copy_text", None) is None for button in _flatten_buttons(rows))
    assert rows[0][0].callback_data.startswith("ea:once:")


@pytest.mark.asyncio
async def test_exec_approval_retries_without_copy_button_when_server_rejects_markup(monkeypatch):
    adapter = _make_adapter(monkeypatch)
    adapter._bot.send_message = AsyncMock(
        side_effect=[
            _FakeBadRequest("copy_text inline keyboard button is not supported"),
            SimpleNamespace(message_id=43),
        ]
    )

    result = await adapter.send_exec_approval(
        chat_id="12345",
        command="python -m pytest tests/gateway -q",
        session_key="session-key",
    )

    assert result.success is True
    retry_markup = adapter._bot.send_message.call_args_list[1].kwargs["reply_markup"]
    retry_buttons = _flatten_buttons(retry_markup)
    assert all(getattr(button, "copy_text", None) is None for button in retry_buttons)
    assert any(button.callback_data.startswith("ea:once:") for button in retry_buttons)


@pytest.mark.asyncio
async def test_send_adds_copy_text_button_for_single_short_fenced_code_block(monkeypatch):
    adapter = _make_adapter(monkeypatch)
    adapter._bot.send_message = AsyncMock(return_value=SimpleNamespace(message_id=100))
    adapter.send_typing = AsyncMock()

    code = "python -m pytest tests/gateway/test_telegram_copy_text_and_draft_topics.py -q"
    content = f"Run this:\n```bash\n{code}\n```"

    result = await adapter.send(chat_id="12345", content=content)

    assert result.success is True
    kwargs = adapter._bot.send_message.call_args.kwargs
    rows = kwargs["reply_markup"].inline_keyboard

    copy_button = rows[0][0]
    assert copy_button.text == "📋 Copy code"
    assert copy_button.callback_data is None
    assert copy_button.copy_text.text == code


@pytest.mark.asyncio
async def test_send_omits_copy_button_for_overlong_code_block(monkeypatch):
    adapter = _make_adapter(monkeypatch)
    adapter._bot.send_message = AsyncMock(return_value=SimpleNamespace(message_id=100))
    adapter.send_typing = AsyncMock()

    content = f"```bash\n{'x' * 300}\n```"

    await adapter.send(chat_id="12345", content=content)

    kwargs = adapter._bot.send_message.call_args.kwargs
    assert "reply_markup" not in kwargs or kwargs["reply_markup"] is None


@pytest.mark.asyncio
async def test_send_retries_without_copy_button_when_server_rejects_markup(monkeypatch):
    adapter = _make_adapter(monkeypatch)
    adapter._bot.send_message = AsyncMock(
        side_effect=[
            _FakeBadRequest("copy_text inline keyboard button is not supported"),
            SimpleNamespace(message_id=101),
        ]
    )
    adapter.send_typing = AsyncMock()

    content = "Run this:\n```bash\npython -m pytest tests/gateway -q\n```"

    result = await adapter.send(chat_id="12345", content=content)

    assert result.success is True
    first_kwargs = adapter._bot.send_message.call_args_list[0].kwargs
    retry_kwargs = adapter._bot.send_message.call_args_list[1].kwargs
    assert first_kwargs["reply_markup"].inline_keyboard[0][0].copy_text.text.startswith("python")
    assert retry_kwargs.get("reply_markup") is None


@pytest.mark.asyncio
async def test_send_draft_routes_dm_topic_with_direct_messages_topic_id(monkeypatch):
    adapter = _make_adapter(monkeypatch)
    adapter._bot.send_message_draft = AsyncMock(return_value=True)

    result = await adapter.send_draft(
        chat_id="12345",
        draft_id=7,
        content="partial response",
        metadata={
            "thread_id": "77",
            "direct_messages_topic_id": "77",
            "telegram_dm_topic_reply_fallback": True,
        },
    )

    assert result.success is True
    kwargs = adapter._bot.send_message_draft.call_args.kwargs
    assert kwargs["chat_id"] == 12345
    assert kwargs["draft_id"] == 7
    assert kwargs["text"] == "partial response"
    assert kwargs["api_kwargs"] == {"direct_messages_topic_id": 77}
    assert kwargs.get("message_thread_id") is None


@pytest.mark.asyncio
async def test_send_draft_routes_dm_topic_with_direct_topic_when_reply_to_mode_off(monkeypatch):
    adapter = _make_adapter(monkeypatch)
    adapter._reply_to_mode = "off"
    adapter._bot.send_message_draft = AsyncMock(return_value=True)

    result = await adapter.send_draft(
        chat_id="12345",
        draft_id=9,
        content="partial response",
        metadata={
            "thread_id": "77",
            "direct_messages_topic_id": "77",
            "telegram_dm_topic_reply_fallback": True,
        },
    )

    assert result.success is True
    kwargs = adapter._bot.send_message_draft.call_args.kwargs
    assert kwargs["api_kwargs"] == {"direct_messages_topic_id": 77}
    assert kwargs.get("message_thread_id") is None


@pytest.mark.asyncio
async def test_send_draft_prefers_direct_topic_when_live_dm_metadata_has_reply_anchor(monkeypatch):
    adapter = _make_adapter(monkeypatch)
    adapter._bot.send_message_draft = AsyncMock(return_value=True)

    result = await adapter.send_draft(
        chat_id="12345",
        draft_id=10,
        content="partial response",
        metadata={
            "thread_id": "77",
            "direct_messages_topic_id": "77",
            "telegram_reply_to_message_id": "555",
            "telegram_dm_topic_reply_fallback": True,
        },
    )

    assert result.success is True
    kwargs = adapter._bot.send_message_draft.call_args.kwargs
    assert kwargs["api_kwargs"] == {"direct_messages_topic_id": 77}
    assert kwargs.get("message_thread_id") is None


@pytest.mark.asyncio
async def test_send_exec_approval_combines_copy_button_and_thread_fallbacks(monkeypatch):
    adapter = _make_adapter(monkeypatch)
    adapter._bot.send_message = AsyncMock(
        side_effect=[
            _FakeBadRequest("copy_text inline keyboard button is not supported"),
            _FakeBadRequest("Message thread not found"),
            SimpleNamespace(message_id=44),
        ]
    )

    result = await adapter.send_exec_approval(
        chat_id="-100123",
        command="python -m pytest tests/gateway -q",
        session_key="session-key",
        metadata={"thread_id": "88"},
    )

    assert result.success is True
    assert adapter._bot.send_message.call_count == 3
    first_kwargs = adapter._bot.send_message.call_args_list[0].kwargs
    second_kwargs = adapter._bot.send_message.call_args_list[1].kwargs
    final_kwargs = adapter._bot.send_message.call_args_list[2].kwargs

    assert first_kwargs["message_thread_id"] == 88
    assert first_kwargs["reply_markup"].inline_keyboard[0][0].copy_text is not None
    assert second_kwargs["message_thread_id"] == 88
    assert all(
        getattr(button, "copy_text", None) is None
        for button in _flatten_buttons(second_kwargs["reply_markup"])
    )
    assert "message_thread_id" not in final_kwargs
    assert all(
        getattr(button, "copy_text", None) is None
        for button in _flatten_buttons(final_kwargs["reply_markup"])
    )


@pytest.mark.asyncio
async def test_send_draft_routes_forum_topic_with_integer_message_thread_id(monkeypatch):
    adapter = _make_adapter(monkeypatch)
    adapter._bot.send_message_draft = AsyncMock(return_value=True)

    result = await adapter.send_draft(
        chat_id="-100123",
        draft_id=8,
        content="forum partial",
        metadata={"thread_id": "99"},
    )

    assert result.success is True
    kwargs = adapter._bot.send_message_draft.call_args.kwargs
    assert kwargs["message_thread_id"] == 99
    assert isinstance(kwargs["message_thread_id"], int)
    assert "direct_messages_topic_id" not in kwargs

