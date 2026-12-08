from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from keyboards.inline import cancel_kb, open_mode_kb, server_kb, settings_edit_kb
from keyboards.reply import main_menu_kb
from services.storage import has_profile, users_db

router = Router()
MAX_FIELD_LEN = 64
VALID_SERVERS = {"eu", "asia"}


class SetupStates(StatesGroup):
    waiting_server = State()
    waiting_uid = State()
    waiting_planet_code = State()
    waiting_open_mode = State()


async def start_setup(message: Message, state: FSMContext) -> None:
    await state.set_state(SetupStates.waiting_server)
    await message.answer("Выберите ваш сервер:", reply_markup=server_kb())


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    if not has_profile(message.from_user.id):
        await message.answer("Добро пожаловать в PetitDealBot! Давайте настроим ваш профиль.")
        await start_setup(message, state)
    else:
        await state.clear()
        await message.answer(
            "С возвращением!",
            reply_markup=main_menu_kb(),
        )


@router.message(F.text == "⚙️ Настройки")
@router.message(Command("settings"))
async def menu_settings(message: Message, state: FSMContext) -> None:
    if has_profile(message.from_user.id):
        user = users_db[str(message.from_user.id)]
        await message.answer(
            f"Текущие настройки:\n"
            f"Сервер: {user.get('server', 'eu').upper()}\n"
            f"UID: {user.get('uid', '-')}\n"
            f"Код планеты: {user.get('planet_code', '-')}\n"
            f"Режим открытия: {user.get('open_mode', '-')}",
            reply_markup=settings_edit_kb(),
        )
    else:
        await start_setup(message, state)


@router.callback_query(F.data == "edit_settings")
async def cb_edit_settings(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    if callback.message:
        await start_setup(callback.message, state)


@router.callback_query(SetupStates.waiting_server, F.data.startswith("set_server:"))
async def process_server(callback: CallbackQuery, state: FSMContext) -> None:
    server = callback.data.split(":", 1)[1]
    if server not in VALID_SERVERS:
        await callback.answer("Некорректный сервер.", show_alert=True)
        return
    await state.update_data(server=server)
    await state.set_state(SetupStates.waiting_uid)
    if callback.message:
        await callback.message.edit_text(f"Выбран сервер: {server.upper()}")
        await callback.message.answer("Введите ваш игровой UID:", reply_markup=cancel_kb())
    await callback.answer()


@router.message(SetupStates.waiting_uid)
async def process_uid(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("Пожалуйста, введите UID текстом.", reply_markup=cancel_kb())
        return
    uid = message.text.strip()
    if not uid or len(uid) > MAX_FIELD_LEN:
        await message.answer(f"UID должен быть от 1 до {MAX_FIELD_LEN} символов.", reply_markup=cancel_kb())
        return
    await state.update_data(uid=uid)
    await state.set_state(SetupStates.waiting_planet_code)
    await message.answer("Введите код вашей планеты:", reply_markup=cancel_kb())


@router.message(SetupStates.waiting_planet_code)
async def process_planet_code(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("Пожалуйста, введите код планеты текстом.", reply_markup=cancel_kb())
        return
    planet_code = message.text.strip()
    if not planet_code or len(planet_code) > MAX_FIELD_LEN:
        await message.answer(f"Код планеты должен быть от 1 до {MAX_FIELD_LEN} символов.", reply_markup=cancel_kb())
        return
    await state.update_data(planet_code=planet_code)
    await state.set_state(SetupStates.waiting_open_mode)
    await message.answer(
        "Выберите режим открытия вашей планеты (или напишите свой вариант):",
        reply_markup=open_mode_kb(),
    )


async def _save_user_profile(user_id: int, state: FSMContext, open_mode: str) -> bool:
    data = await state.get_data()
    if "server" not in data or "uid" not in data or "planet_code" not in data:
        await state.clear()
        return False
    entry = users_db.setdefault(str(user_id), {})
    entry.update(
        {
            "server": data["server"],
            "uid": data["uid"],
            "planet_code": data["planet_code"],
            "open_mode": open_mode,
        }
    )
    await state.clear()
    return True


@router.callback_query(SetupStates.waiting_open_mode, F.data.startswith("set_mode:"))
async def process_open_mode_cb(callback: CallbackQuery, state: FSMContext) -> None:
    open_mode = callback.data.split(":", 1)[1].strip()
    if not open_mode or len(open_mode) > MAX_FIELD_LEN:
        await callback.answer("Некорректный режим открытия.", show_alert=True)
        return
    saved = await _save_user_profile(callback.from_user.id, state, open_mode)
    if callback.message:
        if saved:
            await callback.message.edit_text(f"Режим открытия: {open_mode}")
            await callback.message.answer("Настройки сохранены!", reply_markup=main_menu_kb())
        else:
            await callback.message.answer("Сессия настройки устарела. Начните заново через /start.")
    await callback.answer()


@router.message(SetupStates.waiting_open_mode)
async def process_open_mode_text(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("Пожалуйста, выберите вариант кнопкой или введите текст.", reply_markup=open_mode_kb())
        return
    open_mode = message.text.strip()
    if not open_mode or len(open_mode) > MAX_FIELD_LEN:
        await message.answer(f"Режим должен быть от 1 до {MAX_FIELD_LEN} символов.", reply_markup=open_mode_kb())
        return
    saved = await _save_user_profile(message.from_user.id, state, open_mode)
    if saved:
        await message.answer("Настройки сохранены!", reply_markup=main_menu_kb())
    else:
        await message.answer("Сессия настройки устарела. Начните заново через /start.")


@router.callback_query(F.data == "cancel")
async def cb_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        await callback.message.answer("Действие отменено.", reply_markup=main_menu_kb())
    await callback.answer()
