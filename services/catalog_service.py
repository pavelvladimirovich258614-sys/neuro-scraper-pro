"""
Catalog service for AutoClaw
Сбор каталогов публичных каналов и чатов из внешних источников.

Источники:
- tg_search  — поиск Telegram через Telethon (точные подписчики и описание)
- tg_cats    — каталоги-каналы внутри Telegram (@ruscat, @alltg, ...)
- tgsearch   — tgsearch.org (HTML: название, @username, подписчики, описание)
- tmenu      — telegram.menu (HTML: топ каналов, пагинация ?page=N)
- tgstat     — TgStat API (нужен TGSTAT_API_TOKEN)
- vk         — VK API (нужен VK_API_TOKEN; сообщества vk.com)

Все сетевые вызовы с паузами (CATALOG_PAGE_DELAY) — бережно к источникам.
"""

import asyncio
import logging
import re
from dataclasses import dataclass, field

import httpx
from selectolax.lexbor import LexborHTMLParser

import config

logger = logging.getLogger(__name__)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

# Служебные /служебные и неинтересные username, которые встречаются в постах
# каталогов и в подписях — их не включаем в выдачу.
_SKIP_USERNAMES = {
    "admin", "administrator", "support", "spam", "spambot", "bot",
    "telegram", "telegramtips", "durov", "tdesktop", "telegramme",
}


@dataclass
class CatalogItem:
    """Одна запись каталога (канал/чат/сообщество)."""
    title: str
    username: str          # без @; пусто для ссылок-приглашений
    link: str              # t.me/... или vk.com/...
    description: str = ""
    members: int | None = None
    source: str = ""       # человекочитаемое имя источника
    kind: str = "channel"  # channel | chat


@dataclass
class CatalogResult:
    """Результат сбора: записи + ошибки по источникам."""
    items: list[CatalogItem] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


class CatalogError(Exception):
    """Понятная пользователю ошибка источника (нет токена, сайт недоступен)."""


USERNAME_RE = re.compile(r"@([A-Za-z][A-Za-z0-9_]{3,31})\b")
TME_RE = re.compile(r"(?:t\.me/|tg://resolve\?domain=)([A-Za-z][A-Za-z0-9_]{3,31})")
TMENU_TITLE_RE = re.compile(r"«(.+?)»")

MAX_QUERY_WORDS = 5

# Окончания для лёгкого стемминга (порядок — от длинных к коротким).
# Цель: «эзотерика»→«эзотерик», «эзотерический»→«эзотер», «желания»→«желани» —
# чтобы одно слово находило однокоренные. Полный стеммер (pymorphy3) не нужен.
_STEM_SUFFIXES = tuple(sorted((
    "ическими", "ическому", "ического", "ический",
    "овского", "овский", "евского", "евский",
    "инского", "инский", "ального", "альный",
    "ельного", "ельный", "тельного", "тельный",
    "ация", "яция", "ность", "ество", "изма", "изм",
    "иями", "ями", "ами", "иях", "ях", "ах", "ям", "ам",
    "ов", "ев", "ей", "ой", "ый", "ий", "ая", "яя",
    "ое", "ее", "ые", "ие", "ых", "их", "ем", "ом",
    "ым", "им", "ую", "юю", "ется", "утся",
    "ика", "на", "ла", "ра", "то", "ло",
    "а", "я", "ы", "и", "е", "у", "ю", "ь", "й", "о",
    "ing", "ed", "ly", "es", "s",
), key=len, reverse=True))

_MIN_STEM_LEN = 4  # короче — слово не режем (иначе «мода»→«мод»)


def _stem(word: str) -> str:
    """Лёгкий стеммер: обрезать окончание, оставить корень (min 4 символа)."""
    w = word.lower().strip()
    for suf in _STEM_SUFFIXES:
        if w.endswith(suf) and len(w) - len(suf) >= _MIN_STEM_LEN:
            return w[:-len(suf)]
    return w


def split_query(query: str | None, limit: int | None = MAX_QUERY_WORDS) -> list[str]:
    """Разбить запрос на слова (не короче 2 символов), до limit штук.

    limit=None — вернуть все слова (хендлер сам обрезает по config.MAX_QUERY_WORDS).
    """
    if not query:
        return []
    words = re.split(r"[\s,;]+", query.strip())
    words = [w for w in (w.strip() for w in words) if len(w) >= 2]
    return words if limit is None else words[:limit]


_TOKEN_RE = re.compile(r"[a-zа-яё0-9]{2,}")


def _match_score(title: str, desc: str, username: str, words: list[str]) -> int:
    """Сколько слов запроса нашлось (0 — мимо). Матчинг: точное слово, корень
    или общий префикс корней от 4 символов — «эзотерика» находит «эзотерический»."""
    if not words:
        return 1
    tokens = set(_TOKEN_RE.findall(f"{title} {desc} {username}".lower()))
    score = 0
    for w in words:
        w_low = w.lower()
        stem = _stem(w_low)
        if w_low in tokens or stem in tokens:
            score += 1
            continue
        # префиксное совпадение корней: «новизн» ~ «новизна»/«новизны»
        if len(stem) >= _MIN_STEM_LEN and any(
            len(t) >= _MIN_STEM_LEN
            and (t.startswith(stem) or stem.startswith(t))
            for t in tokens
        ):
            score += 1
    return score


def _matches_query(item_title: str, item_desc: str, item_username: str,
                   query: str | None) -> bool:
    """Совпадение по любому слову запроса (OR)."""
    if not query:
        return True
    return _match_score(item_title, item_desc, item_username,
                        split_query(query)) > 0


# ============================================================================
# Источник: tgsearch.org
# ============================================================================

def _parse_tgsearch_card(node) -> CatalogItem | None:
    """Карточка tgsearch.org: заголовок, @username, подписчики, описание."""
    title_a = node.css_first("h2.channel-card__title a")
    if title_a is None:
        return None
    title = (title_a.text() or "").strip()
    if not title:
        return None

    username = ""
    members = None
    for li in node.css("ul.channel-card__options li"):
        text = (li.text() or "").strip()
        m = re.match(r"@([A-Za-z][A-Za-z0-9_]{3,31})$", text)
        if m:
            username = m.group(1)
            continue
        m = re.match(r"([\d.,]+)\s*([KM]?)", text.replace(",", "."))
        if m and members is None:
            num = float(m.group(1))
            mult = {"K": 1_000, "M": 1_000_000, "": 1}.get(m.group(2), 1)
            members = int(num * mult)

    desc_node = node.css_first("div.channel-card__description")
    description = (desc_node.text() or "").strip() if desc_node else ""

    return CatalogItem(
        title=title,
        username=username,
        link=f"https://t.me/{username}" if username else "",
        description=description,
        members=members,
        source="tgsearch.org",
    )


async def fetch_tgsearch(kind: str, query: str | None, limit: int,
                         progress=None) -> list[CatalogItem]:
    """tgsearch.org: главная (популярное) или поиск по каждому слову запроса."""
    items: list[CatalogItem] = []
    seen: set[str] = set()
    base = "https://tgsearch.org"

    # Многословный запрос: вложенный поиск по каждому слову (до 5), merge.
    # Одно слово — до 2 страниц, без запроса — главная до 5 страниц.
    words = split_query(query) if query else [None]
    max_pages = 2 if query else 5

    async with httpx.AsyncClient(
        headers={"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"},
        timeout=20, follow_redirects=True,
    ) as client:
        stop = False
        for word in words:
            if stop:
                break
            for page in range(1, max_pages + 1):
                params = {"query": word} if word else {}
                if page > 1:
                    params["page"] = page
                url = f"{base}/search" if word else base
                try:
                    resp = await client.get(url, params=params)
                except httpx.HTTPError as e:
                    raise CatalogError(f"tgsearch.org недоступен: {e}") from e
                if resp.status_code != 200:
                    break
                tree = LexborHTMLParser(resp.text)
                found_on_page = 0
                for card in tree.css("div.channel-card"):
                    item = _parse_tgsearch_card(card)
                    if item is None:
                        continue
                    key = item.username or item.title
                    if key in seen:
                        continue
                    seen.add(key)
                    item.kind = kind
                    items.append(item)
                    found_on_page += 1
                    if len(items) >= limit:
                        break
                if progress:
                    await progress(len(items))
                if found_on_page == 0 or len(items) >= limit:
                    stop = len(items) >= limit
                    break
                await asyncio.sleep(config.CATALOG_PAGE_DELAY)
            if not stop:
                await asyncio.sleep(config.CATALOG_PAGE_DELAY)
    return items[:limit]


# ============================================================================
# Источник: telegram.menu
# ============================================================================

async def fetch_tmenu(kind: str, query: str | None, limit: int,
                      progress=None) -> list[CatalogItem]:
    """telegram.menu: топ каналов, пагинация ?page=N. Поиск не поддерживаем."""
    if query:
        raise CatalogError("telegram.menu не поддерживает поиск — используйте каталог")
    items: list[CatalogItem] = []
    seen: set[str] = set()

    async with httpx.AsyncClient(
        headers={"User-Agent": UA, "Accept-Language": "ru,en;q=0.8"},
        timeout=20, follow_redirects=True,
    ) as client:
        for page in range(1, 6):
            try:
                resp = await client.get("https://telegram.menu/",
                                        params={"page": page})
            except httpx.HTTPError as e:
                raise CatalogError(f"telegram.menu недоступен: {e}") from e
            if resp.status_code != 200:
                break
            tree = LexborHTMLParser(resp.text)
            found_on_page = 0
            for a in tree.css("a[href*='tg://resolve']"):
                href = a.attributes.get("href") or ""
                m = re.search(r"domain=([A-Za-z][A-Za-z0-9_]{3,31})", href)
                if not m:
                    continue
                username = m.group(1)
                if username in seen:
                    continue
                title_m = TMENU_TITLE_RE.search(a.attributes.get("title") or "")
                title = title_m.group(1) if title_m else username
                seen.add(username)
                items.append(CatalogItem(
                    title=title, username=username,
                    link=f"https://t.me/{username}",
                    description="", members=None,
                    source="telegram.menu", kind=kind,
                ))
                found_on_page += 1
                if len(items) >= limit:
                    break
            if progress:
                await progress(len(items))
            if found_on_page == 0 or len(items) >= limit:
                break
            await asyncio.sleep(config.CATALOG_PAGE_DELAY)
    return items[:limit]


# ============================================================================
# Источник: каталоги-каналы внутри Telegram
# ============================================================================

TG_CATALOG_CHANNELS = (
    "@CatalogTelegram",  # большой каталог чатов, каналов и ботов
    "@ruscat",           # Ruscatalog
    "@alltg",            # All Telegram
    "@chat_katalog",     # каталог групп и чатов
)


def _is_tme_username(name: str) -> bool:
    return name.lower() not in _SKIP_USERNAMES and not name.lower().endswith("bot")


async def fetch_tg_catalogs(session_name: str, kind: str, limit: int,
                            query: str | None = None,
                            progress=None) -> list[CatalogItem]:
    """Парсинг постов каталогов-каналов в Telegram: @username/t.me-ссылки
    из постов, затем обогащение через get_entity + GetFullChannel."""
    from telethon import functions
    from telethon.errors import ChannelPrivateError, UsernameInvalidError
    from telethon.tl.types import Channel, Chat

    from services.telethon_core import telethon_core

    client = await telethon_core.get_client(session_name)
    if client is None:
        raise CatalogError("Нет доступной сессии для чтения каталогов Telegram")

    # 1) Собираем упоминания из постов каталогов
    usernames: list[str] = []
    seen: set[str] = set()
    for catalog in TG_CATALOG_CHANNELS:
        try:
            count = 0
            async for msg in client.iter_messages(catalog, limit=40):
                text = msg.message or ""
                for m in USERNAME_RE.finditer(text):
                    name = m.group(1)
                    if _is_tme_username(name) and name not in seen:
                        seen.add(name)
                        usernames.append(name)
                for m in TME_RE.finditer(text):
                    name = m.group(1)
                    if _is_tme_username(name) and name not in seen:
                        seen.add(name)
                        usernames.append(name)
                count += 1
            logger.info("Catalog %s: %d messages, %d unique names",
                        catalog, count, len(usernames))
        except (ChannelPrivateError, ValueError) as e:
            logger.warning("Catalog %s unavailable: %s", catalog, e)
            continue
        if len(usernames) >= limit * 2:
            break
        await asyncio.sleep(config.CATALOG_PAGE_DELAY)

    # 2) Резолвим и обогащаем (название, описание, подписчики, тип)
    items: list[CatalogItem] = []
    for i, name in enumerate(usernames[: limit * 2], 1):
        try:
            entity = await client.get_entity(name)
        except (ChannelPrivateError, UsernameInvalidError, ValueError):
            continue
        except Exception as e:  # FloodWait и прочее — прерываем мягко
            logger.warning("resolve %s failed: %s", name, e)
            await asyncio.sleep(2)
            continue

        is_channel = isinstance(entity, Channel) and not entity.megagroup
        is_chat = isinstance(entity, Chat) or (
            isinstance(entity, Channel) and entity.megagroup)
        if kind == "channel" and not is_channel:
            continue
        if kind == "chat" and not is_chat:
            continue

        description = ""
        members = None
        try:
            if isinstance(entity, Channel):
                full = await client(functions.channels.GetFullChannelRequest(entity))
                description = (full.full_chat.about or "").strip()
                members = full.full_chat.participants_count
        except Exception:
            pass

        entity_title = getattr(entity, "title", None) or name
        words = split_query(query)
        score = _match_score(entity_title, description, name, words)
        if score <= 0:
            continue

        items.append(CatalogItem(
            title=entity_title,
            username=name,
            link=f"https://t.me/{name}",
            description=description,
            members=members,
            source="Каталоги Telegram",
            kind=kind,
        ))
        if progress and i % 10 == 0:
            await progress(len(items))
        if len(items) >= limit:
            break
        await asyncio.sleep(0.3)

    # Сортировка по релевантности: чем больше слов совпало, тем выше
    words = split_query(query)
    items.sort(key=lambda it: _match_score(it.title, it.description,
                                           it.username, words),
               reverse=True)
    return items[:limit]


# ============================================================================
# Источник: поиск Telegram (Telethon)
# ============================================================================

async def search_telegram(session_name: str, kind: str, query: str,
                          limit: int, progress=None) -> list[CatalogItem]:
    """Глобальный поиск Telegram: парсер внутри парсера — отдельный запрос
    по каждому слову запроса, merge, ранжирование по числу совпавших слов."""
    from telethon import functions
    from telethon.errors import ChannelPrivateError, FloodWaitError
    from telethon.tl.types import Channel, Chat

    from services.telethon_core import telethon_core

    client = await telethon_core.get_client(session_name)
    if client is None:
        raise CatalogError("Нет доступной сессии для поиска Telegram")

    words = split_query(query) or [query]
    items: list[CatalogItem] = []
    seen: set[str] = set()

    for word in words:
        try:
            res = await client(functions.contacts.SearchRequest(q=word, limit=50))
        except FloodWaitError as e:
            logger.warning("Search '%s': FloodWait %ss", word, e.seconds)
            await asyncio.sleep(min(e.seconds, 30))
            continue
        for entity in res.chats:
            if isinstance(entity, Channel) and not entity.megagroup:
                item_kind = "channel"
            elif isinstance(entity, Chat) or (isinstance(entity, Channel) and entity.megagroup):
                item_kind = "chat"
            else:
                continue
            if item_kind != kind:
                continue
            username = getattr(entity, "username", None) or ""
            key = username or (getattr(entity, "title", None) or "")
            if not key or key in seen:
                continue
            seen.add(key)
            items.append(CatalogItem(
                title=getattr(entity, "title", None) or "",
                username=username,
                link=f"https://t.me/{username}" if username else "",
                description="",
                members=getattr(entity, "participants_count", None),
                source="Поиск Telegram",
                kind=kind,
            ))
            if len(items) >= limit:
                break
        if progress:
            await progress(len(items))
        if len(items) >= limit:
            break
        await asyncio.sleep(config.CATALOG_PAGE_DELAY)

    # Ранжирование по релевантности: больше совпавших слов — выше
    all_words = split_query(query)
    items.sort(key=lambda it: (_match_score(it.title, it.description,
                                            it.username, all_words),
                               it.members or 0), reverse=True)

    # Обогащение: описание и точное число подписчиков (первые 100)
    enriched = 0
    for item in items:
        if not item.username or (item.members is not None and item.description):
            continue
        try:
            entity = await client.get_entity(item.username)
            if isinstance(entity, Channel):
                full = await client(functions.channels.GetFullChannelRequest(entity))
                item.description = (full.full_chat.about or "").strip()
                item.members = full.full_chat.participants_count
                enriched += 1
        except (ChannelPrivateError, ValueError):
            continue
        except Exception as e:
            logger.warning("enrich %s failed: %s", item.username, e)
            await asyncio.sleep(2)
            continue
        if progress and enriched % 10 == 0:
            await progress(len(items))
        await asyncio.sleep(0.3)
    return items[:limit]


# ============================================================================
# Источник: TgStat API (официальный, платный)
# ============================================================================

async def fetch_tgstat(kind: str, query: str | None, limit: int,
                       progress=None) -> list[CatalogItem]:
    """TgStat channels/search (официальный API). Требует TGSTAT_API_TOKEN."""
    token = config.TGSTAT_API_TOKEN
    if not token:
        raise CatalogError(
            "TgStat: не настроен API-ключ. Добавьте TGSTAT_API_TOKEN в .env "
            "(ключ выдаётся на tgstat.ru после оплаты тарифа)"
        )
    if not query:
        raise CatalogError("TgStat API работает только с поисковым запросом")
    items: list[CatalogItem] = []
    seen: set[str] = set()
    # Парсер внутри парсера: запрос по каждому слову отдельно, merge
    for word in split_query(query) or [query]:
        async with httpx.AsyncClient(timeout=20) as client:
            try:
                resp = await client.get(
                    "https://api.tgstat.ru/channels/search",
                    params={"token": token, "q": word, "limit": min(limit, 50)},
                )
            except httpx.HTTPError as e:
                raise CatalogError(f"TgStat недоступен: {e}") from e
            data = resp.json()
        if not data.get("ok"):
            raise CatalogError(f"TgStat вернул ошибку: {data}")
        for ch in data.get("result", []):
            username = (ch.get("username") or "").lstrip("@")
            key = username or ch.get("title") or ""
            if not key or key in seen:
                continue
            seen.add(key)
            items.append(CatalogItem(
                title=ch.get("title") or username,
                username=username,
                link=f"https://t.me/{username}" if username else "",
                description=ch.get("description") or "",
                members=ch.get("participants_count"),
                source="TgStat",
                kind=kind,
            ))
            if len(items) >= limit:
                break
        if progress:
            await progress(len(items))
        if len(items) >= limit:
            break
        await asyncio.sleep(config.CATALOG_PAGE_DELAY)
    return items


# ============================================================================
# Источник: VK API (официальный, нужен токен)
# ============================================================================

async def fetch_vk(kind: str, query: str | None, limit: int,
                   progress=None) -> list[CatalogItem]:
    """Поиск сообществ VK (groups.search). Требует VK_API_TOKEN.
    Возвращает vk.com-ссылки (это не Telegram-каналы)."""
    token = config.VK_API_TOKEN
    if not token:
        raise CatalogError(
            "VK: не настроен API-ключ. Добавьте VK_API_TOKEN в .env "
            "(токен создаётся на vk.com/dev — права groups)"
        )
    vtype = "page" if kind == "channel" else "group"
    async with httpx.AsyncClient(timeout=20) as client:
        try:
            resp = await client.get(
                "https://api.vk.com/method/groups.search",
                params={
                    "access_token": token, "v": "5.199",
                    "q": query or "", "type": vtype,
                    "count": min(limit, 200), "fields": "members_count,description",
                },
            )
        except httpx.HTTPError as e:
            raise CatalogError(f"VK API недоступен: {e}") from e
        data = resp.json()
    if "error" in data:
        raise CatalogError(f"VK API: {data['error'].get('error_msg', 'ошибка')}")
    items: list[CatalogItem] = []
    for g in (data.get("response") or {}).get("items", []):
        screen_name = g.get("screen_name") or str(g.get("id", ""))
        items.append(CatalogItem(
            title=g.get("name") or screen_name,
            username=screen_name,
            link=f"https://vk.com/{screen_name}",
            description=g.get("description") or "",
            members=g.get("members_count"),
            source="VK",
            kind=kind,
        ))
        if len(items) >= limit:
            break
    if progress:
        await progress(len(items))
    return items


# ============================================================================
# Диспетчер
# ============================================================================

# human-readable имена источников (для UI)
SOURCES = {
    "tg_search": "Поиск Telegram",
    "tg_cats": "Каталоги Telegram",
    "tgsearch": "tgsearch.org",
    "tmenu": "telegram.menu",
    "tgstat": "TgStat API",
    "vk": "VK",
}


async def collect(source: str, kind: str, query: str | None, limit: int,
                  session_name: str | None = None, progress=None) -> CatalogResult:
    """Собрать каталог из источника. kind: 'channel' | 'chat'."""
    result = CatalogResult()
    try:
        if source == "tg_search":
            if not query:
                raise CatalogError("Укажите поисковый запрос")
            if not session_name:
                raise CatalogError("Нет доступной сессии")
            result.items = await search_telegram(session_name, kind, query,
                                                 limit, progress)
        elif source == "tgsearch":
            result.items = await fetch_tgsearch(kind, query, limit, progress)
        elif source == "tmenu":
            result.items = await fetch_tmenu(kind, query, limit, progress)
        elif source == "tg_cats":
            if not session_name:
                raise CatalogError("Нет доступной сессии")
            result.items = await fetch_tg_catalogs(session_name, kind, limit,
                                                   query=query, progress=progress)
        elif source == "tgstat":
            result.items = await fetch_tgstat(kind, query, limit, progress)
        elif source == "vk":
            result.items = await fetch_vk(kind, query, limit, progress)
        else:
            raise CatalogError(f"Неизвестный источник: {source}")
    except CatalogError as e:
        result.errors.append(str(e))
    except Exception as e:
        logger.exception("Catalog collect failed: %s", e)
        result.errors.append(f"{type(e).__name__}: {e}")
    return result
