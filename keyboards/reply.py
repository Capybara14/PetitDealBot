from aiogram.types import KeyboardButton, ReplyKeyboardMarkup


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🛍️ Просмотр витрин"), KeyboardButton(text="🔍 Поиск предмета")],
            [KeyboardButton(text="📋 Каталог предметов"), KeyboardButton(text="📸 Добавить витрину")],
            [KeyboardButton(text="⚙️ Настройки")],
        ],
        resize_keyboard=True,
    )
