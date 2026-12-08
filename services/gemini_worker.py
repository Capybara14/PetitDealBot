import asyncio
import html
import json
import logging
import time
from collections import defaultdict
from dataclasses import dataclass

from aiogram import Bot
from google import genai
from google.genai import types

from config import ADMIN_IDS, GEMINI_API_KEY, GEMINI_MODEL, ITEMS_SET, MAX_USER_PHOTOS
from services.storage import get_server_db, users_db

logger = logging.getLogger(__name__)
MAX_QUEUE_SIZE = 50
MAX_USER_QUEUED = 5
MAX_MISSING_ITEMS = 20
MAX_ITEM_NAME_LEN = 60
GEMINI_REQUEST_TIMEOUT_MS = 45_000
GEMINI_TIMEOUT_SECONDS = 160


@dataclass
class ImageTask:
    user_id: int
    chat_id: int
    username: str
    file_id: str
    image_bytes: bytes


image_queue: asyncio.Queue[ImageTask] = asyncio.Queue(maxsize=MAX_QUEUE_SIZE)
_user_queued_counts: dict[int, int] = defaultdict(int)
_is_processing = False
_genai_client: genai.Client | None = None


def is_worker_busy() -> bool:
    """Возвращает True, если сейчас обрабатывается картинка или очередь не пуста."""
    return _is_processing or not image_queue.empty()


def get_queue_position() -> int:
    """Возвращает примерную позицию новой задачи в очереди."""
    return image_queue.qsize() + (1 if _is_processing else 0)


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


def _recognize_items_sync(image_bytes: bytes) -> tuple[list[str], list[str]]:
    """Синхронный вызов Gemini API: возвращает (найденные_в_базе, отсутствующие_в_базе)."""
    global _genai_client
    items_list_text = "\n".join(f"- {item}" for item in sorted(ITEMS_SET))
    prompt = (
        "Ты помощник для игры Petit Planet. "
        "Посмотри на присланный скриншот ежедневного магазина. "
        "Ниже дан текущий список известных игровых предметов:\n"
        f"{items_list_text}\n\n"
        "Найди на картинке ВСЕ игровые предметы (одежду, декор, мебель, ресурсы и т.д.), "
        "как из списка, так и те, которых в списке нет. "
        "ИСКЛЮЧЕНИЕ: полностью игнорируй предметы «молоко», «яйцо» и «мясо» — не включай их в ответ. "
        "Если предмет есть в списке, используй его точное название из списка. "
        "Верни ТОЛЬКО JSON-массив строк с названиями всех найденных предметов. "
        "Если ничего не найдено, верни []."
    )

    response = None
    last_err = None
    for attempt in range(3):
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
            logger.warning("Попытка %d/3 Gemini API не удалась: %s", attempt + 1, e)
            if attempt < 2:
                time.sleep(3)
    if response is None:
        raise last_err

    text = (response.text or "").strip()
    start = text.find("[")
    end = text.rfind("]")
    if start != -1 and end != -1 and end > start:
        try:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, list):
                excluded = {"молоко", "яйцо", "мясо"}
                matched = []
                missing = []
                for x in parsed:
                    name = str(x).strip().lower().replace("ё", "е")
                    if not name or name in excluded:
                        continue
                    if name in ITEMS_SET:
                        matched.append(name)
                    elif len(missing) < MAX_MISSING_ITEMS:
                        missing.append(name[:MAX_ITEM_NAME_LEN])
                return matched, missing
        except json.JSONDecodeError:
            pass

    return [item for item in ITEMS_SET if item.lower() in text.lower()], []


async def gemini_worker_task(bot: Bot) -> None:
    """Фоновый воркер: обрабатывает строго по 1 картинке за раз из очереди."""
    global _is_processing

    while True:
        task = await image_queue.get()
        _is_processing = True
        try:
            found_items, missing_items = await asyncio.wait_for(
                asyncio.to_thread(_recognize_items_sync, task.image_bytes),
                timeout=GEMINI_TIMEOUT_SECONDS,
            )

            uid_key = str(task.user_id)
            user_info = users_db.get(uid_key, {})
            if user_info.get("is_banned"):
                continue

            if missing_items and ADMIN_IDS:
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

            server = user_info.get("server", "eu")
            db = get_server_db(server)

            shop = db.setdefault(uid_key, {"photos": [], "items": []})
            if task.file_id not in shop["photos"]:
                if len(shop["photos"]) >= MAX_USER_PHOTOS:
                    await bot.send_message(
                        task.chat_id,
                        f"Достигнут лимит витрины ({MAX_USER_PHOTOS} фото). "
                        "Удалите витрину через «📸 Добавить витрину».",
                    )
                    continue
                shop["photos"].append(task.file_id)
            for item in found_items:
                if item not in shop["items"]:
                    shop["items"].append(item)

            if found_items:
                items_str = ", ".join(found_items)[:3500]
                await bot.send_message(
                    task.chat_id,
                    f"Скриншот обработан и добавлен в вашу витрину ({server.upper()})!\n"
                    f"Найденные предметы: {items_str}",
                )
            else:
                await bot.send_message(
                    task.chat_id,
                    f"Скриншот добавлен в вашу витрину ({server.upper()}), "
                    "но совпадений со списком предметов не найдено.",
                )
        except Exception as e:
            logger.exception("Ошибка при обработке картинки через Gemini: %s", e)
            await bot.send_message(
                task.chat_id,
                "Произошла ошибка при обработке скриншота. Попробуйте позже.",
            )
        finally:
            _is_processing = False
            if _user_queued_counts[task.user_id] > 0:
                _user_queued_counts[task.user_id] -= 1
            if _user_queued_counts[task.user_id] == 0:
                _user_queued_counts.pop(task.user_id, None)
            image_queue.task_done()
