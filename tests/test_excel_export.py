"""Тесты выгрузки: Excel (админы отделены и выделены) + TXT (админы сверху)."""

from openpyxl import load_workbook

from services.telethon_core import ParsedUser, ParsingResult
from utils.excel_generator import excel_generator


def _fake_result() -> ParsingResult:
    users = [
        ParsedUser(user_id=1, username="regular1", first_name="Иван",
                   message_count=3, last_activity=None),
        ParsedUser(user_id=2, username="prem1", first_name="Мария",
                   is_premium=True, message_count=5, last_activity=None),
    ]
    admins = [
        ParsedUser(user_id=3, username="boss", first_name="Ольга",
                   is_admin=True, message_count=0, last_activity=None),
    ]
    return ParsingResult(
        users=users,
        admins=admins,
        raw_messages=[],
        target_title="Тестовый чат",
        total_messages_scanned=8,
        parsing_time=1.5,
    )


def test_generate_reports_two_files(tmp_path):
    result = _fake_result()
    excel_path, txt_path = excel_generator.generate_reports(
        result, parse_type="chat_dialogs", include_bio=False, include_gender=False
    )
    assert excel_path and excel_path.exists()
    assert txt_path and txt_path.exists()

    # Excel: листы Участники + Администраторы, Premium колонка и заливка
    wb = load_workbook(excel_path)
    assert "Участники" in wb.sheetnames
    assert "Администраторы" in wb.sheetnames

    ws = wb["Участники"]
    headers = [c.value for c in ws[1]]
    assert "Premium" in headers
    assert "UserID" in headers
    assert ws.freeze_panes == "A2"

    # Первая строка данных — админ (золотая заливка)
    first_row = next(iter(ws.iter_rows(min_row=2, max_row=2)))
    assert "ADMIN" in str(first_row[0].value)
    assert first_row[0].fill.start_color.rgb.endswith("FFF2CC")

    # Админ не дублируется в списке участников
    ids = [row[3].value for row in ws.iter_rows(min_row=2)]
    assert ids.count(3) == 1

    # TXT: секция админов идёт выше секции пользователей
    text = txt_path.read_text(encoding="utf-8")
    assert "АДМИНИСТРАТОРЫ" in text
    assert "@boss" in text
    assert "@regular1" in text
    assert text.index("АДМИНИСТРАТОРЫ") < text.index("ПОЛЬЗОВАТЕЛИ")

    excel_path.unlink(missing_ok=True)
    txt_path.unlink(missing_ok=True)
