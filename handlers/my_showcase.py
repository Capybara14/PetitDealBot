from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.methods import EditMessageText, SendRichMessage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    InputRichBlockCollage,
    InputRichBlockParagraph,
    InputRichBlockPhoto,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    Message,
    RichBlockTableCell,
    RichMessageButton,
    RichTextButton,
)

from config import (
    CATEGORY_LABELS,
    ITEMS_DB,
    MAX_USER_PHOTOS,
    get_item_name,
    get_item_price,
    normalize_text,
)
from keyboards.inline import (
    add_item_mode_kb,
    cancel_kb,
    my_item_details_kb,
    my_showcase_kb,
)
from services.gemini_worker import (
    ImageTask,
    can_user_enqueue,
    enqueue_image_task,
    notify_subscribers,
    spawn_bg,
)
import services.storage as storage
from services.storage import (
    add_items_to_server_db,
    get_server_db,
    has_profile,
    remove_item_from_showcase,
    remove_stall_item_from_showcase,
    remove_user_showcase,
    touch_user_showcase,
    users_db,
)

router = Router()
MAX_PHOTO_BYTES = 10 * 1024 * 1024  # 10 МБ


class MyShowcaseStates(StatesGroup):
    waiting_photo = State()
    waiting_item_query = State()
    waiting_scan_photo = State()


@router.callback_query(F.data == "clear_showcase")
async def cb_clear_showcase(callback: CallbackQuery) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    uid_key = str(callback.from_user.id)
    server = users_db[uid_key].get("server", "eu")
    removed = remove_user_showcase(server, uid_key)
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


def _build_my_showcase_message(user_id: int) -> tuple[InputRichMessage, InlineKeyboardMarkup]:
    uid_key = str(user_id)
    user = users_db[uid_key]
    server = user.get("server", "eu")
    lang = user.get("lang", "ru")
    shop = get_server_db(server).get(uid_key, {})
    photos = shop.get("photos", [])
    item_ids = [iid for iid in shop.get("items", []) if iid in ITEMS_DB]
    stall_items = shop.get("stall", [])

    blocks = []
    if photos:
        if len(photos) == 1:
            blocks.append(InputRichBlockPhoto(photo=InputMediaPhoto(media=photos[0])))
        else:
            blocks.append(
                InputRichBlockCollage(
                    blocks=[InputRichBlockPhoto(photo=InputMediaPhoto(media=fid)) for fid in photos]
                )
            )

    blocks.append(InputRichBlockSectionHeading(text=f"🏠 Моя витрина (фото: {len(photos)}/{MAX_USER_PHOTOS})", size=2))

    if not item_ids:
        empty_text = (
            "На витрине пока нет предметов из магазина Гленна."
            if stall_items
            else "На витрине пока нет предметов."
        )
        blocks.append(InputRichBlockParagraph(text=empty_text))
    else:
        sorted_ids = sorted(item_ids, key=lambda iid: get_item_name(iid, lang))
        table_rows = [
            [RichBlockTableCell(align="left", valign="middle", text="Предмет", is_header=True)]
        ]
        for iid in sorted_ids:
            table_rows.append(
                [
                    RichBlockTableCell(
                        align="left",
                        valign="middle",
                        text=RichTextButton(
                            button=RichMessageButton(
                                text=get_item_name(iid, lang),
                                callback_data=f"my_item:{iid}",
                            )
                        ),
                    )
                ]
            )
        blocks.append(InputRichBlockTable(cells=table_rows, is_bordered=True, is_striped=True))

    if stall_items:
        blocks.append(InputRichBlockSectionHeading(text="🛒 Прилавок", size=2))
        stall_rows = [
            [
                RichBlockTableCell(align="left", valign="middle", text="Товар (нажмите, чтобы снять)", is_header=True),
                RichBlockTableCell(align="right", valign="middle", text="Кол-во × Цена", is_header=True),
            ]
        ]
        for idx, entry in enumerate(stall_items[:15]):
            stall_rows.append(
                [
                    RichBlockTableCell(
                        align="left",
                        valign="middle",
                        text=RichTextButton(
                            button=RichMessageButton(
                                text=entry.get("name", "-"),
                                callback_data=f"my_stall_rm:{idx}",
                            )
                        ),
                    ),
                    RichBlockTableCell(
                        align="right",
                        valign="middle",
                        text=f"{entry.get('count', 1)} × {entry.get('price', 0)}",
                    ),
                ]
            )
        blocks.append(InputRichBlockTable(cells=stall_rows, is_bordered=True, is_striped=True))

    return InputRichMessage(blocks=blocks), my_showcase_kb(bool(photos or item_ids or stall_items))


@router.message(F.text == "🏠 Моя витрина")
@router.message(Command("add"))
async def menu_my_showcase(message: Message, state: FSMContext, bot: Bot) -> None:
    if not has_profile(message.from_user.id):
        await message.answer("Сначала настройте профиль через /start.")
        return
    await state.clear()
    rich_msg, kb = _build_my_showcase_message(message.from_user.id)
    try:
        await bot(SendRichMessage(chat_id=message.chat.id, rich_message=rich_msg, reply_markup=kb))
    except TelegramBadRequest as e:
        if "PHOTO" in str(e).upper():
            uid_key = str(message.from_user.id)
            server = users_db[uid_key].get("server", "eu")
            shop = get_server_db(server).get(uid_key)
            if shop and shop.get("photos"):
                shop["photos"].clear()
                storage.bump_cache_version()
            rich_msg, kb = _build_my_showcase_message(message.from_user.id)
            await bot(SendRichMessage(chat_id=message.chat.id, rich_message=rich_msg, reply_markup=kb))
            await message.answer("Старые фото витрины были сброшены (они принадлежали другому боту). Загрузите их заново.")
        else:
            raise


@router.callback_query(F.data == "my_showcase_back")
async def cb_my_showcase_back(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    rich_msg, kb = _build_my_showcase_message(callback.from_user.id)
    if callback.message:
        try:
            await bot(
                EditMessageText(
                    chat_id=callback.message.chat.id,
                    message_id=callback.message.message_id,
                    rich_message=rich_msg,
                    reply_markup=kb,
                )
            )
        except TelegramBadRequest:
            pass
    await callback.answer()


@router.callback_query(F.data == "my_add_photo")
async def cb_my_add_photo(callback: CallbackQuery, state: FSMContext) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    uid_key = str(callback.from_user.id)
    server = users_db[uid_key].get("server", "eu")
    count = len(get_server_db(server).get(uid_key, {}).get("photos", []))
    await state.set_state(MyShowcaseStates.waiting_photo)
    await callback.answer()
    if callback.message:
        text = (
            f"Отправьте фотографию(и) для вашей витрины (сейчас загружено: {count}/{MAX_USER_PHOTOS} фото).\n"
            "Когда закончите, нажмите «Отмена»."
        )
        try:
            await callback.message.edit_text(text, reply_markup=cancel_kb())
        except TelegramBadRequest:
            await callback.message.answer(text, reply_markup=cancel_kb())


@router.callback_query(F.data.startswith("my_item:"))
async def cb_my_item_details(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    item_id = callback.data.split(":", 1)[1]
    info = ITEMS_DB.get(item_id)
    if not info:
        await callback.answer("Предмет не найден.", show_alert=True)
        return

    lang = users_db[str(callback.from_user.id)].get("lang", "ru")
    item_name = get_item_name(item_id, lang)
    price = get_item_price(item_id)
    cat_label = CATEGORY_LABELS.get(info.get("category", "предметы"), "")

    blocks = [
        InputRichBlockSectionHeading(text=item_name, size=2),
        InputRichBlockParagraph(text=f"Категория: {cat_label}"),
    ]
    if price > 0:
        blocks.append(InputRichBlockParagraph(text=f"Цена: {price}"))

    if callback.message:
        try:
            await bot(
                EditMessageText(
                    chat_id=callback.message.chat.id,
                    message_id=callback.message.message_id,
                    rich_message=InputRichMessage(blocks=blocks),
                    reply_markup=my_item_details_kb(item_id),
                )
            )
        except TelegramBadRequest:
            pass
    await callback.answer()


@router.callback_query(F.data.startswith("my_rm_item:"))
async def cb_my_remove_item(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    item_id = callback.data.split(":", 1)[1]
    uid_key = str(callback.from_user.id)
    server = users_db[uid_key].get("server", "eu")
    removed = remove_item_from_showcase(server, uid_key, item_id)

    rich_msg, kb = _build_my_showcase_message(callback.from_user.id)
    if callback.message:
        try:
            await bot(
                EditMessageText(
                    chat_id=callback.message.chat.id,
                    message_id=callback.message.message_id,
                    rich_message=rich_msg,
                    reply_markup=kb,
                )
            )
        except TelegramBadRequest:
            pass
    await callback.answer("Предмет снят с витрины." if removed else "Предмет уже отсутствует.")


@router.callback_query(F.data.startswith("my_stall_rm:"))
async def cb_my_remove_stall(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    try:
        idx = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer("Некорректные данные.")
        return

    uid_key = str(callback.from_user.id)
    server = users_db[uid_key].get("server", "eu")
    stall_list = get_server_db(server).get(uid_key, {}).get("stall", [])
    removed = False
    if 0 <= idx < len(stall_list):
        sname = stall_list[idx].get("name", "")
        removed = remove_stall_item_from_showcase(server, uid_key, sname)

    rich_msg, kb = _build_my_showcase_message(callback.from_user.id)
    if callback.message:
        try:
            await bot(
                EditMessageText(
                    chat_id=callback.message.chat.id,
                    message_id=callback.message.message_id,
                    rich_message=rich_msg,
                    reply_markup=kb,
                )
            )
        except TelegramBadRequest:
            pass
    await callback.answer("Товар снят с прилавка." if removed else "Товар уже отсутствует.")


@router.callback_query(F.data == "my_add_item")
async def cb_my_add_item(callback: CallbackQuery) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    await callback.answer()
    if callback.message:
        await callback.message.answer(
            "Выберите способ добавления на витрину.\n"
            "Со скриншота можно считать магазин Гленна или ваш прилавок, либо просто загрузить картинку:",
            reply_markup=add_item_mode_kb(),
        )


@router.callback_query(F.data == "my_add_item_manual")
async def cb_my_add_item_manual(callback: CallbackQuery, state: FSMContext) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    await state.set_state(MyShowcaseStates.waiting_item_query)
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            "Введите название предмета (или его часть) для добавления на витрину:",
            reply_markup=cancel_kb(),
        )


@router.callback_query(F.data == "my_add_item_scan")
async def cb_my_add_item_scan(callback: CallbackQuery, state: FSMContext) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    await state.set_state(MyShowcaseStates.waiting_scan_photo)
    await callback.answer()
    if callback.message:
        await callback.message.edit_text(
            "Отправьте скриншот магазина Гленна или прилавка, на котором чётко видны названия товаров — "
            "бот автоматически распознает их и добавит на вашу витрину.",
            reply_markup=cancel_kb(),
        )


@router.message(MyShowcaseStates.waiting_scan_photo, F.photo)
async def handle_scan_photo(message: Message, state: FSMContext) -> None:
    await state.clear()
    if not can_user_enqueue(message.from_user.id):
        await message.answer("Превышен лимит скриншотов в очереди. Дождитесь обработки текущих.")
        return

    photo = message.photo[-1]
    if photo.file_size and photo.file_size > MAX_PHOTO_BYTES:
        await message.answer("Файл слишком большой (максимум 10 МБ).")
        return

    username = f"@{message.from_user.username}" if message.from_user.username else message.from_user.full_name
    enqueued = enqueue_image_task(
        ImageTask(
            user_id=message.from_user.id,
            chat_id=message.chat.id,
            username=username,
            file_id=photo.file_id,
            save_photo=True,
        )
    )
    if not enqueued:
        await message.answer("Очередь переполнена, попробуйте чуть позже.")
        return

    await message.answer("Скриншот принят в обработку, ожидайте...")


@router.message(MyShowcaseStates.waiting_scan_photo)
async def handle_scan_not_photo(message: Message) -> None:
    await message.answer("Пожалуйста, отправьте скриншот (фотографию).", reply_markup=cancel_kb())


@router.message(MyShowcaseStates.waiting_item_query)
async def process_my_item_search(message: Message, state: FSMContext, bot: Bot) -> None:
    if not message.text:
        await message.answer("Пожалуйста, введите название предмета текстом.", reply_markup=cancel_kb())
        return
    raw_query = message.text.strip()
    query = normalize_text(raw_query)
    if len(query) < 2:
        await message.answer("Введите минимум 2 символа для поиска.", reply_markup=cancel_kb())
        return
    await state.clear()

    uid_key = str(message.from_user.id)
    user = users_db[uid_key]
    server = user.get("server", "eu")
    lang = user.get("lang", "ru")
    existing_items = set(get_server_db(server).get(uid_key, {}).get("items", []))

    matched = []
    for item_id, info in ITEMS_DB.items():
        if query in info.get("ru", "") or query in info.get("en", ""):
            matched.append((item_id, get_item_name(item_id, lang)))
    matched.sort(key=lambda x: x[1])

    if not matched:
        await message.answer(f"Ничего не найдено по запросу «{raw_query[:64]}».")
        return

    table_rows = [
        [RichBlockTableCell(align="left", valign="middle", text="Нажмите, чтобы добавить", is_header=True)]
    ]
    for item_id, item_name in matched[:15]:
        label = f"✅ {item_name}" if item_id in existing_items else item_name
        table_rows.append(
            [
                RichBlockTableCell(
                    align="left",
                    valign="middle",
                    text=RichTextButton(
                        button=RichMessageButton(
                            text=label,
                            callback_data=f"my_pick_add:{item_id}",
                        )
                    ),
                )
            ]
        )

    blocks = [
        InputRichBlockSectionHeading(text=f"➕ Добавить предмет: «{raw_query[:40]}»", size=2),
        InputRichBlockParagraph(text=f"Найдено: {len(matched)}"),
        InputRichBlockTable(cells=table_rows, is_bordered=True, is_striped=True),
    ]
    await bot(SendRichMessage(chat_id=message.chat.id, rich_message=InputRichMessage(blocks=blocks)))


@router.callback_query(F.data.startswith("my_pick_add:"))
async def cb_my_pick_add(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    item_id = callback.data.split(":", 1)[1]
    if item_id not in ITEMS_DB:
        await callback.answer("Предмет не найден.", show_alert=True)
        return

    uid_key = str(callback.from_user.id)
    user_info = users_db[uid_key]
    server = user_info.get("server", "eu")
    lang = user_info.get("lang", "ru")
    item_name = get_item_name(item_id, lang)

    existing_items = get_server_db(server).get(uid_key, {}).get("items", [])
    if item_id in existing_items:
        await callback.answer(f"«{item_name}» уже есть на вашей витрине.", show_alert=True)
        return

    add_items_to_server_db(server, uid_key, [item_id])
    spawn_bg(notify_subscribers(bot, server, callback.from_user.id, user_info, [item_id]))
    await callback.answer(f"«{item_name}» добавлен на вашу витрину!", show_alert=True)


@router.message(MyShowcaseStates.waiting_photo, F.photo)
async def handle_photo(message: Message, state: FSMContext) -> None:
    if not has_profile(message.from_user.id):
        await state.clear()
        await message.answer("Сначала настройте профиль через /start.")
        return

    uid_key = str(message.from_user.id)
    server = users_db[uid_key].get("server", "eu")
    shop = get_server_db(server).setdefault(uid_key, {"photos": [], "items": []})
    if len(shop["photos"]) >= MAX_USER_PHOTOS:
        await state.clear()
        await message.answer(
            f"Достигнут лимит: максимум {MAX_USER_PHOTOS} фото на человека.",
            reply_markup=my_showcase_kb(True),
        )
        return

    photo = message.photo[-1]
    if photo.file_size and photo.file_size > MAX_PHOTO_BYTES:
        await message.answer("Файл слишком большой (максимум 10 МБ).", reply_markup=cancel_kb())
        return

    if photo.file_id not in shop["photos"]:
        shop["photos"].append(photo.file_id)
        storage.bump_cache_version()
    touch_user_showcase(message.from_user.id)

    await message.answer(
        f"Фотография добавлена на вашу витрину ({len(shop['photos'])}/{MAX_USER_PHOTOS} фото).",
        reply_markup=cancel_kb(),
    )


@router.message(MyShowcaseStates.waiting_photo)
async def handle_not_photo(message: Message) -> None:
    await message.answer("Пожалуйста, отправьте фотографию или нажмите «Отмена».", reply_markup=cancel_kb())
