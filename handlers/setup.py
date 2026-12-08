import html
import time

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import ADMIN_IDS, VALID_LANGS
from keyboards.inline import cancel_kb, lang_kb, settings_edit_kb
from keyboards.reply import main_menu_kb
from services.storage import has_profile, users_db

router = Router()
MAX_FIELD_LEN = 64
VALID_SERVERS = {"eu", "asia"}


class SetupStates(StatesGroup):
    waiting_uid = State()
    waiting_planet_code = State()
    waiting_lang = State()


class BugReportStates(StatesGroup):
    waiting_text = State()


async def start_setup(message: Message, state: FSMContext) -> None:
    await state.set_state(SetupStates.waiting_uid)
    await message.answer("Введите ваш игровой UID:")


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext) -> None:
    if not has_profile(message.from_user.id):
        await message.answer("Добро пожаловать в PetitDealBot! Давайте настроим ваш профиль.")
        await start_setup(message, state)
    else:
        await state.clear()
        await message.answer("С возвращением!", reply_markup=main_menu_kb())


@router.message(F.text == "⚙️ Настройки")
@router.message(Command("settings"))
async def menu_settings(message: Message, state: FSMContext) -> None:
    if has_profile(message.from_user.id):
        user = users_db[str(message.from_user.id)]
        lang_label = "English" if user.get("lang") == "en" else "Русский"
        await message.answer(
            f"Текущие настройки:\n"
            f"UID: {user.get('uid', '-')}\n"
            f"Звёздный код: {user.get('planet_code', '-')}\n"
            f"Язык игры: {lang_label}",
            reply_markup=settings_edit_kb(),
        )
    else:
        await start_setup(message, state)


@router.callback_query(F.data == "edit_settings")
async def cb_edit_settings(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    if callback.message:
        await start_setup(callback.message, state)


@router.message(SetupStates.waiting_uid)
async def process_uid(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("Пожалуйста, введите UID текстом.")
        return
    uid = message.text.strip()
    if not uid.isdigit() or len(uid) != 9 or uid[0] not in ("7", "8"):
        await message.answer("Некорректный UID. Введите 9-значный игровой UID:")
        return
    server = "eu" if uid[0] == "7" else "asia"
    await state.update_data(uid=uid, server=server)
    await state.set_state(SetupStates.waiting_planet_code)
    await message.answer("Введите ваш звёздный код:")


@router.callback_query(F.data == "change_lang")
async def cb_change_lang(callback: CallbackQuery) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    await callback.answer()
    if callback.message:
        await callback.message.answer("Введите язык вашей игры", reply_markup=lang_kb())


@router.callback_query(F.data.startswith("set_lang:"))
async def cb_set_lang(callback: CallbackQuery, state: FSMContext) -> None:
    lang = callback.data.split(":", 1)[1]
    if lang not in VALID_LANGS:
        await callback.answer("Некорректный язык.", show_alert=True)
        return

    current_state = await state.get_state()
    if current_state == SetupStates.waiting_lang:
        data = await state.get_data()
        if "server" not in data or "uid" not in data or "planet_code" not in data:
            await state.clear()
            if callback.message:
                await callback.message.answer("Сессия настройки устарела. Начните заново через /start.")
            await callback.answer()
            return
        entry = users_db.setdefault(str(callback.from_user.id), {})
        entry.update(
            {
                "server": data["server"],
                "uid": data["uid"],
                "planet_code": data["planet_code"],
                "lang": lang,
            }
        )
        entry.setdefault("last_showcase_ts", time.time())
        await state.clear()
        if callback.message:
            await callback.message.edit_text(f"Язык: {'English' if lang == 'en' else 'Русский'}")
            await callback.message.answer("Настройки сохранены!", reply_markup=main_menu_kb())
        await callback.answer()
        return

    if has_profile(callback.from_user.id):
        users_db[str(callback.from_user.id)]["lang"] = lang
        if callback.message:
            await callback.message.edit_text(
                f"Язык игры обновлён: {'English' if lang == 'en' else 'Русский'}"
            )
    await callback.answer()


@router.message(SetupStates.waiting_planet_code)
async def process_planet_code(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("Пожалуйста, введите звёздный код текстом.")
        return
    planet_code = message.text.strip()
    if len(planet_code) not in (8, 12):
        await message.answer("Звёздный код должен содержать 8 или 12 символов. Попробуйте ещё раз:")
        return
    if len(planet_code) == 12:
        planet_code = planet_code[4:]
    await state.update_data(planet_code=planet_code)
    await state.set_state(SetupStates.waiting_lang)
    await message.answer("Введите язык вашей игры", reply_markup=lang_kb())


@router.message(Command("bug"))
async def cmd_bug_report(message: Message, state: FSMContext) -> None:
    await state.set_state(BugReportStates.waiting_text)
    await message.answer(
        "Опишите проблему или баг (можно прикрепить скриншот):",
        reply_markup=cancel_kb(),
    )


@router.message(BugReportStates.waiting_text)
async def process_bug_report(message: Message, state: FSMContext, bot: Bot) -> None:
    report_text = (message.text or message.caption or "").strip()
    if not report_text and not message.photo:
        await message.answer("Пожалуйста, опишите проблему текстом или прикрепите скриншот.", reply_markup=cancel_kb())
        return
    await state.clear()

    sender = f"@{message.from_user.username}" if message.from_user.username else message.from_user.full_name
    admin_text = (
        f"🐞 <b>Репорт о баге</b>\n"
        f"От: {html.escape(sender)} (ID: <code>{message.from_user.id}</code>)\n\n"
        f"{html.escape(report_text[:3500])}"
    )

    for admin_id in ADMIN_IDS:
        try:
            if message.photo:
                await bot.send_photo(
                    admin_id,
                    photo=message.photo[-1].file_id,
                    caption=admin_text[:1024],
                    parse_mode="HTML",
                )
            else:
                await bot.send_message(admin_id, admin_text, parse_mode="HTML")
        except Exception:
            pass

    await message.answer("Спасибо! Сообщение об ошибке отправлено администраторам.", reply_markup=main_menu_kb())


@router.callback_query(F.data == "cancel")
async def cb_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    if callback.message:
        try:
            await callback.message.edit_text("Действие отменено.")
        except TelegramBadRequest:
            try:
                await callback.message.edit_reply_markup(reply_markup=None)
            except TelegramBadRequest:
                pass
    await callback.answer()
