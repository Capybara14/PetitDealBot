from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import SendRichMessage
from aiogram.types import (
    CallbackQuery,
    InputMediaPhoto,
    InputRichBlockButtons,
    InputRichBlockCollage,
    InputRichBlockParagraph,
    InputRichBlockPhoto,
    InputRichMessage,
    RichMessageButton,
    RichTextCode,
)

from config import ADMIN_IDS, get_item_name, normalize_text
from handlers.stall import resolve_stall_name, stall_key
from keyboards.inline import owner_check_kb
from services.storage import (
    get_server_db,
    has_profile,
    pending_fake_checks,
    remove_item_from_showcase,
    remove_stall_item_from_showcase,
    users_db,
)

router = Router()


async def _handle_fake_report(
    callback: CallbackQuery,
    bot: Bot,
    *,
    owner_id: str,
    server: str,
    check_key: tuple[str, str, str],
    item_name: str,
    shop: dict,
    admin_del_cb: str,
    owner_confirm_cb: str,
    owner_deny_cb: str,
    place: str,
) -> None:
    entry = pending_fake_checks.setdefault(check_key, {"reporters": set(), "owner_denied": False})
    if callback.from_user.id in entry["reporters"]:
        await callback.answer("Вы уже отправляли запрос по этому товару.", show_alert=True)
        return

    entry["reporters"].add(callback.from_user.id)

    # Если владелец уже утверждал, что товар есть — при повторной жалобе другого игрока шлём админам
    if entry["owner_denied"]:
        pending_fake_checks.pop(check_key, None)
        reporter = (
            f"@{callback.from_user.username}"
            if callback.from_user.username
            else callback.from_user.full_name
        )
        owner = users_db.get(owner_id, {})
        blocks = []
        photos = shop.get("photos", [])
        if photos:
            blocks.append(
                InputRichBlockPhoto(photo=InputMediaPhoto(media=photos[0]))
                if len(photos) == 1
                else InputRichBlockCollage(
                    blocks=[InputRichBlockPhoto(photo=InputMediaPhoto(media=fid)) for fid in photos]
                )
            )
        blocks.extend(
            [
                InputRichBlockParagraph(
                    text=f"⚠️ Повторная жалоба: товара «{item_name}» нет ({place}, владелец отрицал)"
                ),
                InputRichBlockParagraph(
                    text=["Пожаловался: ", reporter, " (ID: ", RichTextCode(text=str(callback.from_user.id)), ")"]
                ),
                InputRichBlockParagraph(
                    text=[
                        "Владелец: ID ", RichTextCode(text=owner_id),
                        " | Звёздный код: ", RichTextCode(text=str(owner.get("planet_code", "-"))),
                        " | UID: ", RichTextCode(text=str(owner.get("uid", "-"))),
                    ]
                ),
                InputRichBlockButtons(
                    buttons=[
                        RichMessageButton(
                            text="Удалить товар",
                            callback_data=admin_del_cb,
                            style="danger",
                        ),
                        RichMessageButton(
                            text="Удалить витрину",
                            callback_data=f"adm_del_shop:{server}:{owner_id}",
                            style="danger",
                        ),
                    ]
                ),
            ]
        )
        report_msg = InputRichMessage(blocks=blocks)
        for admin_id in ADMIN_IDS:
            try:
                await bot(SendRichMessage(chat_id=admin_id, rich_message=report_msg))
            except Exception:
                pass

        await callback.answer("Повторная жалоба отправлена администраторам.", show_alert=True)
        return

    # Первый запрос — спрашиваем владельца
    location_text = "вашем прилавке" if place == "прилавка" else "вашей витрине"
    try:
        await bot.send_message(
            int(owner_id),
            f"⚠️ Покупатель сообщил, что товара «{item_name}» уже нет на {location_text}.\n"
            "Подтвердите, пожалуйста, актуальность:",
            reply_markup=owner_check_kb(owner_confirm_cb, owner_deny_cb, place=place),
        )
    except Exception:
        pass

    await callback.answer(f"Запрос отправлен владельцу {place} для проверки.", show_alert=True)


@router.callback_query(F.data.startswith("fake_item:"))
async def cb_fake_item(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    parts = callback.data.split(":", 3)
    if len(parts) != 4:
        await callback.answer("Некорректная жалоба.", show_alert=True)
        return
    server, item_id, owner_id = parts[1], parts[2], parts[3]
    if str(callback.from_user.id) == owner_id:
        await callback.answer("Нельзя жаловаться на свою витрину.", show_alert=True)
        return

    shop = get_server_db(server).get(owner_id)
    if not shop or not shop.get("photos"):
        await callback.answer("Витрина уже недоступна.", show_alert=True)
        return

    owner_lang = users_db.get(owner_id, {}).get("lang", "ru")
    await _handle_fake_report(
        callback,
        bot,
        owner_id=owner_id,
        server=server,
        check_key=(server, item_id, owner_id),
        item_name=get_item_name(item_id, owner_lang),
        shop=shop,
        admin_del_cb=f"adm_del_item:{server}:{item_id}:{owner_id}",
        owner_confirm_cb=f"owner_confirm_empty:{server}:{item_id}",
        owner_deny_cb=f"owner_deny_empty:{server}:{item_id}",
        place="витрины",
    )


@router.callback_query(F.data.startswith("fake_stall:"))
async def cb_fake_stall(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    parts = callback.data.split(":", 3)
    if len(parts) != 4:
        await callback.answer("Некорректная жалоба.", show_alert=True)
        return
    server, skey, owner_id = parts[1], parts[2], parts[3]
    if str(callback.from_user.id) == owner_id:
        await callback.answer("Нельзя жаловаться на свой прилавок.", show_alert=True)
        return

    sname = resolve_stall_name(server, skey)
    shop = get_server_db(server).get(owner_id)
    has_stall_item = bool(
        sname and shop and any(normalize_text(x.get("name", "")) == sname for x in shop.get("stall", []))
    )
    if not has_stall_item:
        await callback.answer("Товар уже убран с прилавка.", show_alert=True)
        return

    skey = stall_key(sname)
    await _handle_fake_report(
        callback,
        bot,
        owner_id=owner_id,
        server=server,
        check_key=(server, f"stall:{sname}", owner_id),
        item_name=sname,
        shop=shop,
        admin_del_cb=f"adm_del_stall:{server}:{skey}:{owner_id}",
        owner_confirm_cb=f"owner_confirm_stall:{server}:{skey}",
        owner_deny_cb=f"owner_deny_stall:{server}:{skey}",
        place="прилавка",
    )


@router.callback_query(F.data.startswith("owner_confirm_empty:"))
async def cb_owner_confirm_empty(callback: CallbackQuery) -> None:
    parts = callback.data.split(":", 2)
    if len(parts) != 3:
        await callback.answer("Некорректные данные.")
        return
    server, item_id = parts[1], parts[2]
    owner_id = str(callback.from_user.id)
    pending_fake_checks.pop((server, item_id, owner_id), None)
    removed = remove_item_from_showcase(server, owner_id, item_id)
    item_name = get_item_name(item_id, users_db.get(owner_id, {}).get("lang", "ru"))
    if callback.message:
        try:
            await callback.message.edit_text(
                f"Товар «{item_name}» снят с вашей витрины."
                if removed
                else f"Товар «{item_name}» уже отсутствует на вашей витрине."
            )
        except TelegramBadRequest:
            pass
    await callback.answer("Витрина обновлена.")


@router.callback_query(F.data.startswith("owner_deny_empty:"))
async def cb_owner_deny_empty(callback: CallbackQuery) -> None:
    parts = callback.data.split(":", 2)
    if len(parts) != 3:
        await callback.answer("Некорректные данные.")
        return
    server, item_id = parts[1], parts[2]
    owner_id = str(callback.from_user.id)
    key = (server, item_id, owner_id)
    entry = pending_fake_checks.setdefault(key, {"reporters": set(), "owner_denied": True})
    entry["owner_denied"] = True
    if callback.message:
        try:
            await callback.message.edit_text("Спасибо! Вы подтвердили, что товар есть на полке.")
        except TelegramBadRequest:
            pass
    await callback.answer("Ответ сохранён.")


@router.callback_query(F.data.startswith("owner_confirm_stall:"))
async def cb_owner_confirm_stall(callback: CallbackQuery) -> None:
    parts = callback.data.split(":", 2)
    if len(parts) != 3:
        await callback.answer("Некорректные данные.")
        return
    server, skey = parts[1], parts[2]
    owner_id = str(callback.from_user.id)
    sname = resolve_stall_name(server, skey)
    if not sname:
        await callback.answer("Товар уже отсутствует на прилавке.")
        return
    pending_fake_checks.pop((server, f"stall:{sname}", owner_id), None)
    removed = remove_stall_item_from_showcase(server, owner_id, sname)
    if callback.message:
        try:
            await callback.message.edit_text(
                f"Товар «{sname}» снят с вашего прилавка."
                if removed
                else f"Товар «{sname}» уже отсутствует на вашем прилавке."
            )
        except TelegramBadRequest:
            pass
    await callback.answer("Прилавок обновлён.")


@router.callback_query(F.data.startswith("owner_deny_stall:"))
async def cb_owner_deny_stall(callback: CallbackQuery) -> None:
    parts = callback.data.split(":", 2)
    if len(parts) != 3:
        await callback.answer("Некорректные данные.")
        return
    server, skey = parts[1], parts[2]
    owner_id = str(callback.from_user.id)
    sname = resolve_stall_name(server, skey)
    if sname:
        key = (server, f"stall:{sname}", owner_id)
        entry = pending_fake_checks.setdefault(key, {"reporters": set(), "owner_denied": True})
        entry["owner_denied"] = True
    if callback.message:
        try:
            await callback.message.edit_text("Спасибо! Вы подтвердили, что товар есть на прилавке.")
        except TelegramBadRequest:
            pass
    await callback.answer("Ответ сохранён.")
