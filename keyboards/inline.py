from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config import CATEGORIES, CATEGORY_LABELS


def server_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🇪🇺 Европа (EU)", callback_data="set_server:eu"),
                InlineKeyboardButton(text="🌏 Азия (Asia)", callback_data="set_server:asia"),
            ]
        ]
    )


def open_mode_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Открыта для всех", callback_data="set_mode:Открыта для всех")],
            [InlineKeyboardButton(text="По заявке", callback_data="set_mode:По заявке")],
            [InlineKeyboardButton(text="По коду", callback_data="set_mode:По коду")]
        ]
    )


def cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⤴️ Отмена", callback_data="cancel")]
        ]
    )


def showcase_nav_kb(index: int, total: int) -> InlineKeyboardMarkup | None:
    if total <= 1:
        return None

    buttons = []
    if index > 0:
        buttons.append(InlineKeyboardButton(text="⬅️", callback_data=f"showcase:{index - 1}"))
    buttons.append(InlineKeyboardButton(text=f"{index + 1}/{total}", callback_data="noop"))
    if index < total - 1:
        buttons.append(InlineKeyboardButton(text="➡️", callback_data=f"showcase:{index + 1}"))

    return InlineKeyboardMarkup(inline_keyboard=[buttons])


def settings_edit_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="✏️ Изменить", callback_data="edit_settings")]
        ]
    )


def catalog_kb(active_category: str, page: int, total_pages: int) -> InlineKeyboardMarkup:
    cat_buttons = []
    for cat in CATEGORIES:
        label = CATEGORY_LABELS[cat]
        text = f"• {label} •" if cat == active_category else label
        cat_buttons.append(InlineKeyboardButton(text=text, callback_data=f"catalog:{cat}:0"))

    rows: list[list[InlineKeyboardButton]] = [cat_buttons]
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="⬅️", callback_data=f"catalog:{active_category}:{page - 1}"))
        nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="➡️", callback_data=f"catalog:{active_category}:{page + 1}"))
        rows.append(nav)

    rows.append([InlineKeyboardButton(text="🔍 Поиск сообщением", callback_data="start_search")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def item_category_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=CATEGORY_LABELS[cat], callback_data=f"add_item_cat:{cat}")]
        for cat in CATEGORIES
    ]
    rows.append([InlineKeyboardButton(text="⤴️ Отмена", callback_data="cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def search_prompt_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📋 Каталог предметов", callback_data=f"catalog:{CATEGORIES[0]}:0")],
            [InlineKeyboardButton(text="⤴️ Отмена", callback_data="cancel")],
        ]
    )


def clear_showcase_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🗑️ Удалить мою витрину", callback_data="clear_showcase")]
        ]
    )
