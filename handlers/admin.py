from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message

from config import ADMIN_IDS, get_item_name
from services.storage import (
    bump_cache_version,
    dump_all_async,
    remove_item_from_showcase,
    remove_user_showcase,
    users_db,
)

router = Router()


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


@router.message(Command("del_item"))
async def cmd_admin_delete_item(message: Message, command: CommandObject) -> None:
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await message.answer("У вас нет прав для этой команды.")
        return
    args = (command.args or "").split()
    if len(args) != 2 or not args[0].isdigit():
        await message.answer("Использование: /del_item <user_id> <item_id>")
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
