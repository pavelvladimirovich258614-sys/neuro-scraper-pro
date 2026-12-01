"""Регрессионные тесты фиксов 'database is locked' и QR-сессий.

Фон: get_client создавал новый TelegramClient на каждый вызов, затирая
кэшированного — старый клиент оставался подключённым и держал SQLite-файл
сессии ("database is locked" при повторных парсингах).
"""

import asyncio
import sys

import pytest

from services.telethon_core import telethon_core


class FakeClient:
    def __init__(self):
        self.connected = True
        self.disconnect_count = 0

    def is_connected(self):
        return self.connected

    async def is_user_authorized(self):
        return True

    async def connect(self):
        self.connected = True

    async def disconnect(self):
        self.connected = False
        self.disconnect_count += 1


@pytest.fixture
def fresh_core(tmp_path, monkeypatch):
    """Чистый TelethonCore с подменённой папкой сессий."""
    from services import telethon_core as tc_mod

    core = tc_mod.TelethonCore()
    monkeypatch.setattr(tc_mod.config, "SESSIONS_DIR", tmp_path)
    return core, tmp_path


@pytest.mark.asyncio
async def test_get_client_reuses_cached_client(fresh_core):
    """Повторный get_client по тому же имени не создаёт второй экземпляр."""
    core, tmp = fresh_core
    (tmp / "system_session.session").write_bytes(b"fake")

    fake = FakeClient()
    created = []

    async def fake_create(session_name, phone=None):
        created.append(session_name)
        core.clients[session_name] = fake
        return fake

    import services.telethon_core as tc_mod
    monkey = pytest.MonkeyPatch()
    monkey.setattr(core, "create_client", fake_create)
    try:
        c1 = await core.get_client("system_session")
        c2 = await core.get_client("system_session")
    finally:
        monkey.undo()

    assert c1 is c2 is fake
    assert created == ["system_session"]  # создан один раз


@pytest.mark.asyncio
async def test_get_client_returns_none_for_missing_session(fresh_core):
    core, tmp = fresh_core
    assert await core.get_client("no_such_session") is None


@pytest.mark.asyncio
async def test_create_client_disconnects_replaced_client(fresh_core):
    """create_client гасит заменяемого клиента (нет двух живых на одном файле)."""
    core, tmp = fresh_core
    old = FakeClient()
    core.clients["system_session"] = old

    class FakeTC:
        def __init__(self, *a, **k):
            self.connected = True

        def is_connected(self):
            return self.connected

        async def is_user_authorized(self):
            return True

        async def connect(self):
            pass

        async def disconnect(self):
            self.connected = False

    import services.telethon_core as tc_mod

    class FakeTelegramClient(FakeTC):
        pass

    monkey = pytest.MonkeyPatch()
    monkey.setattr(tc_mod, "TelegramClient", FakeTelegramClient)
    try:
        new = await core.create_client("system_session")
    finally:
        monkey.undo()

    assert old.connected is False
    assert old.disconnect_count == 1
    assert core.clients["system_session"] is new


def test_get_smart_session_skips_qr_pending(fresh_core):
    """Сессия, занятая QR-авторизацией, не выбирается для парсинга."""
    core, tmp = fresh_core
    (tmp / "user_1_ABC.session").write_bytes(b"fake")

    name, is_user = core.get_smart_session(1)
    assert is_user is True
    assert name == "user_1_ABC"

    core.qr_pending.add("user_1_ABC")
    name, is_user = core.get_smart_session(1)
    assert is_user is False  # fallback на системную
    assert name == "system_session" if hasattr(sys, "modules") else True


@pytest.mark.asyncio
async def test_abort_qr_login_cleans_up(fresh_core):
    """abort_qr_login: гасит клиента, чистит кэш и удаляет пустой файл."""
    core, tmp = fresh_core
    fake = FakeClient()
    core.clients["user_1_X"] = fake
    core.qr_pending.add("user_1_X")
    (tmp / "user_1_X.session").write_bytes(b"fake")

    await core.abort_qr_login("user_1_X")

    assert fake.connected is False
    assert "user_1_X" not in core.clients
    assert "user_1_X" not in core.qr_pending
    assert not (tmp / "user_1_X.session").exists()


def test_finish_qr_login_status_codes_contract():
    """Контракт статусов finish_qr_login задокументирован и стабилен."""
    import inspect
    from services.telethon_core import TelethonCore

    src = inspect.getsource(TelethonCore.finish_qr_login)
    assert "TIMEOUT" in src
    assert "qr.wait" in src
