from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from config import CATEGORIES, CATEGORY_LABELS


def cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Отмена", callback_data="cancel")]
        ]
    )


def _nav_row(index: int, total: int, prefix: str) -> list[InlineKeyboardButton]:
    left = (
        InlineKeyboardButton(text="⬅️", callback_data=f"{prefix}:{index - 1}", style="primary")
        if index > 0
        else InlineKeyboardButton(text="\u2800", callback_data="noop")
    )
    counter = InlineKeyboardButton(text=f"{index + 1}/{total}", callback_data="noop")
    right = (
        InlineKeyboardButton(text="➡️", callback_data=f"{prefix}:{index + 1}", style="primary")
        if index < total - 1
        else InlineKeyboardButton(text="\u2800", callback_data="noop")
    )
    return [left, counter, right]


def showcase_nav_kb(index: int, total: int, owner_id: str) -> InlineKeyboardMarkup:
    rows = []
    if total > 1:
        rows.append(_nav_row(index, total, "showcase"))
    rows.append([InlineKeyboardButton(text="Не интересно", callback_data=f"hide_shop:{index}:{owner_id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def settings_edit_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✏️ Изменить", callback_data="edit_settings"),
                InlineKeyboardButton(text="🌐 Язык", callback_data="change_lang"),
            ]
        ]
    )


def lang_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🇷🇺 Русский", callback_data="set_lang:ru"),
                InlineKeyboardButton(text="🇬🇧 English", callback_data="set_lang:en"),
            ]
        ]
    )


def catalog_kb(
    active_category: str,
    page: int,
    total_pages: int,
) -> InlineKeyboardMarkup:
    cat_buttons = []
    for cat in CATEGORIES:
        label = CATEGORY_LABELS[cat]
        text = f"• {label} •" if cat == active_category else label
        cat_buttons.append(InlineKeyboardButton(text=text, callback_data=f"catalog:{cat}:0"))

    rows: list[list[InlineKeyboardButton]] = [cat_buttons]
    if total_pages > 1:
        rows.append(_nav_row(page, total_pages, f"catalog:{active_category}"))
    rows.append([InlineKeyboardButton(text="🔍 Ручной поиск", callback_data="start_search")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def stall_kb(page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows = []
    if total_pages > 1:
        rows.append(_nav_row(page, total_pages, "stall_page"))
    rows.append([InlineKeyboardButton(text="🔔 Уведомить о товаре", callback_data="notify_stall", style="primary")])
    rows.append([InlineKeyboardButton(text="🔍 Ручной поиск", callback_data="start_search")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def back_to_stall_kb(page: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="⬅️ Назад к прилавку", callback_data=f"stall_page:{page}")]
        ]
    )


def back_to_catalog_kb(
    category: str,
    page: int,
    item_id: str | None = None,
    subscribed: bool = False,
) -> InlineKeyboardMarkup:
    rows = []
    if item_id is not None:
        notify_text = "🔕 Отписаться от уведомлений" if subscribed else "🔔 Уведомить"
        notify_style = None if subscribed else "primary"
        rows.append([
            InlineKeyboardButton(
                text=notify_text,
                callback_data=f"notify_item:{category}:{page}:{item_id}",
                style=notify_style,
            )
        ])
    rows.append([InlineKeyboardButton(text="⬅️ Назад к категориям", callback_data=f"catalog:{category}:{page}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def item_category_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=CATEGORY_LABELS[cat], callback_data=f"add_item_cat:{cat}")]
        for cat in CATEGORIES
    ]
    rows.append([InlineKeyboardButton(text="🔍 Ручной поиск", callback_data="start_search")])
    rows.append([InlineKeyboardButton(text="Отмена", callback_data="cancel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def my_showcase_kb(has_content: bool) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="📷 Добавить фото", callback_data="my_add_photo", style="primary"),
            InlineKeyboardButton(text="➕ Добавить предмет", callback_data="my_add_item", style="primary"),
        ]
    ]
    if has_content:
        rows.append([InlineKeyboardButton(text="Очистить витрину", callback_data="clear_showcase")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def my_item_details_kb(item_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Снять с витрины", callback_data=f"my_rm_item:{item_id}", style="danger")],
            [InlineKeyboardButton(text="⬅️ Назад к витрине", callback_data="my_showcase_back")],
        ]
    )


def add_item_mode_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✏️ Вручную", callback_data="my_add_item_manual", style="primary"),
                InlineKeyboardButton(text="📷 Со скриншота", callback_data="my_add_item_scan", style="primary"),
            ],
            [InlineKeyboardButton(text="Отмена", callback_data="cancel")],
        ]
    )


def owner_check_kb(confirm_data: str, deny_data: str, place: str = "витрины") -> InlineKeyboardMarkup:
    in_place = "на прилавке" if place == "прилавка" else "на полке"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=f"Да, снять с {place}",
                    callback_data=confirm_data,
                    style="danger",
                )
            ],
            [
                InlineKeyboardButton(
                    text=f"✅ Нет, товар есть {in_place}",
                    callback_data=deny_data,
                    style="primary",
                )
            ],
        ]
    )
