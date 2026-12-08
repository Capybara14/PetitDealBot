import hashlib

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.methods import EditMessageText, SendRichMessage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardMarkup,
    InputRichBlockButtons,
    InputRichBlockDivider,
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

from config import normalize_text
from keyboards.inline import back_to_stall_kb, cancel_kb, stall_kb
from keyboards.reply import main_menu_kb
from services.storage import (
    add_stall_subscription,
    can_browse_showcases,
    get_server_db,
    get_server_stall_db,
    has_profile,
    users_db,
)

router = Router()
STALL_PAGE_SIZE = 8
_stall_key_to_name: dict[str, str] = {}


class StallStates(StatesGroup):
    waiting_stall_notify = State()


def stall_key(sname: str) -> str:
    key = hashlib.md5(sname.encode("utf-8")).hexdigest()[:8]
    _stall_key_to_name[key] = sname
    return key


def resolve_stall_name(server: str, skey: str) -> str | None:
    sname = _stall_key_to_name.get(skey)
    stall_db = get_server_stall_db(server)
    if sname and sname in stall_db:
        return sname
    return next((k for k in stall_db if stall_key(k) == skey), sname)


def get_stall_items(server: str) -> list[tuple[str, list[str]]]:
    """Возвращает все товары на прилавках (без особой сортировки)."""
    stall_db = get_server_stall_db(server)
    result = []
    for sname, owners in stall_db.items():
        active = [uid for uid in owners if not users_db.get(uid, {}).get("is_banned")]
        if active:
            result.append((sname, active))
    return result


def _render_stall(server: str, page: int) -> tuple[InputRichMessage, InlineKeyboardMarkup]:
    all_stall = get_stall_items(server)
    total_pages = max(1, (len(all_stall) + STALL_PAGE_SIZE - 1) // STALL_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    page_entries = all_stall[page * STALL_PAGE_SIZE : (page + 1) * STALL_PAGE_SIZE]
    blocks = [
        InputRichBlockSectionHeading(text="🛒 Прилавок", size=2),
        InputRichBlockParagraph(text=f"Товаров на прилавках: {len(all_stall)}"),
    ]
    if not page_entries:
        blocks.append(InputRichBlockParagraph(text="На прилавках пока нет товаров."))
    else:
        table_rows = [[RichBlockTableCell(align="left", valign="middle", text="Товар", is_header=True)]]
        for sname, _ in page_entries:
            skey = stall_key(sname)
            table_rows.append(
                [
                    RichBlockTableCell(
                        align="left",
                        valign="middle",
                        text=RichTextButton(
                            button=RichMessageButton(
                                text=sname,
                                callback_data=f"pick_stall:{page}:{skey}",
                            )
                        ),
                    )
                ]
            )
        blocks.append(InputRichBlockTable(cells=table_rows, is_bordered=True, is_striped=True))
    return InputRichMessage(blocks=blocks), stall_kb(page, total_pages)


@router.message(F.text == "🛒 Прилавок")
@router.message(Command("stall"))
async def menu_stall(message: Message, state: FSMContext, bot: Bot) -> None:
    if not has_profile(message.from_user.id):
        await message.answer("Сначала настройте профиль через /start.")
        return
    if not can_browse_showcases(message.from_user.id):
        await message.answer(
            "Чтобы просматривать прилавки и каталог, нужно выкладывать свою витрину хотя бы раз в 3 дня.\n"
            "Откройте «🏠 Моя витрина» и добавьте фото или предметы."
        )
        return
    await state.clear()
    server = users_db[str(message.from_user.id)].get("server", "eu")
    rich_msg, kb = _render_stall(server, 0)
    await bot(SendRichMessage(chat_id=message.chat.id, rich_message=rich_msg, reply_markup=kb))


@router.callback_query(F.data.startswith("stall_page:"))
async def cb_stall_page(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    try:
        page = int(callback.data.split(":", 1)[1])
    except ValueError:
        await callback.answer("Некорректная страница.")
        return
    server = users_db[str(callback.from_user.id)].get("server", "eu")
    rich_msg, kb = _render_stall(server, page)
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


@router.callback_query(F.data == "notify_stall")
async def cb_notify_stall(callback: CallbackQuery, state: FSMContext) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    await state.set_state(StallStates.waiting_stall_notify)
    await callback.answer()
    if callback.message:
        await callback.message.answer(
            "Введите название товара на прилавке (или его часть), который вы ждёте:\n\n"
            "⚠️ Учтите, что названия на прилавке не унифицированы (могут отличаться формулировкой или языком), "
            "поэтому лучше вводить короткую и понятную часть названия.",
            reply_markup=cancel_kb(),
        )


@router.message(StallStates.waiting_stall_notify)
async def process_stall_notify(message: Message, state: FSMContext) -> None:
    if not message.text:
        await message.answer("Пожалуйста, введите название товара текстом.", reply_markup=cancel_kb())
        return
    query = normalize_text(message.text)
    if len(query) < 2 or len(query) > 60:
        await message.answer("Введите от 2 до 60 символов.", reply_markup=cancel_kb())
        return
    await state.clear()

    server = users_db[str(message.from_user.id)].get("server", "eu")
    added = add_stall_subscription(server, query, message.from_user.id)
    text = (
        f"🔔 Вы подписались на уведомление о появлении «{query}» на прилавке!"
        if added
        else f"Вы уже подписаны на уведомление для «{query}»."
    )
    await message.answer(text, reply_markup=main_menu_kb())


@router.callback_query(F.data.startswith("pick_stall:"))
async def cb_pick_stall(callback: CallbackQuery, bot: Bot) -> None:
    if not has_profile(callback.from_user.id):
        await callback.answer("Сначала настройте профиль через /start.")
        return
    parts = callback.data.split(":", 2)
    if len(parts) != 3:
        await callback.answer("Некорректные данные.")
        return
    try:
        page = int(parts[1])
    except ValueError:
        await callback.answer("Некорректные данные.")
        return
    skey = parts[2]

    server = users_db[str(callback.from_user.id)].get("server", "eu")
    stall_db = get_server_stall_db(server)
    sname = resolve_stall_name(server, skey)

    owner_ids = [
        uid for uid in (stall_db.get(sname, []) if sname else [])
        if not users_db.get(uid, {}).get("is_banned")
    ]
    if not sname or not owner_ids:
        await callback.answer("Товар уже убран с прилавка.", show_alert=True)
        return

    skey = stall_key(sname)
    shop_db = get_server_db(server)
    blocks = [
        InputRichBlockSectionHeading(text=f"🛒 {sname}", size=2),
        InputRichBlockParagraph(text=f"Продавцов: {len(owner_ids)}"),
    ]
    for idx, owner_id in enumerate(owner_ids):
        if idx > 0:
            blocks.append(InputRichBlockDivider())
        owner = users_db.get(owner_id, {})
        stall_entry = next(
            (x for x in shop_db.get(owner_id, {}).get("stall", []) if normalize_text(x.get("name", "")) == sname),
            None,
        )
        text_parts: list = [
            "Звёздный код: ",
            RichTextCode(text=str(owner.get("planet_code", "-"))),
            "\nUID: ",
            RichTextCode(text=str(owner.get("uid", "-"))),
        ]
        if stall_entry:
            text_parts.append(f"\nКоличество: {stall_entry['count']} шт.\nЦена: {stall_entry['price']}")
        blocks.append(InputRichBlockParagraph(text=text_parts))
        blocks.append(
            InputRichBlockButtons(
                buttons=[
                    RichMessageButton(
                        text="Нет",
                        callback_data=f"fake_stall:{server}:{skey}:{owner_id}",
                        style="danger",
                    )
                ]
            )
        )

    if callback.message:
        try:
            await bot(
                EditMessageText(
                    chat_id=callback.message.chat.id,
                    message_id=callback.message.message_id,
                    rich_message=InputRichMessage(blocks=blocks),
                    reply_markup=back_to_stall_kb(page),
                )
            )
        except TelegramBadRequest:
            pass
    await callback.answer()
