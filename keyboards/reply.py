from aiogram.types import KeyboardButton, ReplyKeyboardMarkup


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🛍️ Просмотр витрин"), KeyboardButton(text="🏪 Моя витрина")],
            [KeyboardButton(text="📋 Каталог"), KeyboardButton(text="🏪 Прилавок")],
            [KeyboardButton(text="⚙️ Настройки")],
        ],
        resize_keyboard=True,
    )
