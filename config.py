import json
import os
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

MSK = timezone(timedelta(hours=3))
DUMP_INTERVAL_SECONDS = 600  # 10 минут
MAX_USER_PHOTOS = 5

CATEGORIES = ("одежда", "предметы", "мебель")
CATEGORY_LABELS: dict[str, str] = {
    "одежда": "👗 Одежда",
    "предметы": "📦 Предметы",
    "мебель": "🛋️ Мебель",
}


def _normalize_item(name: str) -> str:
    return str(name).strip().lower().replace("ё", "е")


def load_items() -> dict[str, set[str]]:
    """Загружает игровые предметы из items.json по категориям."""
    by_category: dict[str, set[str]] = {cat: set() for cat in CATEGORIES}
    if not ITEMS_FILE.exists():
        return by_category
    with ITEMS_FILE.open("r", encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, list):
        by_category["предметы"] = {_normalize_item(x) for x in data if _normalize_item(x)}
        return by_category

    if isinstance(data, dict):
        for cat in CATEGORIES:
            items = data.get(cat, [])
            by_category[cat] = {_normalize_item(x) for x in items if _normalize_item(x)}
    return by_category


ITEMS_BY_CATEGORY: dict[str, set[str]] = load_items()
ITEMS_SET: set[str] = {item for items in ITEMS_BY_CATEGORY.values() for item in items}
ITEM_TO_CATEGORY: dict[str, str] = {
    item: cat for cat, items in ITEMS_BY_CATEGORY.items() for item in items
}


def add_item_to_category(category: str, name: str) -> None:
    """Добавляет предмет в выбранную категорию и сохраняет items.json."""
    normalized = _normalize_item(name)
    ITEMS_BY_CATEGORY[category].add(normalized)
    ITEMS_SET.add(normalized)
    ITEM_TO_CATEGORY[normalized] = category
    save_items_set()


def save_items_set() -> None:
    """Атомарно сохраняет предметы по категориям в db/items.json."""
    ITEMS_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {cat: sorted(ITEMS_BY_CATEGORY[cat]) for cat in CATEGORIES}
    tmp_path = ITEMS_FILE.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, ITEMS_FILE)
