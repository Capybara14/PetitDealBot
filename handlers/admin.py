from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message

from config import ADMIN_IDS
from services.storage import asia_db, dump_all, eu_db, users_db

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
    eu_db.pop(target_id, None)
    asia_db.pop(target_id, None)
    dump_all()
    await message.answer(f"Пользователь {target_id} заблокирован.")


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
    dump_all()
    await message.answer(f"Пользователь {target_id} разблокирован.")
