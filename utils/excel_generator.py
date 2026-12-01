"""
Excel Report Generator
Creates detailed Excel and TXT reports from parsing results
"""

import logging
from datetime import datetime
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from services.telethon_core import ParsedUser, ParsingResult

logger = logging.getLogger(__name__)


class ExcelGenerator:
    """Генератор Excel и TXT отчетов"""

    def __init__(self, output_dir: Path = Path("reports")):
        self.output_dir = output_dir
        self.output_dir.mkdir(exist_ok=True)

    def generate_reports(
        self,
        result: ParsingResult,
        parse_type: str,
        time_filter: str | None = None,
        include_bio: bool = False,
        include_gender: bool = False
    ) -> tuple[Path | None, Path | None]:
        """
        Создать оба отчёта: Excel (админы отделены и выделены) и TXT (админы сверху).
        Returns: (excel_path, txt_path)
        """
        try:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            target_name = self._sanitize_filename(result.target_title or "unknown")

            # Создаем Excel отчет
            excel_path = self.output_dir / f"{target_name}_{timestamp}.xlsx"
            self._create_excel_report(
                result, excel_path, parse_type, time_filter,
                include_bio=include_bio, include_gender=include_gender
            )

            # Создаем TXT отчет
            txt_path = self.output_dir / f"{target_name}_{timestamp}_usernames.txt"
            self._create_txt_report(result, txt_path)

            logger.info(f"Reports generated: {excel_path}, {txt_path}")
            return excel_path, txt_path

        except Exception:
            logger.exception("Error generating reports:")
            return None, None

    def _get_username_display(self, user: ParsedUser) -> str:
        """Получить отображаемый username или заглушку"""
        if user.username:
            return f"@{user.username}"
        else:
            # Вместо пустоты или "Нет" - понятное значение
            return "Скрыт"

    def _get_username_link(self, user: ParsedUser) -> str:
        """Получить ссылку на пользователя или ID"""
        if user.username:
            return f"https://t.me/{user.username}"
        else:
            return f"tg://user?id={user.user_id}"

    def _create_excel_report(
        self,
        result: ParsingResult,
        output_path: Path,
        parse_type: str,
        time_filter: str | None = None,
        include_bio: bool = False,
        include_gender: bool = False
    ):
        """Создать Excel отчет с админами в топе"""

        # Проверяем есть ли био/гендер в данных
        has_bio = include_bio or any(u.bio for u in result.users + result.admins)
        has_gender = include_gender or any(u.gender for u in result.users + result.admins)

        # Подготовка данных для админов (будут в топе)
        admins_data = []
        for admin in result.admins:
            row = {
                "Type": "👑 ADMIN",
                "Username": self._get_username_display(admin),
                "Link": self._get_username_link(admin),
                "UserID": admin.user_id,
                "FullName": self._get_full_name(admin),
                "Premium": "✨ Да" if admin.is_premium else "—",
                "LastActivityDate": admin.last_activity.strftime("%Y-%m-%d %H:%M:%S") if admin.last_activity else "N/A",
                "MessageCount": admin.message_count if admin.message_count else 0,
                "Phone": admin.phone if admin.phone else "—"
            }
            if has_bio:
                row["Bio"] = admin.bio or "—"
            if has_gender:
                row["Gender"] = admin.gender or "неизвестно"
            admins_data.append(row)

        # Подготовка данных для обычных пользователей
        users_data = []
        for user in result.users:
            if user.is_admin:  # Пропускаем админов - они уже добавлены
                continue

            row = {
                "Type": "User",
                "Username": self._get_username_display(user),
                "Link": self._get_username_link(user),
                "UserID": user.user_id,
                "FullName": self._get_full_name(user),
                "Premium": "✨ Да" if user.is_premium else "—",
                "LastActivityDate": user.last_activity.strftime("%Y-%m-%d %H:%M:%S") if user.last_activity else "N/A",
                "MessageCount": user.message_count,
                "Phone": user.phone if user.phone else "—"
            }
            if has_bio:
                row["Bio"] = user.bio or "—"
            if has_gender:
                row["Gender"] = user.gender or "неизвестно"
            users_data.append(row)

        # Объединяем: сначала админы, потом пользователи
        all_users_data = admins_data + users_data

        # Подготовка данных для листа Raw Data
        raw_data = []
        for msg in result.raw_messages[:1000]:  # Ограничиваем 1000 сообщениями
            username = msg.get('username')
            raw_data.append({
                "UserID": msg.get("user_id", ""),
                "Username": f"@{username}" if username else "Скрыт",
                "MessageText": msg.get("text", "")[:500],  # Ограничиваем длину
                "Date": msg.get("date", ""),
                "MessageLink": msg.get("message_link", "")
            })

        # Создаем DataFrame'ы
        df_all = pd.DataFrame(all_users_data)  # Все вместе: админы сверху
        df_admins_only = pd.DataFrame(admins_data)  # Только админы отдельно
        df_raw = pd.DataFrame(raw_data)

        # Записываем в Excel
        with pd.ExcelWriter(output_path, engine='openpyxl') as writer:
            # Лист Все участники (админы в топе, помечены)
            if not df_all.empty:
                df_all.to_excel(writer, sheet_name='Участники', index=False)
            else:
                pd.DataFrame({"Примечание": ["Пользователи не найдены"]}).to_excel(
                    writer, sheet_name='Участники', index=False
                )

            # Лист только с админами
            if not df_admins_only.empty:
                df_admins_only.to_excel(writer, sheet_name='Администраторы', index=False)
            else:
                pd.DataFrame({"Примечание": ["Администраторы не найдены"]}).to_excel(
                    writer, sheet_name='Администраторы', index=False
                )

            # Лист Raw Data
            if not df_raw.empty:
                df_raw.to_excel(writer, sheet_name='Сообщения', index=False)

            # Лист со статистикой
            stats_data = {
                "Параметр": [
                    "Цель парсинга",
                    "Тип парсинга",
                    "Временной фильтр",
                    "Всего пользователей найдено",
                    "Администраторов найдено",
                    "Сообщений просканировано",
                    "Время парсинга (сек)",
                    "Дата создания отчета"
                ],
                "Значение": [
                    result.target_title or "N/A",
                    "Канал (комментарии)" if parse_type == "channel" else "Чат (группа)",
                    time_filter or "Без фильтра",
                    len(result.users),
                    len(result.admins),
                    result.total_messages_scanned,
                    round(result.parsing_time, 2),
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                ]
            }
            df_stats = pd.DataFrame(stats_data)
            df_stats.to_excel(writer, sheet_name='Statistics', index=False)

        # Применяем стили
        self._apply_excel_styles(output_path)

    def _apply_excel_styles(self, excel_path: Path):
        """Применить стили к Excel файлу: заголовки, заливка ролей, ширина, freeze"""
        try:
            wb = load_workbook(excel_path)

            # Стили
            header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
            header_font = Font(bold=True, color="FFFFFF", size=11)
            admin_fill = PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid")   # золото
            premium_fill = PatternFill(start_color="E4DFEC", end_color="E4DFEC", fill_type="solid")  # сирень
            border = Border(
                left=Side(style='thin'),
                right=Side(style='thin'),
                top=Side(style='thin'),
                bottom=Side(style='thin')
            )

            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]

                # Стилизация заголовков
                for cell in ws[1]:
                    cell.fill = header_fill
                    cell.font = header_font
                    cell.alignment = Alignment(horizontal='center', vertical='center')
                    cell.border = border

                # Заливка строк по роли (только листы с колонкой Type/A)
                header_values = [c.value for c in ws[1]]
                if "Type" in header_values:
                    type_idx = header_values.index("Type") + 1
                    premium_idx = header_values.index("Premium") + 1 if "Premium" in header_values else None
                    for row in ws.iter_rows(min_row=2):
                        type_val = str(row[type_idx - 1].value or "")
                        if "ADMIN" in type_val:
                            for cell in row:
                                cell.fill = admin_fill
                        elif premium_idx and "Да" in str(row[premium_idx - 1].value or ""):
                            for cell in row:
                                cell.fill = premium_fill

                # Закрепляем строку заголовка
                ws.freeze_panes = "A2"

                # Автоширина колонок
                for column in ws.columns:
                    max_length = 0
                    column_letter = get_column_letter(column[0].column)

                    for cell in column:
                        try:
                            max_length = max(max_length, len(str(cell.value)))
                        except Exception:
                            logger.debug("Non-critical operation failed (ignored)", exc_info=True)

                    adjusted_width = min(max_length + 2, 50)  # Максимум 50
                    ws.column_dimensions[column_letter].width = adjusted_width

                # Границы для всех ячеек
                for row in ws.iter_rows():
                    for cell in row:
                        cell.border = border

            wb.save(excel_path)
            logger.info("Excel styles applied successfully")

        except Exception as e:
            logger.warning(f"Could not apply Excel styles: {e}")

    def _create_txt_report(self, result: ParsingResult, output_path: Path):
        """Создать TXT отчет со списком юзернеймов (админы сверху)"""
        try:
            admin_usernames = []
            user_usernames = []

            # Собираем юзернеймы админов
            for admin in result.admins:
                if admin.username:
                    admin_usernames.append(f"@{admin.username}")

            # Собираем юзернеймы обычных пользователей
            for user in result.users:
                if user.username and not user.is_admin:
                    user_usernames.append(f"@{user.username}")

            # Убираем дубликаты
            admin_usernames = sorted(set(admin_usernames))
            user_usernames = sorted(set(user_usernames))

            # Исключаем админов из обычных пользователей (если пересекаются)
            user_usernames = [u for u in user_usernames if u not in admin_usernames]

            # Записываем в файл
            with open(output_path, 'w', encoding='utf-8') as f:
                f.write(f"# Список юзернеймов - {result.target_title}\n")
                f.write(f"# Дата: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write(f"# Админов: {len(admin_usernames)} | Пользователей: {len(user_usernames)}\n")
                f.write(f"# Всего: {len(admin_usernames) + len(user_usernames)}\n\n")

                # Сначала админы
                if admin_usernames:
                    f.write("# ===== АДМИНИСТРАТОРЫ =====\n")
                    f.writelines(f"{username}\n" for username in admin_usernames)
                    f.write("\n")

                # Потом пользователи
                if user_usernames:
                    f.write("# ===== ПОЛЬЗОВАТЕЛИ =====\n")
                    f.writelines(f"{username}\n" for username in user_usernames)

            logger.info(f"TXT report created: {len(admin_usernames)} admins, {len(user_usernames)} users")

        except Exception as e:
            logger.error(f"Error creating TXT report: {e}")

    def _get_full_name(self, user: ParsedUser) -> str:
        """Получить полное имя пользователя"""
        parts = []
        if user.first_name:
            parts.append(user.first_name)
        if user.last_name:
            parts.append(user.last_name)

        if parts:
            return " ".join(parts)
        elif user.username:
            return f"@{user.username}"
        else:
            return f"ID: {user.user_id}"

    def _sanitize_filename(self, name: str) -> str:
        """Очистить имя файла от недопустимых символов"""
        invalid_chars = '<>:"/\\|?*'
        for char in invalid_chars:
            name = name.replace(char, '_')

        # Ограничиваем длину
        if len(name) > 50:
            name = name[:50]

        return name


# Глобальный экземпляр
excel_generator = ExcelGenerator()
