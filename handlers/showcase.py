import io

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InputMediaPhoto, Message

from config import ADMIN_IDS, CATEGORIES, CATEGORY_LABELS, ITEMS_SET, MAX_USER_PHOTOS, add_item_to_category
from keyboards.inline import (
    cancel_kb,
    clear_showcase_kb,
    item_category_kb,
    showcase_nav_kb,
)
from services.gemini_worker import (
    ImageTask,
    can_user_enqueue,
    enqueue_image_task,
    get_queue_position,
    get_user_queued_count,
    is_worker_busy,
)
from services.storage import get_server_db, has_profile, users_db

router = Router()
MAX_PHOTO_BYTES = 10 * 1024 * 1024  # 10 МБ
MAX_ITEM_LEN = 100


class AdminAddItemStates(StatesGroup):
    waiting_category = State()
    waiting_name = State()


async def _get_showcase_payload(server: str, index: int, viewer_id: int):
    db = get_server_db(server)
    viewer_key = str(viewer_id)
    active_shops = [
        (owner_id, shop)
        for owner_id, shop in db.items()
        if shop.get("photos")
        and owner_id != viewer_key
        and not users_db.get(owner_id, {}).get("is_banned")
    ]
    if not active_shops:
        return None, None, None

    index = index % len(active_shops)
    owner_id, shop = active_shops[index]
    owner = users_db.get(owner_id, {})

    caption = (
        f"Код планеты: {owner.get('planet_code', 'Не указан')}\n"
        f"UID: {owner.get('uid', 'Не указан')}\n"
        f"Режим планеты: {owner.get('open_mode', 'Не указан')}"
    )
    return shop["photos"][0], caption, showcase_nav_kb(index, len(active_shops))


@router.message(F.text == "🛍️ Просмотр витрин")
@router.message(Command("showcases"))
async def menu_showcases(message: Message, bot: Bot) -> None:
    if not has_profile(message.from_user.id):
        await message.answer("Сначала настройте профиль через /start.")
        return
    user = users_db[str(message.from_user.id)]
    server = user.get("server", "eu")
    photo_id, caption, kb = await _get_showcase_payload(server, 0, message.from_user.id)
    if not photo_id:
        await message.answer(f"На сервере {server.upper()} пока нет ни одной витрины.")
        return
    await bot.send_photo(
        chat_id=message.chat.id,
        photo=photo_id,
        caption=caption,
        reply_markup=kb,
    )


@router.callback_query(F.data.startswith("showcase:"))
async def cb_showcase_nav(callback: CallbackQuery) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    try:
        index = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer("Некорректный индекс витрины.")
        return
    user = users_db[str(callback.from_user.id)]
    server = user.get("server", "eu")
    photo_id, caption, kb = await _get_showcase_payload(server, index, callback.from_user.id)
    if not photo_id:
        await callback.answer("Витрин больше нет.")
        return
    if callback.message:
        try:
            await callback.message.edit_media(
                media=InputMediaPhoto(media=photo_id, caption=caption),
                reply_markup=kb,
            )
        except TelegramBadRequest:
            pass
    await callback.answer()


@router.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(F.data == "clear_showcase")
async def cb_clear_showcase(callback: CallbackQuery) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    uid_key = str(callback.from_user.id)
    server = users_db[uid_key].get("server", "eu")
    removed = get_server_db(server).pop(uid_key, None)
    if callback.message:
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
    if removed:
        await callback.answer("Витрина удалена.")
        if callback.message:
            await callback.message.answer(f"Ваша витрина удалена (0/{MAX_USER_PHOTOS} фото).")
    else:
        await callback.answer("Витрина уже пуста.")


@router.message(F.text == "📸 Добавить витрину")
@router.message(Command("add"))
async def menu_add_showcase(message: Message) -> None:
    if not has_profile(message.from_user.id):
        await message.answer("Сначала настройте профиль через /start.")
        return
    uid_key = str(message.from_user.id)
    server = users_db[uid_key].get("server", "eu")
    count = len(get_server_db(server).get(uid_key, {}).get("photos", []))
    kb = clear_showcase_kb() if count > 0 else None
    await message.answer(
        f"Отправьте скриншот(ы) вашей витрины (сейчас: {count}/{MAX_USER_PHOTOS} фото).\n"
        "Бот распознает предметы с помощью Gemini и добавит их в вашу витрину.",
        reply_markup=kb,
    )


@router.message(Command("add_item"))
async def cmd_add_item(message: Message, state: FSMContext) -> None:
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await message.answer("У вас нет прав для этой команды.")
        return
    await state.set_state(AdminAddItemStates.waiting_category)
    await message.answer("Выберите категорию для нового предмета:", reply_markup=item_category_kb())


@router.callback_query(AdminAddItemStates.waiting_category, F.data.startswith("add_item_cat:"))
async def process_admin_add_item_cat(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.from_user or callback.from_user.id not in ADMIN_IDS:
        await state.clear()
        await callback.answer("У вас нет прав.", show_alert=True)
        return
    category = callback.data.split(":", 1)[1]
    if category not in CATEGORIES:
        await callback.answer("Некорректная категория.", show_alert=True)
        return
    await state.update_data(category=category)
    await state.set_state(AdminAddItemStates.waiting_name)
    if callback.message:
        await callback.message.edit_text(f"Категория: {CATEGORY_LABELS[category]}")
        await callback.message.answer("Введите название нового предмета:", reply_markup=cancel_kb())
    await callback.answer()


@router.message(AdminAddItemStates.waiting_name)
async def process_admin_add_item(message: Message, state: FSMContext) -> None:
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await state.clear()
        await message.answer("У вас нет прав для этой команды.")
        return
    if not message.text:
        await message.answer("Пожалуйста, введите название предмета текстом.", reply_markup=cancel_kb())
        return
    name = message.text.strip().lower().replace("ё", "е")
    data = await state.get_data()
    category = data.get("category")
    await state.clear()
    if category not in CATEGORIES:
        await message.answer("Категория не выбрана, начните заново через /add_item.")
        return
    if not name or len(name) > MAX_ITEM_LEN:
        await message.answer(f"Название должно быть от 1 до {MAX_ITEM_LEN} символов.")
        return
    if name in ITEMS_SET:
        await message.answer(f"Предмет «{name}» уже есть в базе.")
        return
    add_item_to_category(category, name)
    await message.answer(f"Предмет «{name}» добавлен в категорию {CATEGORY_LABELS[category]}!")


@router.message(F.photo)
async def handle_photo(message: Message, bot: Bot) -> None:
    if not has_profile(message.from_user.id):
        await message.answer("Сначала настройте профиль через /start.")
        return

    uid_key = str(message.from_user.id)
    server = users_db[uid_key].get("server", "eu")
    existing_photos = len(get_server_db(server).get(uid_key, {}).get("photos", []))
    queued_photos = get_user_queued_count(message.from_user.id)
    if existing_photos + queued_photos >= MAX_USER_PHOTOS:
        await message.answer(
            f"Достигнут лимит: максимум {MAX_USER_PHOTOS} фото на человека.",
            reply_markup=clear_showcase_kb() if existing_photos > 0 else None,
        )
        return

    if not can_user_enqueue(message.from_user.id):
        await message.answer("Превышен лимит скриншотов в очереди. Дождитесь обработки текущих.")
        return

    photo = message.photo[-1]
    if photo.file_size and photo.file_size > MAX_PHOTO_BYTES:
        await message.answer("Файл слишком большой (максимум 10 МБ).")
        return

    buf = io.BytesIO()
    await bot.download(photo, destination=buf)
    image_bytes = buf.getvalue()
    if len(image_bytes) > MAX_PHOTO_BYTES:
        await message.answer("Файл слишком большой (максимум 10 МБ).")
        return

    busy = is_worker_busy()
    pos = get_queue_position()
    username = f"@{message.from_user.username}" if message.from_user.username else message.from_user.full_name
    enqueued = enqueue_image_task(
        ImageTask(
            user_id=message.from_user.id,
            chat_id=message.chat.id,
            username=username,
            file_id=photo.file_id,
            image_bytes=image_bytes,
        )
    )
    if not enqueued:
        await message.answer("Очередь переполнена, попробуйте чуть позже.")
        return

    if busy:
        await message.answer(
            f"Сейчас обрабатывается другой скриншот. Вы добавлены в очередь (позиция: {pos})."
        )
    else:
        await message.answer("Скриншот принят в обработку, ожидайте...")
