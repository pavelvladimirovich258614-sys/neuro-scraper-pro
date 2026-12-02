"""Тесты каталогов чатов и каналов (services/catalog_service.py)."""

import asyncio

from selectolax.lexbor import LexborHTMLParser

from services.catalog_service import (
    CatalogItem,
    _parse_tgsearch_card,
    collect,
)

TGSEARCH_CARD_HTML = """
<div class="channel-card"><div class="channel-card__wrapper" title="OKX Новости
Официальный канал"><div class="channel-card__media"><img
src="https://cdn1.tgsearch.org/images/d/5/d5.jpg" alt="OKX Новости"
loading="lazy"></div><div class="channel-card__text"><h2
class="channel-card__title"><a href="/channel/15532129371">OKX Новости</a></h2>
<ul class="channel-card__options"><li><i class="fa fa-user"></i> 3.74M</li>
<li>@okx_ru</li></ul><div class="channel-card__description">Официальный
новостной канал криптобиржи OKX</div></div></div></div>
"""


def test_tgsearch_card_full_parse():
    """Карточка tgsearch: название, username, подписчики, описание."""
    tree = LexborHTMLParser(TGSEARCH_CARD_HTML)
    card = tree.css_first("div.channel-card")
    item = _parse_tgsearch_card(card)

    assert item is not None
    assert item.title == "OKX Новости"
    assert item.username == "okx_ru"
    assert item.link == "https://t.me/okx_ru"
    assert item.members == 3_740_000
    assert "OKX" in item.description


def test_tgsearch_card_small_counts():
    """Подписчики с суффиксом K и без — парсятся корректно."""
    html = TGSEARCH_CARD_HTML.replace("3.74M", "12.5K")
    tree = LexborHTMLParser(html)
    item = _parse_tgsearch_card(tree.css_first("div.channel-card"))
    assert item.members == 12_500

    html2 = TGSEARCH_CARD_HTML.replace("3.74M", "940")
    item2 = _parse_tgsearch_card(
        LexborHTMLParser(html2).css_first("div.channel-card"))
    assert item2.members == 940


def test_tmenu_title_extraction():
    """telegram.menu: название извлекается из title-атрибута «...»."""
    from services.catalog_service import TMENU_TITLE_RE

    title_attr = 'Открыть канал «Леонардо Дайвинчик» в Telegram'
    m = TMENU_TITLE_RE.search(title_attr)
    assert m is not None
    assert m.group(1) == "Леонардо Дайвинчик"


def test_catalog_item_defaults():
    """CatalogItem: поля по умолчанию."""
    item = CatalogItem(title="Test", username="test_chat", link="https://t.me/test_chat")
    assert item.members is None
    assert item.kind == "channel"
    assert item.source == ""


def test_collect_unknown_source():
    """collect с неизвестным источником возвращает ошибку, не бросает исключение."""
    result = asyncio.run(collect("nope", "channel", None, 10))
    assert result.items == []
    assert len(result.errors) == 1
    assert "Неизвестный источник" in result.errors[0]


def test_tgstat_without_token():
    """TgStat без API-ключа даёт понятную ошибку (не исключение)."""
    from services import catalog_service

    catalog_service.config.TGSTAT_API_TOKEN = ""
    result = asyncio.run(catalog_service.collect("tgstat", "channel", "тест", 10))
    assert result.items == []
    assert any("TGSTAT_API_TOKEN" in e for e in result.errors)


def test_vk_without_token():
    """VK без API-ключа даёт понятную ошибку (не исключение)."""
    from services import catalog_service

    catalog_service.config.VK_API_TOKEN = ""
    result = asyncio.run(catalog_service.collect("vk", "chat", "тест", 10))
    assert result.items == []
    assert any("VK_API_TOKEN" in e for e in result.errors)


def test_tmenu_rejects_query():
    """telegram.menu не поддерживает поиск — CatalogError, не падение."""
    from services import catalog_service
    from services.catalog_service import CatalogError

    async def fake_fetch(*args, **kwargs):
        return await catalog_service.fetch_tmenu(*args, **kwargs)

    result = asyncio.run(catalog_service.collect("tmenu", "channel", "запрос", 10))
    assert result.items == []
    assert any("не поддерживает поиск" in e for e in result.errors)
    del fake_fetch
    del CatalogError


def test_catalog_excel_report(tmp_path):
    """Excel-отчёт каталога: файл создаётся, колонки и стили на месте."""
    from openpyxl import load_workbook

    from utils.excel_generator import ExcelGenerator

    gen = ExcelGenerator(output_dir=tmp_path)
    items = [
        CatalogItem(title="Канал А", username="kanal_a", link="https://t.me/kanal_a",
                    description="Первый", members=150_000, source="tgsearch.org"),
        CatalogItem(title="Канал Б", username="kanal_b", link="https://t.me/kanal_b",
                    description="Второй", members=20_000, source="tgsearch.org"),
        CatalogItem(title="Канал В", username="kanal_v", link="https://t.me/kanal_v",
                    description="", members=None, source="tgsearch.org"),
    ]
    excel_path, txt_path = gen.generate_catalog_reports(
        items, kind="channel", source_name="tgsearch.org", query="тест"
    )

    assert excel_path is not None and excel_path.exists()
    assert txt_path is not None and txt_path.exists()

    wb = load_workbook(excel_path)
    ws = wb.active
    headers = [c.value for c in ws[2]]
    assert headers == ["№", "Название", "Описание", "Ссылка", "Подписчики", "Источник"]

    # Сортировка по подписчикам: 150k сверху
    assert ws.cell(row=3, column=2).value == "Канал А"
    # Шапка стилизована
    header_cell = ws.cell(row=2, column=1)
    assert header_cell.font.bold is True

    # TXT: только ссылки, крупнейший сверху
    txt = txt_path.read_text(encoding="utf-8").strip().splitlines()
    assert txt == ["https://t.me/kanal_a", "https://t.me/kanal_b", "https://t.me/kanal_v"]


def test_matches_query():
    """Фильтр каталогов: совпадение по ЛЮБОМУ слову запроса (OR)."""
    from services.catalog_service import _matches_query

    # одно слово: вхождение в название/описание/username
    assert _matches_query("Маркетинг про", "", "kanal", "маркетинг")
    assert _matches_query("Канал", "про маркетинг и продажу", "kanal", "маркетинг")
    assert _matches_query("Канал", "", "marketing_chat", "MARKETING")
    assert not _matches_query("Канал", "", "kanal", "маркетинг")
    assert _matches_query("Канал", "", "kanal", None)  # без запроса — всё проходит

    # несколько слов: достаточно совпадения ЛЮБОГО
    assert _matches_query("Эзотерика", "гороскопы", "esoteric", "эзотерика, желания")
    assert _matches_query("Желания и цели", "", "wishes", "эзотерика, желания")
    assert not _matches_query("Стройка", "ремонт", "remont", "эзотерика, желания")


def test_split_query():
    """Разбивка запроса: до 5 слов, короткие отбрасываются."""
    from services.catalog_service import split_query

    assert split_query("эзотерика, желания, новизна") == ["эзотерика", "желания", "новизна"]
    assert split_query("крипта  инвестиции  трейдинг") == ["крипта", "инвестиции", "трейдинг"]
    assert len(split_query("а1 б2 в3 г4 д5 е6 ё7 ж8 з9")) == 5  # лишние отсечены
    assert split_query("ко  и  на") == ["ко", "на"]  # односимвольные отброшены
    assert split_query(None) == []
    assert split_query("") == []


def test_match_score_relevance():
    """Счёт релевантности: сколько слов совпало."""
    from services.catalog_service import _match_score, split_query

    words = split_query("маркетинг, продажи")
    assert _match_score("Маркетинг и продажи", "", "mkt", words) == 2
    assert _match_score("Только маркетинг", "", "mkt", words) == 1
    assert _match_score("Стройка", "", "remont", words) == 0


def test_split_query_no_limit():
    """limit=None — все слова (обрезку по config делает хендлер)."""
    from services.catalog_service import split_query

    q = "эзотерика желания новизна гадания мистика луна"
    assert len(split_query(q, limit=None)) == 6
    assert len(split_query(q)) == 5  # по умолчанию режется до 5


def test_stem():
    """Лёгкий стеммер: корень >= 4 символов, однокоренные слова совпадают."""
    from services.catalog_service import _stem

    assert _stem("эзотерика") == _stem("эзотерический") == "эзотер"
    assert _stem("мода") == "мода"   # короткие слова не режем
    assert _stem("Test") == "test"
    assert _stem("Wishes") == "wish"
    # «желания»/«желаний»/«новизна»/«новизны» дают корни разной длины —
    # их сводит префиксное правило в _match_score (см. тест ниже)


def test_match_score_stem_matching():
    """Однокоренные слова находят друг друга (корень + общий префикс)."""
    from services.catalog_service import _match_score, split_query

    assert _match_score("Эзотерический канал", "", "magic",
                        split_query("эзотерика")) == 1
    assert _match_score("Исполнение желаний", "", "wish",
                        split_query("желания")) == 1
    assert _match_score("Только новизны", "", "x",
                        split_query("новизна")) == 1
    # разные корни — мимо
    assert _match_score("Стройка", "", "remont",
                        split_query("новизна")) == 0
