import asyncio
import difflib
import html
import io
import json
import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass

from aiogram import Bot
from aiogram.exceptions import TelegramRetryAfter
from google import genai
from google.genai import types

from config import (
    ADMIN_IDS,
    CLEAN_NAME_TO_ITEM_ID,
    GEMINI_API_KEY,
    GEMINI_MODEL,
    ITEMS_DB,
    MAX_USER_PHOTOS,
    NAME_TO_ITEM_ID,
    get_item_name,
    normalize_text,
    strip_quotes,
)
from services.storage import (
    add_items_to_server_db,
    add_stall_to_server_db,
    get_server_db,
    subscriptions_db,
    users_db,
)

logger = logging.getLogger(__name__)
MAX_QUEUE_SIZE = 50
MAX_USER_QUEUED = 10
MAX_MISSING_ITEMS = 20
MAX_ITEM_NAME_LEN = 60
MAX_PHOTO_BYTES = 10 * 1024 * 1024
GEMINI_CONCURRENCY = 3
GEMINI_REQUEST_TIMEOUT_MS = 20_000
GEMINI_TIMEOUT_SECONDS = 50


@dataclass
class ImageTask:
    user_id: int
    chat_id: int
    username: str
    file_id: str
    save_photo: bool = False


image_queue: asyncio.Queue[ImageTask] = asyncio.Queue(maxsize=MAX_QUEUE_SIZE)
_user_queued_counts: dict[int, int] = defaultdict(int)
_active_workers = 0
_genai_client: genai.Client | None = None
_bg_tasks: set[asyncio.Task] = set()


def is_worker_busy() -> bool:
    """Возвращает True, если сейчас обрабатывается картинка или очередь не пуста."""
    return _active_workers > 0 or not image_queue.empty()


def get_queue_position() -> int:
    """Возвращает примерную позицию новой задачи в очереди."""
    return image_queue.qsize() + _active_workers


def get_user_queued_count(user_id: int) -> int:
    """Возвращает количество задач пользователя в очереди/обработке."""
    return _user_queued_counts.get(user_id, 0)


def can_user_enqueue(user_id: int) -> bool:
    """Проверяет, не превышен ли лимит задач для пользователя и общей очереди."""
    return _user_queued_counts[user_id] < MAX_USER_QUEUED and not image_queue.full()


def enqueue_image_task(task: ImageTask) -> bool:
    """Добавляет задачу в очередь, если есть свободные слоты."""
    if not can_user_enqueue(task.user_id):
        return False
    image_queue.put_nowait(task)
    _user_queued_counts[task.user_id] += 1
    return True


def _get_genai_client() -> genai.Client:
    global _genai_client
    if not GEMINI_API_KEY:
        raise RuntimeError("Не задан GEMINI_API_KEY в .env")
    if _genai_client is None:
        _genai_client = genai.Client(
            api_key=GEMINI_API_KEY,
            http_options=types.HttpOptions(timeout=GEMINI_REQUEST_TIMEOUT_MS),
        )
    return _genai_client


def _match_item_id(raw_name: str) -> str | None:
    """Быстро сопоставляет распознанное название с item_id (учитывая ё, кавычки и ...)."""
    norm = normalize_text(raw_name)
    if not norm:
        return None

    # 1. Точное совпадение (O(1))
    if norm in NAME_TO_ITEM_ID:
        return NAME_TO_ITEM_ID[norm]

    # 2. Сопоставление обрезанного названия с "..." или "…"
    if "..." in norm or "…" in norm:
        parts = re.split(r"\.\.\.|…", norm, maxsplit=1)
        prefix = parts[0].strip()
        suffix = parts[1].strip() if len(parts) > 1 else ""
        if len(prefix) >= 3:
            candidates = [
                (key, item_id)
                for key, item_id in NAME_TO_ITEM_ID.items()
                if key.startswith(prefix) and (not suffix or key.endswith(suffix))
            ]
            if not candidates:
                clean_prefix = strip_quotes(prefix)
                clean_suffix = strip_quotes(suffix)
                candidates = [
                    (key, item_id)
                    for key, item_id in CLEAN_NAME_TO_ITEM_ID.items()
                    if key.startswith(clean_prefix) and (not clean_suffix or key.endswith(clean_suffix))
                ]
            if candidates:
                candidates.sort(key=lambda x: len(x[0]))
                return candidates[0][1]

    # 3. Совпадение без кавычек (O(1))
    clean_norm = strip_quotes(norm)
    if clean_norm in CLEAN_NAME_TO_ITEM_ID:
        return CLEAN_NAME_TO_ITEM_ID[clean_norm]

    # 4. Нечёткий поиск на случай мелкой опечатки OCR
    close = difflib.get_close_matches(norm, NAME_TO_ITEM_ID.keys(), n=1, cutoff=0.85)
    if close:
        return NAME_TO_ITEM_ID[close[0]]

    return None


def _recognize_items_sync(image_bytes: bytes) -> tuple[str, list, list[str]]:
    """Синхронный вызов Gemini API: определяет тип экрана (glenn/stall) и распознаёт товары."""
    global _genai_client
    prompt = (
        "Ты помощник для игры Petit Planet. Определи по скриншоту тип экрана:\n"
        "1) Если на экране написано «Магазин Гленна» (или Glenn's Shop) — это тип \"glenn\".\n"
        "   Прочитай названия всех товаров (сохраняя кавычки «» и ... если обрезано). "
        "Игнорируй цены, интерфейс, молоко (milk), яйцо (egg), мясо (meat).\n"
        "   Верни JSON: {\"type\": \"glenn\", \"items\": [\"название1\", ...]}\n"
        "2) Если на экране написано «Прилавок» (или Stall) — это тип \"stall\".\n"
        "   Прочитай все выставленные на прилавке товары: название, количество штук и цену.\n"
        "   Верни JSON: {\"type\": \"stall\", \"items\": [{\"name\": \"название\", \"count\": 5, \"price\": 120}, ...]}\n"
        "Верни ТОЛЬКО валидный JSON без лишнего текста."
    )

    response = None
    last_err = None
    for attempt in range(2):
        try:
            client = _get_genai_client()
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=[
                    types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
                    prompt,
                ],
            )
            break
        except Exception as e:
            last_err = e
            _genai_client = None
            logger.warning("Попытка %d/2 Gemini API не удалась: %s", attempt + 1, e)
            if attempt < 1:
                time.sleep(2)
    if response is None:
        raise last_err

    text = (response.text or "").strip()
    obj_start = text.find("{")
    obj_end = text.rfind("}")
    if obj_start != -1 and obj_end != -1 and obj_end > obj_start:
        try:
            parsed = json.loads(text[obj_start : obj_end + 1])
            if isinstance(parsed, dict):
                screen_type = parsed.get("type", "glenn")
                raw_items = parsed.get("items", [])
                if screen_type == "stall" and isinstance(raw_items, list):
                    stall_items = []
                    for entry in raw_items:
                        if not isinstance(entry, dict):
                            continue
                        name = normalize_text(entry.get("name", ""))
                        if not name:
                            continue
                        try:
                            count = max(1, int(entry.get("count", 1)))
                        except (TypeError, ValueError):
                            count = 1
                        try:
                            price = max(0, int(entry.get("price", 0)))
                        except (TypeError, ValueError):
                            price = 0
                        stall_items.append({"name": name[:MAX_ITEM_NAME_LEN], "count": count, "price": price})
                    return "stall", stall_items, []

                if isinstance(raw_items, list):
                    return "glenn", *_parse_glenn_items(raw_items)
        except json.JSONDecodeError:
            pass

    arr_start = text.find("[")
    arr_end = text.rfind("]")
    if arr_start != -1 and arr_end != -1 and arr_end > arr_start:
        try:
            parsed = json.loads(text[arr_start : arr_end + 1])
            if isinstance(parsed, list):
                return "glenn", *_parse_glenn_items(parsed)
        except json.JSONDecodeError:
            pass

    return "glenn", [], []


def _parse_glenn_items(raw_items: list) -> tuple[list[str], list[str]]:
    excluded = {"молоко", "яйцо", "мясо", "milk", "egg", "meat"}
    matched = []
    missing = []
    for x in raw_items:
        raw = str(x).strip()
        if not raw:
            continue
        norm = normalize_text(raw)
        if norm in excluded:
            continue
        item_id = _match_item_id(raw)
        if item_id:
            if item_id not in matched:
                matched.append(item_id)
        elif len(missing) < MAX_MISSING_ITEMS:
            missing.append(norm[:MAX_ITEM_NAME_LEN])
    return matched, missing


def spawn_bg(coro) -> None:
    t = asyncio.create_task(coro)
    _bg_tasks.add(t)
    t.add_done_callback(_bg_tasks.discard)


async def _notify_admins(bot: Bot, task: ImageTask, missing_items: list[str]) -> None:
    header = (
        f"Новые предметы, которых нет в базе!\n"
        f"От пользователя: {html.escape(task.username)} (ID: <code>{task.user_id}</code>)\n"
        f"Предметы (нажмите, чтобы скопировать):\n"
    )
    lines = []
    caption_len = len(header)
    for item in missing_items:
        line = f"• <code>{html.escape(item)}</code>"
        if caption_len + len(line) + 1 > 1000:
            break
        lines.append(line)
        caption_len += len(line) + 1
    admin_caption = header + "\n".join(lines)
    for admin_id in ADMIN_IDS:
        try:
            await bot.send_photo(
                admin_id,
                photo=task.file_id,
                caption=admin_caption,
                parse_mode="HTML",
            )
        except Exception as e:
            logger.warning("Не удалось отправить уведомление админу %s: %s", admin_id, e)


async def _send_notify_safe(bot: Bot, chat_id: int, text: str) -> None:
    try:
        await bot.send_message(chat_id, text, parse_mode="HTML")
    except TelegramRetryAfter as e:
        await asyncio.sleep(e.retry_after)
        try:
            await bot.send_message(chat_id, text, parse_mode="HTML")
        except Exception:
            pass
    except Exception:
        pass
    await asyncio.sleep(0.05)


async def notify_subscribers(
    bot: Bot,
    server: str,
    task_user_id: int,
    user_info: dict,
    found_items: list[str],
) -> None:
    planet_code = html.escape(str(user_info.get("planet_code", "-")))
    uid = html.escape(str(user_info.get("uid", "-")))
    for item_id in found_items:
        sub_key = f"{server}:{item_id}"
        subs = subscriptions_db.get(sub_key)
        if not subs:
            continue
        remaining = []
        for sub_uid in subs:
            sub_info = users_db.get(str(sub_uid), {})
            if sub_uid == task_user_id or sub_info.get("is_banned"):
                remaining.append(sub_uid)
                continue
            sub_lang = sub_info.get("lang", "ru")
            item_name = get_item_name(item_id, sub_lang)
            await _send_notify_safe(
                bot,
                sub_uid,
                f"🔔 Появился товар «{item_name}»!\n"
                f"Звёздный код: <code>{planet_code}</code> | "
                f"UID: <code>{uid}</code>",
            )
        if remaining:
            subscriptions_db[sub_key] = remaining
        else:
            subscriptions_db.pop(sub_key, None)


async def notify_stall_subscribers(
    bot: Bot,
    server: str,
    task_user_id: int,
    user_info: dict,
    stall_items: list[dict],
) -> None:
    planet_code = html.escape(str(user_info.get("planet_code", "-")))
    uid = html.escape(str(user_info.get("uid", "-")))
    prefix = f"stall:{server}:"
    matching_keys = [k for k in list(subscriptions_db.keys()) if k.startswith(prefix)]
    if not matching_keys:
        return

    for sub_key in matching_keys:
        query = sub_key[len(prefix) :]
        matched_entry = next((e for e in stall_items if query in e.get("name", "")), None)
        if not matched_entry:
            continue
        subs = subscriptions_db.get(sub_key)
        if not subs:
            continue
        remaining = []
        for sub_uid in subs:
            sub_info = users_db.get(str(sub_uid), {})
            if sub_uid == task_user_id or sub_info.get("is_banned"):
                remaining.append(sub_uid)
                continue
            await _send_notify_safe(
                bot,
                sub_uid,
                f"🔔 На прилавке появился товар «{html.escape(matched_entry['name'])}» "
                f"({matched_entry['count']} шт. × {matched_entry['price']})!\n"
                f"Звёздный код: <code>{planet_code}</code> | UID: <code>{uid}</code>",
            )
        if remaining:
            subscriptions_db[sub_key] = remaining
        else:
            subscriptions_db.pop(sub_key, None)


async def _worker_loop(bot: Bot) -> None:
    """Фоновый воркер: скачивает фото по file_id и обрабатывает через Gemini."""
    global _active_workers

    while True:
        task = await image_queue.get()
        _active_workers += 1
        try:
            uid_key = str(task.user_id)
            if users_db.get(uid_key, {}).get("is_banned"):
                continue

            buf = io.BytesIO()
            await bot.download(task.file_id, destination=buf)
            image_bytes = buf.getvalue()
            if len(image_bytes) > MAX_PHOTO_BYTES:
                await bot.send_message(task.chat_id, "Файл слишком большой (максимум 10 МБ).")
                continue

            screen_type, found_items, missing_items = await asyncio.wait_for(
                asyncio.to_thread(_recognize_items_sync, image_bytes),
                timeout=GEMINI_TIMEOUT_SECONDS,
            )

            user_info = users_db.get(uid_key, {})
            if user_info.get("is_banned"):
                continue

            if missing_items and ADMIN_IDS:
                spawn_bg(_notify_admins(bot, task, missing_items))

            server = user_info.get("server", "eu")
            db = get_server_db(server)

            shop = db.setdefault(uid_key, {"photos": [], "items": []})
            if task.save_photo and task.file_id not in shop["photos"]:
                if len(shop["photos"]) >= MAX_USER_PHOTOS:
                    await bot.send_message(
                        task.chat_id,
                        f"Достигнут лимит витрины ({MAX_USER_PHOTOS} фото). "
                        "Удалите витрину через «🏪 Моя витрина».",
                    )
                    continue
                shop["photos"].append(task.file_id)

            if screen_type == "stall":
                add_stall_to_server_db(server, uid_key, found_items)
                if found_items:
                    spawn_bg(notify_stall_subscribers(bot, server, task.user_id, user_info, found_items))
                    lines = [
                        f"• {x['name']} — {x['count']} шт. × {x['price']}"
                        for x in found_items
                    ]
                    await bot.send_message(
                        task.chat_id,
                        "Скриншот прилавка обработан! Добавлены товары:\n" + "\n".join(lines)[:3500],
                    )
                else:
                    await bot.send_message(task.chat_id, "На скриншоте прилавка не найдено товаров.")
                continue

            add_items_to_server_db(server, uid_key, found_items)

            if found_items:
                spawn_bg(notify_subscribers(bot, server, task.user_id, user_info, found_items))
                lang = user_info.get("lang", "ru")
                names = [get_item_name(item_id, lang) for item_id in found_items]
                items_str = ", ".join(names)[:3500]
                await bot.send_message(
                    task.chat_id,
                    f"Скриншот обработан! Предметы добавлены на вашу витрину:\n{items_str}",
                )
            else:
                await bot.send_message(
                    task.chat_id,
                    "На скриншоте не найдено совпадений со списком предметов.",
                )
        except Exception as e:
            logger.exception("Ошибка при обработке картинки через Gemini: %s", e)
            try:
                await bot.send_message(
                    task.chat_id,
                    "Произошла ошибка при обработке скриншота. Попробуйте позже.",
                )
            except Exception:
                pass
        finally:
            _active_workers -= 1
            if _user_queued_counts[task.user_id] > 0:
                _user_queued_counts[task.user_id] -= 1
            if _user_queued_counts[task.user_id] == 0:
                _user_queued_counts.pop(task.user_id, None)
            image_queue.task_done()


async def gemini_worker_task(bot: Bot) -> None:
    """Запускает пул фоновых воркеров для параллельной обработки скриншотов."""
    await asyncio.gather(*(_worker_loop(bot) for _ in range(GEMINI_CONCURRENCY)))
