from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.methods import EditMessageText, SendRichMessage
from aiogram.types import (
    CallbackQuery,
    InputMediaPhoto,
    InputRichBlockButtons,
    InputRichBlockCollage,
    InputRichBlockParagraph,
    InputRichBlockPhoto,
    InputRichMessage,
    Message,
    RichMessageButton,
    RichTextCode,
)

from config import ADMIN_IDS
from keyboards.inline import showcase_nav_kb
import services.storage as storage
from services.storage import (
    can_browse_showcases,
    get_server_db,
    has_profile,
    hidden_shops,
    hide_shop_for_viewer,
    users_db,
)

router = Router()
_active_shops_cache: dict[str, tuple[int, list[tuple[str, dict]]]] = {}


def _build_showcase_rich_message(server: str, owner_id: str, shop: dict) -> InputRichMessage:
    """Собирает RichMessage со всеми фото витрины, данными владельца и кнопкой жалобы."""
    photos = shop["photos"]
    if len(photos) == 1:
        media_block = InputRichBlockPhoto(photo=InputMediaPhoto(media=photos[0]))
    else:
        media_block = InputRichBlockCollage(
            blocks=[InputRichBlockPhoto(photo=InputMediaPhoto(media=fid)) for fid in photos]
        )

    owner = users_db.get(owner_id, {})
    planet_code = str(owner.get("planet_code", "Не указан"))
    uid = str(owner.get("uid", "Не указан"))

    blocks = [
        media_block,
        InputRichBlockParagraph(text=["Звёздный код: ", RichTextCode(text=planet_code)]),
        InputRichBlockParagraph(text=["UID: ", RichTextCode(text=uid)]),
    ]
    stall_items = shop.get("stall", [])
    if stall_items:
        blocks.append(InputRichBlockParagraph(text="🛒 Прилавок:"))
        for entry in stall_items[:15]:
            blocks.append(
                InputRichBlockParagraph(
                    text=f"• {entry.get('name', '-')} — {entry.get('count', 1)} шт. × {entry.get('price', 0)}"
                )
            )

    blocks.append(
        InputRichBlockButtons(
            buttons=[
                RichMessageButton(
                    text="Пожаловаться",
                    callback_data=f"report:{server}:{owner_id}",
                    style="danger",
                )
            ]
        )
    )
    return InputRichMessage(blocks=blocks)


async def _get_showcase_payload(server: str, index: int, viewer_id: int):
    cached = _active_shops_cache.get(server)
    if cached and cached[0] == storage.cache_version:
        all_shops = cached[1]
    else:
        db = get_server_db(server)
        all_shops = [
            (owner_id, shop)
            for owner_id, shop in db.items()
            if shop.get("photos") and not users_db.get(owner_id, {}).get("is_banned")
        ]
        _active_shops_cache[server] = (storage.cache_version, all_shops)

    viewer_key = str(viewer_id)
    hidden = hidden_shops.get(f"{server}:{viewer_id}", set())
    active_shops = [(oid, shop) for oid, shop in all_shops if oid != viewer_key and oid not in hidden]
    if not active_shops:
        return None, None

    index = index % len(active_shops)
    owner_id, shop = active_shops[index]
    rich_msg = _build_showcase_rich_message(server, owner_id, shop)
    return rich_msg, showcase_nav_kb(index, len(active_shops), owner_id)


@router.message(F.text == "🛍️ Просмотр витрин")
@router.message(Command("showcases"))
async def menu_showcases(message: Message, bot: Bot) -> None:
    if not has_profile(message.from_user.id):
        await message.answer("Сначала настройте профиль через /start.")
        return
    if not can_browse_showcases(message.from_user.id):
        await message.answer(
            "Чтобы просматривать чужие витрины, нужно выкладывать свою витрину хотя бы раз в 3 дня.\n"
            "Откройте «🏠 Моя витрина» и добавьте фото или предметы."
        )
        return
    user = users_db[str(message.from_user.id)]
    server = user.get("server", "eu")
    rich_msg, kb = await _get_showcase_payload(server, 0, message.from_user.id)
    if not rich_msg:
        await message.answer("Пока нет ни одной витрины.")
        return
    try:
        await bot(SendRichMessage(chat_id=message.chat.id, rich_message=rich_msg, reply_markup=kb))
    except TelegramBadRequest as e:
        if "PHOTO" in str(e).upper():
            await message.answer("Часть фотографий витрины устарела (возможно, от другого бота) и не может быть отображена.")
        else:
            raise


@router.callback_query(F.data.startswith("showcase:"))
async def cb_showcase_nav(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    if not can_browse_showcases(callback.from_user.id):
        await callback.answer("Выложите свою витрину (раз в 3 дня), чтобы смотреть чужие.", show_alert=True)
        return
    try:
        index = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer("Некорректный индекс витрины.")
        return
    user = users_db[str(callback.from_user.id)]
    server = user.get("server", "eu")
    rich_msg, kb = await _get_showcase_payload(server, index, callback.from_user.id)
    if not rich_msg:
        await callback.answer("Витрин больше нет.")
        return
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


@router.callback_query(F.data.startswith("hide_shop:"))
async def cb_hide_shop(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    if not can_browse_showcases(callback.from_user.id):
        await callback.answer("Выложите свою витрину (раз в 3 дня), чтобы смотреть чужие.", show_alert=True)
        return
    parts = callback.data.split(":", 2)
    if len(parts) != 3:
        await callback.answer("Некорректные данные.")
        return
    try:
        index = int(parts[1])
    except ValueError:
        await callback.answer("Некорректные данные.")
        return

    owner_id = parts[2]
    server = users_db[str(callback.from_user.id)].get("server", "eu")
    hide_shop_for_viewer(server, callback.from_user.id, owner_id)

    rich_msg, kb = await _get_showcase_payload(server, index, callback.from_user.id)
    if callback.message:
        try:
            if rich_msg:
                await bot(
                    EditMessageText(
                        chat_id=callback.message.chat.id,
                        message_id=callback.message.message_id,
                        rich_message=rich_msg,
                        reply_markup=kb,
                    )
                )
            else:
                await bot(
                    EditMessageText(
                        chat_id=callback.message.chat.id,
                        message_id=callback.message.message_id,
                        rich_message=InputRichMessage(
                            blocks=[InputRichBlockParagraph(text="Вы просмотрели все доступные витрины.")]
                        ),
                        reply_markup=None,
                    )
                )
        except TelegramBadRequest:
            pass
    await callback.answer("Витрина скрыта.")


@router.callback_query(F.data.startswith("report:"))
async def cb_report_showcase(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    parts = callback.data.split(":", 2)
    if len(parts) != 3:
        await callback.answer("Некорректная жалоба.", show_alert=True)
        return
    server, owner_id = parts[1], parts[2]
    shop = get_server_db(server).get(owner_id)
    if not shop or not shop.get("photos"):
        await callback.answer("Витрина уже недоступна.", show_alert=True)
        return

    reporter = (
        f"@{callback.from_user.username}"
        if callback.from_user.username
        else callback.from_user.full_name
    )
    owner = users_db.get(owner_id, {})
    photos = shop["photos"]
    media_block = (
        InputRichBlockPhoto(photo=InputMediaPhoto(media=photos[0]))
        if len(photos) == 1
        else InputRichBlockCollage(
            blocks=[InputRichBlockPhoto(photo=InputMediaPhoto(media=fid)) for fid in photos]
        )
    )
    report_msg = InputRichMessage(
        blocks=[
            media_block,
            InputRichBlockParagraph(text="⚠️ Жалоба на витрину"),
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
                        text="Удалить всю витрину",
                        callback_data=f"adm_del_shop:{server}:{owner_id}",
                        style="danger",
                    )
                ]
            ),
        ]
    )

    for admin_id in ADMIN_IDS:
        try:
            await bot(SendRichMessage(chat_id=admin_id, rich_message=report_msg))
        except Exception:
            pass

    await callback.answer("Жалоба отправлена администраторам.", show_alert=True)


@router.callback_query(F.data == "noop")
async def cb_noop(callback: CallbackQuery) -> None:
    await callback.answer()
