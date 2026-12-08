import html
import json
import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DB_DIR = BASE_DIR / "db"
HTML_FILE = DB_DIR / ""
ITEMS_FILE = DB_DIR / "items.json"

CLOTHING_KEYWORDS = (
    "платье", "юбк", "брюк", "штан", "шорт", "рубаш", "футболк", "куртк",
    "пальто", "свитер", "кофт", "толстовк", "худи", "шапк", "берет", "шляп",
    "кепк", "очк", "ботин", "сапог", "туфл", "кроссов", "кед", "носк",
    "перчат", "шарф", "рюкзак", "сумк", "костюм", "комбинезон", "ободок",
    "бант", "заколк", "серьг", "колгот", "чулк", "жилет", "кардиган", "блуз",
    "топ", "майк", "пиджак", "плащ", "накидк", "галстук", "ремень", "пояс",
    "dress", "skirt", "pants", "trousers", "shorts", "shirt", "t-shirt",
    "jacket", "coat", "sweater", "hoodie", "hat", "cap", "beret", "glasses",
    "boots", "shoes", "sneakers", "socks", "gloves", "scarf", "backpack",
    "bag", "suit", "outfit", "cardigan", "vest", "sandals", "beanie",
    "headband", "earrings", "blouse", "tie", "belt", "stockings", "apron",
)

FURNITURE_KEYWORDS = (
    "стол", "стул", "кресл", "диван", "кроват", "шкаф", "полк", "тумб",
    "ламп", "люстр", "торшер", "светильник", "ковер", "ковёр", "штор",
    "зеркал", "обогреватель", "кондиционер", "холодильник", "плита", "печь",
    "раковин", "ванн", "душ", "часы", "картин", "ваза", "горшок", "фонарь",
    "скам", "забор", "ворот", "арка", "беседк", "качел", "фонтан", "стату",
    "table", "chair", "armchair", "sofa", "couch", "bed", "cabinet", "shelf",
    "lamp", "light", "chandelier", "rug", "carpet", "curtain", "mirror",
    "heater", "ac", "fridge", "stove", "oven", "sink", "bath", "clock",
    "painting", "vase", "lantern", "bench", "fence", "gate", "arch",
)


def normalize_text(text: str) -> str:
    return html.unescape(text).strip().lower().replace("ё", "е")


def detect_category(ru: str, en: str, dts: list[str]) -> str:
    combined = f"{ru} {en}"
    if any(k in combined for k in CLOTHING_KEYWORDS):
        return "одежда"
    if any(k in combined for k in FURNITURE_KEYWORDS):
        return "мебель"
    if "Одежда и мебель" in dts or "Обустройство планеты" in dts:
        return "мебель"
    return "предметы"


def main() -> None:
    if not HTML_FILE.exists():
        raise FileNotFoundError(f"Файл не найден: {HTML_FILE}")

    text = HTML_FILE.read_text(encoding="utf-8", errors="ignore")
    articles = re.findall(r"<article\b.*?</article>", text, re.S)

    items: dict[str, dict] = {}
    seen_names: set[str] = set()
    next_id = 1

    for article in articles:
        h3 = re.search(r"<h3[^>]*>(.*?)</h3>", article, re.S)
        p = re.search(r'<p class="text-xs text-muted"[^>]*>(.*?)</p>', article, re.S)
        if not h3:
            continue

        ru = normalize_text(re.sub(r"<[^>]+>", "", h3.group(1)))
        en = normalize_text(re.sub(r"<[^>]+>", "", p.group(1))) if p else ru
        if not en:
            en = ru
        if not ru or (ru in seen_names and en in seen_names):
            continue

        dt_dd = re.findall(r"<dt>(.*?)</dt><dd>.*?>(\d+)\s*</span></dd>", article, re.S)
        dts = [html.unescape(dt).strip() for dt, _ in dt_dd]
        shop_prices = [int(pr) for dt, pr in dt_dd if html.unescape(dt).strip() != "Для поручений"]
        all_prices = [int(pr) for _, pr in dt_dd]
        price = max(shop_prices) if shop_prices else (max(all_prices) if all_prices else 0)

        category = detect_category(ru, en, dts)
        items[str(next_id)] = {
            "category": category,
            "ru": ru,
            "en": en,
            "price": price,
        }
        seen_names.add(ru)
        seen_names.add(en)
        next_id += 1

    payload = {"next_id": next_id, "items": items}
    tmp_path = ITEMS_FILE.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, ITEMS_FILE)

    counts = {"одежда": 0, "мебель": 0, "предметы": 0}
    for info in items.values():
        counts[info["category"]] += 1
    print(f"Готово! Всего: {len(items)}, по категориям: {counts}")


if __name__ == "__main__":
    main()
