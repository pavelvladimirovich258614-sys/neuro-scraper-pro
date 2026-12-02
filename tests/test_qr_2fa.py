"""Регрессионные тесты QR-входа с 2FA (облачный пароль).

Фон: на аккаунте с включённой 2FA скан QR-кода требует облачный пароль —
ExportLoginTokenRequest отвечает SESSION_PASSWORD_NEEDED и qr.wait() поднимает
SessionPasswordNeededError. Раньше это падало в общую ветку «Ошибка
авторизации» и QR-вход был невозможен для таких аккаунтов.
"""

import pytest
from telethon import errors, functions
from telethon import types as tl_types


class FakeQR:
    """QRLogin-двойник: wait() поднимает заданное исключение."""

    def __init__(self, exc):
        self._exc = exc
        self.url = "tg://login?token=fake"
        self.recreate_calls = 0

    async def wait(self, timeout=None):
        if self._exc is not None:
            raise self._exc

    async def recreate(self):
        self.recreate_calls += 1


class FakeClient:
    """Двойник клиента для complete_qr_login_password.

    check_error — исключение, которое поднимает CheckPasswordRequest
    (имитация неверного пароля и т.п.).
    """

    def __init__(self, check_error=None):
        self.check_error = check_error
        self.connected = True
        self.disconnect_count = 0
        self.check_password_calls = 0
        self.export_calls = 0

    def is_connected(self):
        return self.connected

    async def disconnect(self):
        self.connected = False
        self.disconnect_count += 1

    async def get_me(self):
        return None

    async def __call__(self, request, **kwargs):
        if isinstance(request, functions.account.GetPasswordRequest):
            return object()  # pwd_info — уходит только в (замоканный) compute_check
        if isinstance(request, functions.auth.CheckPasswordRequest):
            self.check_password_calls += 1
            if self.check_error is not None:
                raise self.check_error
            return tl_types.auth.Authorization(self._user(), 0, {}, None, None)
        if isinstance(request, functions.auth.ExportLoginTokenRequest):
            self.export_calls += 1
            return tl_types.auth.LoginTokenSuccess(
                tl_types.auth.Authorization(self._user(), 0, {}, None, None)
            )
        raise AssertionError(f"unexpected request: {type(request).__name__}")

    @staticmethod
    def _user():
        return tl_types.User(
            id=42, is_self=False, contact=False, mutual_contact=False,
            deleted=False, bot=False, bot_chat_history=False,
            bot_nochats=False, verified=False, restricted=False, min=False,
            bot_inline_geo=False, support=False, scam=False,
            apply_min_photo=False, fake=False, premium=False,
            attach_menu_enabled=False,
            access_hash=1, first_name="T", phone="79990000000",
        )


@pytest.fixture
def core_no_network(tmp_path, monkeypatch):
    """TelethonCore без сети + замоканный SRP (compute_check)."""
    from services import telethon_core as tc_mod

    core = tc_mod.TelethonCore()
    monkeypatch.setattr(tc_mod.config, "SESSIONS_DIR", tmp_path)
    monkeypatch.setattr(
        tc_mod, "password_compute_check", lambda pwd_info, password: object()
    )
    return core


@pytest.mark.asyncio
async def test_finish_qr_login_maps_2fa_to_password_needed(core_no_network):
    """SessionPasswordNeededError → status='PASSWORD_NEEDED', клиент не отключён."""
    core = core_no_network
    fake = FakeClient()
    core.clients["user_1_qr"] = fake
    core.qr_pending.add("user_1_qr")

    fake_qr = FakeQR(errors.SessionPasswordNeededError(request=None))
    ok, status, phone = await core.finish_qr_login("user_1_qr", fake_qr)

    assert ok is False
    assert status == "PASSWORD_NEEDED"
    assert phone is None
    # Клиент должен остаться подключённым — пароль завершает вход по нему
    assert "user_1_qr" in core.clients
    assert fake.disconnect_count == 0


@pytest.mark.asyncio
async def test_finish_qr_login_timeout_still_maps(core_no_network):
    """TIMEOUT по-прежнему различим от 2FA (регрессия ветки таймаута)."""
    core = core_no_network
    fake = FakeClient()
    core.clients["user_1_qr"] = fake

    ok, status, phone = await core.finish_qr_login("user_1_qr", FakeQR(TimeoutError()))

    assert ok is False
    assert status == "TIMEOUT"


@pytest.mark.asyncio
async def test_complete_qr_login_password_success(core_no_network):
    """Верный пароль: CheckPassword → exportLoginToken → OK, клиент отключён."""
    core = core_no_network
    fake = FakeClient()
    core.clients["user_1_qr"] = fake
    core.qr_pending.add("user_1_qr")

    ok, status, phone = await core.complete_qr_login_password("user_1_qr", "пароль")

    assert ok is True
    assert status == "OK"
    assert phone == "+79990000000"
    assert fake.check_password_calls == 1
    assert fake.export_calls == 1
    # Финализация: клиент убран из кэша, qr_pending снят
    assert "user_1_qr" not in core.clients
    assert "user_1_qr" not in core.qr_pending


@pytest.mark.asyncio
async def test_complete_qr_login_password_wrong(core_no_network):
    """Неверный пароль → WRONG_PASSWORD, клиент остаётся подключённым (ретрай)."""
    core = core_no_network
    fake = FakeClient(check_error=errors.PasswordHashInvalidError(request=None))
    core.clients["user_1_qr"] = fake
    core.qr_pending.add("user_1_qr")

    ok, status, phone = await core.complete_qr_login_password("user_1_qr", "неверно")

    assert ok is False
    assert status == "WRONG_PASSWORD"
    # Ретрай по тому же подключённому клиенту
    assert "user_1_qr" in core.clients
    assert "user_1_qr" in core.qr_pending
    assert fake.export_calls == 0  # экспорт не запускается после отказа пароля
