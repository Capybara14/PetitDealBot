import html

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from config import CATEGORIES, CATEGORY_LABELS, ITEMS_BY_CATEGORY
from keyboards.inline import cancel_kb, catalog_kb, search_prompt_kb
from keyboards.reply import main_menu_kb
from services.storage import get_server_db, has_profile, users_db

router = Router()
MAX_MESSAGE_LEN = 3800
CATALOG_PAGE_SIZE = 15


class SearchStates(StatesGroup):
    waiting_query = State()


def _render_catalog(server: str, category: str, page: int) -> tuple[str, InlineKeyboardMarkup]:
    if category not in CATEGORIES:
        category = CATEGORIES[0]

    db = get_server_db(server)
    item_counts: dict[str, int] = {}
    for owner_id, shop in db.items():
        if users_db.get(owner_id, {}).get("is_banned"):
            continue
        for item in set(shop.get("items", [])):
            item_counts[item] = item_counts.get(item, 0) + 1

    cat_set = ITEMS_BY_CATEGORY[category]
    available_items = sorted(item_counts.keys() & cat_set)
    total_pages = max(1, (len(available_items) + CATALOG_PAGE_SIZE - 1) // CATALOG_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    page_items = available_items[page * CATALOG_PAGE_SIZE : (page + 1) * CATALOG_PAGE_SIZE]

    header = (
        f"📋 <b>Доступные предметы: {CATEGORY_LABELS[category]}</b> · Сервер <b>{server.upper()}</b>\n"
        f"<blockquote>В базе категории: <b>{len(cat_set)}</b> · "
        f"В витринах сейчас: <b>{len(available_items)}</b></blockquote>\n"
    )

    if not page_items:
        body = "<i>В витринах этой категории сейчас нет предметов.</i>"
    else:
        col_w = 24
        rows = [
            f"{'Предмет':<{col_w}} | {'Витр.':>5}",
            f"{'─' * col_w}─┼─{'─' * 5}",
        ]
        for item in page_items:
            cnt = item_counts[item]
            short_name = item if len(item) <= col_w else item[: col_w - 1] + "…"
            padded = f"{short_name:<{col_w}}"
            rows.append(f"{html.escape(padded, quote=False)} | {cnt:>5}")
        body = "<pre>" + "\n".join(rows) + "</pre>"

    return header + body, catalog_kb(category, page, total_pages)


@router.message(F.text == "📋 Каталог предметов")
@router.message(Command("catalog"))
async def menu_catalog(message: Message) -> None:
    if not has_profile(message.from_user.id):
        await message.answer("Сначала настройте профиль через /start.")
        return
    server = users_db[str(message.from_user.id)].get("server", "eu")
    text, kb = _render_catalog(server, CATEGORIES[0], 0)
    await message.answer(text, parse_mode="HTML", reply_markup=kb)


@router.callback_query(F.data.startswith("catalog:"))
async def cb_catalog(callback: CallbackQuery) -> None:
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

    server = users_db[str(callback.from_user.id)].get("server", "eu")
    text, kb = _render_catalog(server, parts[1], page)
    if callback.message:
        try:
            await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
        except TelegramBadRequest:
            pass
    await callback.answer()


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
async def menu_search(message: Message, state: FSMContext) -> None:
    if not has_profile(message.from_user.id):
        await message.answer("Сначала настройте профиль через /start.")
        return
    await state.set_state(SearchStates.waiting_query)
    await message.answer(
        "Введите название предмета (или его часть) для поиска:",
        reply_markup=search_prompt_kb(),
    )


@router.message(SearchStates.waiting_query)
async def process_search_query(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("Пожалуйста, введите название предмета текстом.", reply_markup=cancel_kb())
        return

    raw_query = message.text.strip()
    query = raw_query.lower().replace("ё", "е")
    if len(query) < 2:
        await message.answer("Введите минимум 2 символа для поиска.", reply_markup=cancel_kb())
        return
    await state.clear()

    user = users_db.get(str(message.from_user.id), {})
    server = user.get("server", "eu")
    db = get_server_db(server)

    header = f"Результаты поиска на сервере {server.upper()}:\n\n"
    results = []
    current_len = len(header)
    truncated = False

    for owner_id, shop in db.items():
        owner = users_db.get(owner_id, {})
        if owner.get("is_banned"):
            continue

        matched = [
            item for item in shop.get("items", [])
            if query in item.lower().replace("ё", "е")
        ]
        if not matched:
            continue

        entry = (
            f"• Код планеты: {owner.get('planet_code', '-')} | "
            f"UID: {owner.get('uid', '-')} | "
            f"Режим: {owner.get('open_mode', '-')}\n"
            f"  Предметы: {', '.join(matched)}"
        )
        if current_len + len(entry) + 2 > MAX_MESSAGE_LEN:
            truncated = True
            break
        results.append(entry)
        current_len += len(entry) + 2

    if results:
        text = header + "\n\n".join(results)
        if truncated:
            text += "\n\n...показана часть результатов, уточните запрос."
    else:
        text = f"На сервере {server.upper()} ничего не найдено по запросу «{raw_query[:64]}»."

    await message.answer(text, reply_markup=main_menu_kb())
