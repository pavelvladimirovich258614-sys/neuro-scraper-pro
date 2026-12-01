"""Тесты слоя БД: подписки, история парсинга, конкурентная запись, админы.

Конкурентный тест подтверждает фикс 1.1 (единое соединение): десятки
параллельных записей не дают 'database is locked'.
"""

import asyncio

import pytest_asyncio

import config
from database import Database


@pytest_asyncio.fixture
async def db(tmp_path):
    """Свежая БД на временном файле для каждого теста."""
    database = Database(tmp_path / "test.db")
    await database.init_db()
    yield database
    await database.close()


# ===== ПОЛЬЗОВАТЕЛИ =====

async def test_create_user_once(db):
    assert await db.create_user(12345, "user", "Name") is True
    # Повторное создание отклонено (IntegrityError)
    assert await db.create_user(12345) is False
    user = await db.get_user(12345)
    assert user is not None
    assert user["username"] == "user"


async def test_user_activity_update(db):
    await db.create_user(555)
    await db.update_user_activity(555)  # не падает


# ===== ПОДПИСКА (единственный gate доступа) =====

async def test_subscription_cache_roundtrip(db):
    await db.create_user(777)
    assert await db.is_subscription_verified(777) is False
    assert await db.set_subscription_verified(777, True) is True
    assert await db.is_subscription_verified(777) is True
    assert await db.is_subscription_verified(999999) is False


async def test_premium_flag(db):
    await db.create_user(888)
    assert await db.set_premium(888, True) is True
    user = await db.get_user(888)
    assert bool(user["is_premium"]) is True


# ===== ИСТОРИЯ ПАРСИНГА =====

async def test_parsing_history_roundtrip(db):
    await db.create_user(42)
    await db.add_parsing_history(42, "https://t.me/x", "channel_posts", "week", 10, 5)
    stats = await db.get_stats()
    assert stats["total_parsings"] == 1


# ===== КОНКУРЕНТНОСТЬ (фикс 1.1) =====

async def test_concurrent_writes_no_lock(db):
    uid = 42
    await db.create_user(uid)
    await db.set_premium(uid, True)

    async def worker(i):
        await db.add_parsing_history(uid, f"link{i}", "channel", "week", i, 0)
        await db.update_user_activity(uid)
        await db.set_subscription_verified(uid, bool(i % 2))

    results = await asyncio.gather(*[worker(i) for i in range(30)], return_exceptions=True)
    errors = [r for r in results if isinstance(r, Exception)]
    assert not errors, f"Конкурентные записи дали ошибки: {errors}"

    stats = await db.get_stats()
    assert stats["total_parsings"] == 30


# ===== АДМИНЫ БОТА =====

async def test_bot_admin_management(db):
    assert await db.is_bot_admin(config.ADMIN_ID) is True  # главный админ
    assert await db.is_bot_admin(5050) is False
    await db.add_bot_admin(5050, added_by=config.ADMIN_ID)
    assert await db.is_bot_admin(5050) is True
    await db.remove_bot_admin(5050)
    assert await db.is_bot_admin(5050) is False
