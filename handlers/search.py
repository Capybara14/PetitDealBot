from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.methods import EditMessageText, SendRichMessage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    InputRichBlockParagraph,
    InputRichBlockSectionHeading,
    InputRichBlockTable,
    InputRichMessage,
    Message,
    RichBlockTableCell,
    RichMessageButton,
    RichTextButton,
    RichTextCode,
)

from config import (
    CATEGORIES,
    CATEGORY_LABELS,
    ITEMS_BY_CATEGORY,
    ITEMS_DB,
    get_item_name,
    get_item_price,
    normalize_text,
)
from handlers.stall import get_stall_items, stall_key
from keyboards.inline import back_to_catalog_kb, cancel_kb, catalog_kb
from keyboards.reply import main_menu_kb
import services.storage as storage
from services.storage import (
    can_browse_showcases,
    get_server_items_db,
    has_profile,
    is_subscribed,
    toggle_subscription,
    users_db,
)

router = Router()
CATALOG_PAGE_SIZE = 8
_catalog_cache: dict[tuple[str, str, str], tuple[tuple[int, int], list[tuple[str, str, list[str]]]]] = {}


class SearchStates(StatesGroup):
    waiting_query = State()


def _get_category_items(server: str, category: str, lang: str) -> list[tuple[str, str, list[str]]]:
    """Возвращает все предметы категории: сначала с витринами (по алфавиту), затем остальные (по алфавиту)."""
    cache_key = (server, category, lang)
    version = (storage.cache_version, len(ITEMS_DB))
    cached = _catalog_cache.get(cache_key)
    if cached and cached[0] == version:
        return cached[1]

    items_db = get_server_items_db(server)
    cat_set = ITEMS_BY_CATEGORY[category]
    result = []
    for item_id in cat_set:
        active_owners = [
            uid for uid in items_db.get(item_id, [])
            if not users_db.get(uid, {}).get("is_banned")
        ]
        result.append((item_id, get_item_name(item_id, lang), active_owners))
    result.sort(key=lambda x: (0 if x[2] else 1, x[1]))
    _catalog_cache[cache_key] = (version, result)
    return result


def _render_catalog(server: str, category: str, page: int, lang: str) -> tuple[InputRichMessage, InlineKeyboardMarkup]:
    if category not in CATEGORIES:
        category = CATEGORIES[0]

    cat_set = ITEMS_BY_CATEGORY[category]
    all_items = _get_category_items(server, category, lang)
    in_stock_count = sum(1 for _, _, owners in all_items if owners)
    total_pages = max(1, (len(all_items) + CATALOG_PAGE_SIZE - 1) // CATALOG_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    page_entries = all_items[page * CATALOG_PAGE_SIZE : (page + 1) * CATALOG_PAGE_SIZE]

    blocks = [
        InputRichBlockSectionHeading(text=f"📋 {CATEGORY_LABELS[category]}", size=2),
        InputRichBlockParagraph(text=f"В базе: {len(cat_set)} · В витринах сейчас: {in_stock_count}"),
    ]

    if not page_entries:
        blocks.append(InputRichBlockParagraph(text="В этой категории пока нет предметов."))
    else:
        table_rows = [
            [
                RichBlockTableCell(align="left", valign="middle", text="Предмет", is_header=True),
            ]
        ]
        for item_id, item_name, owners in page_entries:
            label = f"✅ {item_name}" if owners else item_name
            table_rows.append(
                [
                    RichBlockTableCell(
                        align="left",
                        valign="middle",
                        text=RichTextButton(
                            button=RichMessageButton(
                                text=label,
                                callback_data=f"pick_item:{category}:{page}:{item_id}",
                            )
                        ),
                    ),
                ]
            )
        blocks.append(
            InputRichBlockTable(cells=table_rows, is_bordered=True, is_striped=True)
        )

    return InputRichMessage(blocks=blocks), catalog_kb(category, page, total_pages)


@router.message(F.text == "📋 Каталог")
@router.message(Command("catalog"))
async def menu_catalog(message: Message, state: FSMContext, bot: Bot) -> None:
    if not has_profile(message.from_user.id):
        await message.answer("Сначала настройте профиль через /start.")
        return
    if not can_browse_showcases(message.from_user.id):
        await message.answer(
            "Чтобы просматривать каталог и витрины, нужно выкладывать свою витрину хотя бы раз в 3 дня.\n"
            "Откройте «🏠 Моя витрина» и добавьте фото или предметы."
        )
        return
    await state.clear()
    user = users_db[str(message.from_user.id)]
    rich_msg, kb = _render_catalog(user.get("server", "eu"), CATEGORIES[0], 0, user.get("lang", "ru"))
    await bot(SendRichMessage(chat_id=message.chat.id, rich_message=rich_msg, reply_markup=kb))


@router.callback_query(F.data.startswith("catalog:"))
async def cb_catalog(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    parts = callback.data.split(":")
    if len(parts) != 3 or parts[1] not in CATEGORIES:
        await callback.answer("Некорректная категория.")
        return
    try:
        page = int(parts[2])
    except ValueError:
        await callback.answer("Некорректная страница.")
        return

    user = users_db[str(callback.from_user.id)]
    rich_msg, kb = _render_catalog(user.get("server", "eu"), parts[1], page, user.get("lang", "ru"))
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


def _render_item_details(
    server: str,
    category: str,
    page: int,
    item_id: str,
    user_id: int,
    lang: str,
) -> tuple[InputRichMessage, InlineKeyboardMarkup]:
    owner_ids = [
        uid for uid in get_server_items_db(server).get(item_id, [])
        if not users_db.get(uid, {}).get("is_banned")
    ]
    item_name = get_item_name(item_id, lang)
    price = get_item_price(item_id)
    blocks = [InputRichBlockSectionHeading(text=item_name, size=2)]
    if price > 0:
        blocks.append(InputRichBlockParagraph(text=f"Цена: {price}"))

    if not owner_ids:
        blocks.append(InputRichBlockParagraph(text="Сейчас этого предмета нет ни в одной витрине."))
    else:
        for owner_id in owner_ids:
            owner = users_db.get(owner_id, {})
            blocks.append(
                InputRichBlockParagraph(
                    text=[
                        "• Звёздный код: ",
                        RichTextCode(text=str(owner.get("planet_code", "-"))),
                        " | UID: ",
                        RichTextCode(text=str(owner.get("uid", "-"))),
                        " ",
                        RichTextButton(
                            button=RichMessageButton(
                                text="Нет",
                                callback_data=f"fake_item:{server}:{item_id}:{owner_id}",
                                style="danger",
                            )
                        ),
                    ]
                )
            )

    subscribed = is_subscribed(server, item_id, user_id)
    return InputRichMessage(blocks=blocks), back_to_catalog_kb(category, page, item_id, subscribed)


@router.callback_query(F.data.startswith("pick_item:"))
async def cb_pick_item(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    parts = callback.data.split(":", 3)
    if len(parts) != 4 or parts[1] not in CATEGORIES:
        await callback.answer("Некорректный предмет.")
        return
    try:
        page = int(parts[2])
    except ValueError:
        await callback.answer("Некорректные данные.")
        return

    category, item_id = parts[1], parts[3]
    if item_id not in ITEMS_DB:
        await callback.answer("Предмет не найден.")
        return

    user = users_db[str(callback.from_user.id)]
    rich_msg, kb = _render_item_details(
        user.get("server", "eu"), category, page, item_id, callback.from_user.id, user.get("lang", "ru")
    )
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


@router.callback_query(F.data.startswith("notify_item:"))
async def cb_notify_item(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    parts = callback.data.split(":", 3)
    if len(parts) != 4 or parts[1] not in CATEGORIES:
        await callback.answer("Некорректный предмет.")
        return
    try:
        page = int(parts[2])
    except ValueError:
        await callback.answer("Некорректные данные.")
        return

    category, item_id = parts[1], parts[3]
    if item_id not in ITEMS_DB:
        await callback.answer("Предмет не найден.")
        return

    user = users_db[str(callback.from_user.id)]
    server = user.get("server", "eu")
    lang = user.get("lang", "ru")
    now_sub = toggle_subscription(server, item_id, callback.from_user.id)

    rich_msg, kb = _render_item_details(server, category, page, item_id, callback.from_user.id, lang)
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
    await callback.answer(
        "Вы подписались на уведомление о появлении этого товара."
        if now_sub
        else "Уведомление отключено.",
        show_alert=True,
    )


@router.callback_query(F.data == "start_search")
async def cb_start_search(callback: CallbackQuery, state: FSMContext) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    await state.set_state(SearchStates.waiting_query)
    if callback.message:
        await callback.message.answer(
            "Введите название предмета (или его часть) для поиска:",
            reply_markup=cancel_kb(),
        )
    await callback.answer()


@router.message(F.text == "🔍 Поиск предмета")
@router.message(Command("search"))
async def menu_search(message: Message, state: FSMContext, bot: Bot) -> None:
    if not has_profile(message.from_user.id):
        await message.answer("Сначала настройте профиль через /start.")
        return
    await state.clear()
    user = users_db[str(message.from_user.id)]
    rich_msg, kb = _render_catalog(user.get("server", "eu"), CATEGORIES[0], 0, user.get("lang", "ru"))
    await bot(SendRichMessage(chat_id=message.chat.id, rich_message=rich_msg, reply_markup=kb))


@router.message(SearchStates.waiting_query)
async def process_search_query(message: Message, state: FSMContext, bot: Bot) -> None:
    if not message.text:
        await message.answer("Пожалуйста, введите название предмета текстом.", reply_markup=cancel_kb())
        return

    raw_query = message.text.strip()
    query = normalize_text(raw_query)
    if len(query) < 2:
        await message.answer("Введите минимум 2 символа для поиска.", reply_markup=cancel_kb())
        return
    await state.clear()

    user = users_db.get(str(message.from_user.id), {})
    server = user.get("server", "eu")
    lang = user.get("lang", "ru")
    items_db = get_server_items_db(server)

    matched_items = []
    for item_id, info in ITEMS_DB.items():
        if query not in info.get("ru", "") and query not in info.get("en", ""):
            continue
        active_owners = [
            uid for uid in items_db.get(item_id, [])
            if not users_db.get(uid, {}).get("is_banned")
        ]
        matched_items.append((item_id, get_item_name(item_id, lang), info.get("category", CATEGORIES[0]), active_owners))

    all_stall = get_stall_items(server)
    matched_stall = [sname for sname, _ in all_stall if query in sname]

    if not matched_items and not matched_stall:
        await message.answer(
            f"Ничего не найдено по запросу «{raw_query[:64]}».",
            reply_markup=main_menu_kb(),
        )
        return

    matched_items.sort(key=lambda x: (0 if x[3] else 1, x[1]))

    table_rows = [
        [RichBlockTableCell(align="left", valign="middle", text="Предмет", is_header=True)]
    ]
    for item_id, item_name, cat, owners in matched_items[:12]:
        label = f"✅ {item_name}" if owners else item_name
        table_rows.append(
            [
                RichBlockTableCell(
                    align="left",
                    valign="middle",
                    text=RichTextButton(
                        button=RichMessageButton(
                            text=label,
                            callback_data=f"pick_item:{cat}:0:{item_id}",
                        )
                    ),
                )
            ]
        )
    for sname in matched_stall[:8]:
        skey = stall_key(sname)
        table_rows.append(
            [
                RichBlockTableCell(
                    align="left",
                    valign="middle",
                    text=RichTextButton(
                        button=RichMessageButton(
                            text=f"🛒 {sname}",
                            callback_data=f"pick_stall:0:{skey}",
                        )
                    ),
                )
            ]
        )

    total_found = len(matched_items) + len(matched_stall)
    blocks = [
        InputRichBlockSectionHeading(text=f"🔍 Поиск: «{raw_query[:40]}»", size=2),
        InputRichBlockParagraph(text=f"Найдено предметов: {total_found}"),
        InputRichBlockTable(cells=table_rows, is_bordered=True, is_striped=True),
    ]
    await bot(SendRichMessage(chat_id=message.chat.id, rich_message=InputRichMessage(blocks=blocks)))
