import json
import os
import re
from datetime import timedelta, timezone
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
ADMIN_IDS: set[int] = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}

DB_DIR = BASE_DIR / "db"
USERS_FILE = DB_DIR / "users.json"
EU_DB_FILE = DB_DIR / "eu_db.json"
ASIA_DB_FILE = DB_DIR / "asia_db.json"
ITEMS_FILE = DB_DIR / "items.json"
SUBSCRIPTIONS_FILE = DB_DIR / "subscriptions.json"

MSK = timezone(timedelta(hours=3))
DUMP_INTERVAL_SECONDS = 600  # 10 минут
MAX_USER_PHOTOS = 10

CATEGORIES = ("одежда", "предметы", "мебель")
CATEGORY_LABELS: dict[str, str] = {
    "одежда": "Одежда",
    "предметы": "Предметы",
    "мебель": "Мебель",
}
VALID_LANGS = ("ru", "en")


_QUOTES_RE = re.compile(r'[«»"\']')


def normalize_text(text: str) -> str:
    return str(text).strip().lower().replace("ё", "е")


def strip_quotes(text: str) -> str:
    return _QUOTES_RE.sub("", text).strip()


ITEMS_DB: dict[str, dict] = {}
ITEMS_BY_CATEGORY: dict[str, set[str]] = {cat: set() for cat in CATEGORIES}
NAME_TO_ITEM_ID: dict[str, str] = {}
CLEAN_NAME_TO_ITEM_ID: dict[str, str] = {}
_next_item_id: int = 1


def _index_item(item_id: str, category: str, ru: str, en: str, price: int = 0) -> None:
    ITEMS_DB[item_id] = {"category": category, "ru": ru, "en": en, "price": price}
    ITEMS_BY_CATEGORY.setdefault(category, set()).add(item_id)
    if ru:
        NAME_TO_ITEM_ID[ru] = item_id
        clean_ru = strip_quotes(ru)
        if clean_ru:
            CLEAN_NAME_TO_ITEM_ID[clean_ru] = item_id
    if en:
        NAME_TO_ITEM_ID[en] = item_id
        clean_en = strip_quotes(en)
        if clean_en:
            CLEAN_NAME_TO_ITEM_ID[clean_en] = item_id


def load_items() -> None:
    """Загружает предметы с уникальными ID и ru/en названиями из db/items.json."""
    global _next_item_id
    ITEMS_DB.clear()
    for s in ITEMS_BY_CATEGORY.values():
        s.clear()
    NAME_TO_ITEM_ID.clear()
    CLEAN_NAME_TO_ITEM_ID.clear()
    _next_item_id = 1

    if not ITEMS_FILE.exists():
        return

    with ITEMS_FILE.open("r", encoding="utf-8") as f:
        data = json.load(f)

    # Новый формат: {"next_id": int, "items": {"1": {"category": ..., "ru": ..., "en": ...}}}
    if isinstance(data, dict) and "items" in data and isinstance(data["items"], dict):
        max_id = 0
        for item_id, info in data["items"].items():
            sid = str(item_id)
            cat = info.get("category", "предметы")
            if cat not in CATEGORIES:
                cat = "предметы"
            ru = normalize_text(info.get("ru", ""))
            en = normalize_text(info.get("en", "")) or ru
            try:
                price = int(info.get("price", 0))
            except (TypeError, ValueError):
                price = 0
            _index_item(sid, cat, ru, en, price)
            if sid.isdigit():
                max_id = max(max_id, int(sid))
        _next_item_id = max(int(data.get("next_id", 1)), max_id + 1)
        return

    # Миграция со старых форматов (list или {category: [names...]})
    if isinstance(data, list):
        for raw in data:
            name = normalize_text(raw)
            if name and name not in NAME_TO_ITEM_ID:
                _index_item(str(_next_item_id), "предметы", name, name)
                _next_item_id += 1
    elif isinstance(data, dict):
        for cat in CATEGORIES:
            for raw in data.get(cat, []):
                name = normalize_text(raw)
                if name and name not in NAME_TO_ITEM_ID:
                    _index_item(str(_next_item_id), cat, name, name)
                    _next_item_id += 1


def get_item_name(item_id: str, lang: str = "ru") -> str:
    """Возвращает название предмета по его ID на выбранном языке ('ru' или 'en')."""
    info = ITEMS_DB.get(item_id)
    if not info:
        return item_id
    return info.get(lang) or info.get("ru") or info.get("en") or item_id


def get_item_price(item_id: str) -> int:
    """Возвращает цену предмета по его ID."""
    info = ITEMS_DB.get(item_id)
    if not info:
        return 0
    return int(info.get("price", 0))


def add_item(category: str, ru_name: str, en_name: str, price: int = 0) -> str:
    """Создаёт предмет с гарантированно уникальным ID в памяти (дамп по расписанию)."""
    global _next_item_id
    while str(_next_item_id) in ITEMS_DB:
        _next_item_id += 1
    item_id = str(_next_item_id)
    _next_item_id += 1

    ru = normalize_text(ru_name)
    en = normalize_text(en_name) or ru
    _index_item(item_id, category, ru, en, price)
    return item_id


def remove_item(item_id: str) -> dict | None:
    """Удаляет предмет по ID из памяти и поисковых индексов."""
    info = ITEMS_DB.pop(item_id, None)
    if not info:
        return None
    ITEMS_BY_CATEGORY.get(info.get("category", ""), set()).discard(item_id)
    for key in (info.get("ru", ""), info.get("en", "")):
        if key:
            if NAME_TO_ITEM_ID.get(key) == item_id:
                NAME_TO_ITEM_ID.pop(key, None)
            clean_key = strip_quotes(key)
            if clean_key and CLEAN_NAME_TO_ITEM_ID.get(clean_key) == item_id:
                CLEAN_NAME_TO_ITEM_ID.pop(clean_key, None)
    return info


def get_items_payload() -> dict:
    return {
        "next_id": _next_item_id,
        "items": ITEMS_DB,
    }


def save_items_set() -> None:
    """Атомарно сохраняет предметы и next_id в db/items.json."""
    ITEMS_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = get_items_payload()
    tmp_path = ITEMS_FILE.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, ITEMS_FILE)


load_items()
