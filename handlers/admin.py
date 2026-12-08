from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from config import (
    ADMIN_IDS,
    CATEGORIES,
    CATEGORY_LABELS,
    CLEAN_NAME_TO_ITEM_ID,
    ITEMS_DB,
    NAME_TO_ITEM_ID,
    add_item,
    get_item_name,
    normalize_text,
    strip_quotes,
)
from handlers.stall import resolve_stall_name
from keyboards.inline import cancel_kb, item_category_kb
from services.storage import (
    bump_cache_version,
    delete_item_from_db,
    dump_all_async,
    remove_item_from_showcase,
    remove_stall_item_from_showcase,
    remove_user_showcase,
    users_db,
)

router = Router()
MAX_ITEM_LEN = 100


class AdminAddItemStates(StatesGroup):
    waiting_category = State()
    waiting_name = State()


class AdminRemoveItemStates(StatesGroup):
    waiting_name = State()


def _parse_user_id(raw_arg: str | None) -> str | None:
    if not raw_arg or not raw_arg.strip():
        return None
    arg = raw_arg.strip().split()[0]
    return arg if arg.isdigit() else None


@router.message(Command("ban"))
async def cmd_ban(message: Message, command: CommandObject) -> None:
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await message.answer("У вас нет прав для этой команды.")
        return

    target_id = _parse_user_id(command.args)
    if not target_id:
        await message.answer("Использование: /ban <user_id>")
        return

    if int(target_id) in ADMIN_IDS:
        await message.answer("Нельзя заблокировать администратора.")
        return

    user_entry = users_db.setdefault(target_id, {})
    if user_entry.get("is_banned"):
        await message.answer(f"Пользователь {target_id} уже заблокирован.")
        return

    user_entry["is_banned"] = True
    remove_user_showcase("eu", target_id)
    remove_user_showcase("asia", target_id)
    bump_cache_version()
    await dump_all_async()
    await message.answer(f"Пользователь {target_id} заблокирован.")


@router.callback_query(F.data.startswith("adm_del_item:"))
async def cb_admin_delete_item(callback: CallbackQuery) -> None:
    if not callback.from_user or callback.from_user.id not in ADMIN_IDS:
        await callback.answer("У вас нет прав.", show_alert=True)
        return
    parts = callback.data.split(":", 3)
    if len(parts) != 4:
        await callback.answer("Некорректные данные.", show_alert=True)
        return
    server, item_id, owner_id = parts[1], parts[2], parts[3]
    removed = remove_item_from_showcase(server, owner_id, item_id)
    item_name = get_item_name(item_id, "ru")
    if removed:
        await callback.answer(f"Товар «{item_name}» удалён из витрины {owner_id}.", show_alert=True)
    else:
        await callback.answer("Этот товар уже отсутствует в витрине.", show_alert=True)


@router.callback_query(F.data.startswith("adm_del_stall:"))
async def cb_admin_delete_stall(callback: CallbackQuery) -> None:
    if not callback.from_user or callback.from_user.id not in ADMIN_IDS:
        await callback.answer("У вас нет прав.", show_alert=True)
        return
    parts = callback.data.split(":", 3)
    if len(parts) != 4:
        await callback.answer("Некорректные данные.", show_alert=True)
        return
    server, skey, owner_id = parts[1], parts[2], parts[3]
    sname = resolve_stall_name(server, skey)
    removed = bool(sname and remove_stall_item_from_showcase(server, owner_id, sname))
    if removed:
        await callback.answer(f"Товар «{sname}» снят с прилавка {owner_id}.", show_alert=True)
    else:
        await callback.answer("Этот товар уже отсутствует на прилавке.", show_alert=True)


@router.message(Command("del_shop_item"))
async def cmd_admin_delete_shop_item(message: Message, command: CommandObject) -> None:
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await message.answer("У вас нет прав для этой команды.")
        return
    args = (command.args or "").split()
    if len(args) != 2 or not args[0].isdigit():
        await message.answer("Использование: /del_shop_item <user_id> <item_id>")
        return
    owner_id, item_id = args[0], args[1]
    server = users_db.get(owner_id, {}).get("server", "eu")
    removed = remove_item_from_showcase(server, owner_id, item_id)
    item_name = get_item_name(item_id, "ru")
    if removed:
        await message.answer(f"Товар «{item_name}» (ID: {item_id}) удалён из витрины пользователя {owner_id}.")
    else:
        await message.answer(f"У пользователя {owner_id} в витрине нет товара с ID {item_id}.")


@router.callback_query(F.data.startswith("adm_del_shop:"))
async def cb_admin_delete_shop(callback: CallbackQuery) -> None:
    if not callback.from_user or callback.from_user.id not in ADMIN_IDS:
        await callback.answer("У вас нет прав.", show_alert=True)
        return
    parts = callback.data.split(":", 2)
    if len(parts) != 3:
        await callback.answer("Некорректные данные.", show_alert=True)
        return
    server, owner_id = parts[1], parts[2]
    removed = remove_user_showcase(server, owner_id)
    if removed:
        bump_cache_version()
        await callback.answer(f"Вся витрина пользователя {owner_id} удалена.", show_alert=True)
    else:
        await callback.answer("Витрина уже пуста.", show_alert=True)


@router.message(Command("del_shop"))
async def cmd_admin_delete_shop(message: Message, command: CommandObject) -> None:
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await message.answer("У вас нет прав для этой команды.")
        return
    owner_id = _parse_user_id(command.args)
    if not owner_id:
        await message.answer("Использование: /del_shop <user_id>")
        return
    server = users_db.get(owner_id, {}).get("server", "eu")
    removed = remove_user_showcase(server, owner_id)
    if removed:
        bump_cache_version()
        await message.answer(f"Вся витрина пользователя {owner_id} удалена.")
    else:
        await message.answer(f"У пользователя {owner_id} нет активной витрины.")


@router.message(Command("unban"))
async def cmd_unban(message: Message, command: CommandObject) -> None:
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await message.answer("У вас нет прав для этой команды.")
        return

    target_id = _parse_user_id(command.args)
    if not target_id:
        await message.answer("Использование: /unban <user_id>")
        return

    user_entry = users_db.get(target_id)
    if not user_entry or not user_entry.get("is_banned"):
        await message.answer(f"Пользователь {target_id} не заблокирован.")
        return

    if "server" in user_entry:
        user_entry.pop("is_banned", None)
    else:
        users_db.pop(target_id, None)
    bump_cache_version()
    await dump_all_async()
    await message.answer(f"Пользователь {target_id} разблокирован.")


@router.message(Command("db_add"))
async def cmd_db_add(message: Message, state: FSMContext) -> None:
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
        await callback.message.answer(
            "Отправляйте новые предметы в формате:\n"
            "<code>русское название | english name | цена</code>\n"
            "(можно несколько с новой строки; без цены — 0).\n"
            "Когда закончите, нажмите «Отмена».",
            parse_mode="HTML",
            reply_markup=cancel_kb(),
        )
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
    data = await state.get_data()
    category = data.get("category")
    if category not in CATEGORIES:
        await state.clear()
        await message.answer("Категория не выбрана, начните заново через /db_add.")
        return

    lines = [line.strip() for line in message.text.splitlines() if line.strip()]
    if not lines:
        await message.answer("Название не может быть пустым.", reply_markup=cancel_kb())
        return

    added, skipped, too_long = [], [], []
    for raw_line in lines:
        parts_line = [p.strip() for p in raw_line.split("|")]
        ru_raw = parts_line[0]
        en_raw = parts_line[1] if len(parts_line) > 1 and parts_line[1] else ru_raw
        price = 0
        if len(parts_line) > 2 and parts_line[2].isdigit():
            price = int(parts_line[2])
        ru = normalize_text(ru_raw)
        en = normalize_text(en_raw) or ru
        if not ru:
            continue
        if len(ru) > MAX_ITEM_LEN or len(en) > MAX_ITEM_LEN:
            too_long.append(ru)
        elif ru in NAME_TO_ITEM_ID or en in NAME_TO_ITEM_ID:
            skipped.append(f"{ru} | {en}")
        else:
            item_id = add_item(category, ru, en, price)
            added.append(f"[{item_id}] {ru} | {en} ({price})")

    parts = []
    if added:
        parts.append(f"Добавлено в {CATEGORY_LABELS[category]}:\n• " + "\n• ".join(added))
    if skipped:
        parts.append("Уже есть в базе:\n• " + "\n• ".join(skipped))
    if too_long:
        parts.append(f"Слишком длинные (макс. {MAX_ITEM_LEN} симв.):\n• " + "\n• ".join(too_long))

    await message.answer("\n\n".join(parts), reply_markup=cancel_kb())


def _find_item_id(raw_line: str) -> str | None:
    if raw_line.isdigit() and raw_line in ITEMS_DB:
        return raw_line
    candidates = [p.strip() for p in raw_line.split("|") if p.strip()] if "|" in raw_line else [raw_line]
    for candidate in candidates:
        norm = normalize_text(candidate)
        if norm in NAME_TO_ITEM_ID:
            return NAME_TO_ITEM_ID[norm]
        clean = strip_quotes(norm)
        if clean in CLEAN_NAME_TO_ITEM_ID:
            return CLEAN_NAME_TO_ITEM_ID[clean]
    return None


@router.message(Command("db_del"))
async def cmd_db_del(message: Message, state: FSMContext) -> None:
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await message.answer("У вас нет прав для этой команды.")
        return
    await state.set_state(AdminRemoveItemStates.waiting_name)
    await message.answer(
        "Отправляйте предметы для удаления из базы данных (по названию RU/EN или ID, можно несколько с новой строки).\n"
        "Также поддерживается формат <code>русское название | english name | цена</code>.\n"
        "Когда закончите, нажмите «Отмена».",
        parse_mode="HTML",
        reply_markup=cancel_kb(),
    )


@router.message(AdminRemoveItemStates.waiting_name)
async def process_admin_remove_item(message: Message, state: FSMContext) -> None:
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await state.clear()
        await message.answer("У вас нет прав для этой команды.")
        return
    if not message.text:
        await message.answer("Пожалуйста, введите название или ID предмета текстом.", reply_markup=cancel_kb())
        return

    lines = [line.strip() for line in message.text.splitlines() if line.strip()]
    if not lines:
        await message.answer("Список не может быть пустым.", reply_markup=cancel_kb())
        return

    resolved = [(raw_line, _find_item_id(raw_line)) for raw_line in lines]
    removed, not_found = [], []
    seen_ids: set[str] = set()
    for raw_line, item_id in resolved:
        if not item_id:
            not_found.append(raw_line)
            continue
        if item_id in seen_ids:
            continue
        seen_ids.add(item_id)
        info = delete_item_from_db(item_id)
        if info:
            cat_label = CATEGORY_LABELS.get(info.get("category", ""), info.get("category", ""))
            removed.append(f"[{item_id}] {info['ru']} | {info['en']} ({cat_label})")

    if removed:
        await dump_all_async()

    parts = []
    if removed:
        parts.append("Удалено из базы:\n• " + "\n• ".join(removed))
    if not_found:
        parts.append("Не найдено в базе:\n• " + "\n• ".join(not_found))

    await message.answer("\n\n".join(parts) or "Ничего не удалено.", reply_markup=cancel_kb())
