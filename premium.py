"""
Premium design system for NeuroScraper Pro
Custom (premium) emoji IDs and Rich Text helpers (Bot API 9.4)

- В тексте: premium.tg("rocket") -> <tg-emoji emoji-id="...">🚀</tg-emoji>
- В кнопках: premium.icon("rocket") -> icon_custom_emoji_id
"""

# ===== ПРЕМИУМ-ЭМОДЗИ (custom_emoji_id, предоставлены владельцем) =====

EMOJI = {
    "rocket":   "5330237710655306682",   # старт / запуск
    "chart":    "6267172559851099903",   # статистика / каналы
    "target":   "6267229004311303657",   # цель / пост
    "group":    "5447109070769137250",   # группы / чаты
    "plus":     "6264925819508888658",   # добавить
    "list":     "6282567341842633593",   # списки / аккаунты
    "ref":      "6285301612512549248",   # рефералы
    "help":     "6269331369327859323",   # помощь
    "premium":  "6264510702329797113",   # премиум
    "settings": "6266794310671275367",   # настройки
    "back":     "5318986077455795572",   # назад / меню
    "danger":   "5193209274452425995",   # опасное действие
    "success":  "5267421370114914946",   # успех / готово
    "channel":  "6267172559851099903",   # канал подписки (переиспользует chart)
}

# Запасные обычные эмодзи (показываются тем, у кого нет Telegram Premium)
FALLBACK = {
    "rocket":   "🚀",
    "chart":    "📊",
    "target":   "🎯",
    "group":    "👥",
    "plus":     "➕",
    "list":     "📱",
    "ref":      "🤝",
    "help":     "❓",
    "premium":  "💎",
    "settings": "⚙️",
    "back":     "🔙",
    "danger":   "⚠️",
    "success":  "✅",
    "channel":  "📢",
}


def icon(key: str) -> str:
    """ID премиум-эмодзи для icon_custom_emoji_id кнопки."""
    return EMOJI[key]


def tg(key: str) -> str:
    """Премиум-эмодзи для HTML-текста (с обычным эмодзи как fallback)."""
    return f'<tg-emoji emoji-id="{EMOJI[key]}">{FALLBACK[key]}</tg-emoji>'
