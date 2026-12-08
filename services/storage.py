import asyncio
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path

from config import (
    ADMIN_IDS,
    ASIA_DB_FILE,
    DUMP_INTERVAL_SECONDS,
    EU_DB_FILE,
    ITEMS_DB,
    ITEMS_FILE,
    MSK,
    NAME_TO_ITEM_ID,
    SUBSCRIPTIONS_FILE,
    USERS_FILE,
    get_items_payload,
    normalize_text,
    remove_item,
    save_items_set,
)

logger = logging.getLogger(__name__)

# Словари в памяти: прямая БД (user_id -> витрина) и обратная БД (предмет -> [user_id, ...])
users_db: dict[str, dict] = {}
eu_db: dict[str, dict] = {}
asia_db: dict[str, dict] = {}
eu_items_db: dict[str, list[str]] = {}
asia_items_db: dict[str, list[str]] = {}
eu_stall_db: dict[str, list[str]] = {}
asia_stall_db: dict[str, list[str]] = {}
subscriptions_db: dict[str, list[int]] = {}
pending_fake_checks: dict[tuple[str, str, str], dict] = {}
hidden_shops: dict[str, set[str]] = {}
cache_version: int = 0


def bump_cache_version() -> None:
    global cache_version
    cache_version += 1


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)


def _dump_json(path: Path, data: dict) -> None:
    _write_text_atomic(path, json.dumps(data, ensure_ascii=False, separators=(",", ":")))


async def _dump_json_async(path: Path, data: dict) -> None:
    text = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    await asyncio.to_thread(_write_text_atomic, path, text)


def _sync_items_db(
    shop_db: dict[str, dict],
    items_db: dict[str, list[str]],
    stall_db: dict[str, list[str]],
) -> None:
    """Синхронизирует обратные БД (предметы и прилавок) по прямой БД."""
    items_db.clear()
    stall_db.clear()
    for owner_id, shop in shop_db.items():
        migrated_ids = []
        for raw_item in shop.get("items", []):
            sid = str(raw_item)
            if sid not in ITEMS_DB:
                sid = NAME_TO_ITEM_ID.get(normalize_text(sid), "")
            if sid and sid in ITEMS_DB:
                if sid not in migrated_ids:
                    migrated_ids.append(sid)
                owners = items_db.setdefault(sid, [])
                if owner_id not in owners:
                    owners.append(owner_id)
        shop["items"] = migrated_ids

        for entry in shop.get("stall", []):
            sname = normalize_text(entry.get("name", ""))
            if sname:
                owners = stall_db.setdefault(sname, [])
                if owner_id not in owners:
                    owners.append(owner_id)


def load_all() -> None:
    """Загружает БД из JSON-файлов и строит обратные словари в памяти."""
    users_db.update(_load_json(USERS_FILE))
    eu_db.update(_load_json(EU_DB_FILE))
    asia_db.update(_load_json(ASIA_DB_FILE))
    subscriptions_db.update(_load_json(SUBSCRIPTIONS_FILE))
    _sync_items_db(eu_db, eu_items_db, eu_stall_db)
    _sync_items_db(asia_db, asia_items_db, asia_stall_db)

    logger.info(
        "БД загружены: users=%d, eu=%d (items=%d), asia=%d (items=%d)",
        len(users_db),
        len(eu_db),
        len(eu_items_db),
        len(asia_db),
        len(asia_items_db),
    )


def has_profile(user_id: int | str) -> bool:
    """Проверяет, настроил ли пользователь игровой профиль."""
    user = users_db.get(str(user_id))
    return bool(user and user.get("server"))


SHOWCASE_REQUIRED_SECONDS = 3 * 86400


def touch_user_showcase(user_id: int | str) -> None:
    """Обновляет время последней выкладки витрины пользователем."""
    user = users_db.get(str(user_id))
    if user is not None:
        user["last_showcase_ts"] = time.time()


def can_browse_showcases(user_id: int | str) -> bool:
    """Проверяет, выкладывал ли пользователь витрину за последние 3 дня."""
    if int(user_id) in ADMIN_IDS:
        return True
    user = users_db.get(str(user_id))
    if not user:
        return False
    ts = user.get("last_showcase_ts")
    if ts is None:
        user["last_showcase_ts"] = time.time()
        return True
    return (time.time() - float(ts)) <= SHOWCASE_REQUIRED_SECONDS


def dump_all() -> None:
    """Сохраняет прямые словари из памяти на диск."""
    _dump_json(USERS_FILE, users_db)
    _dump_json(EU_DB_FILE, eu_db)
    _dump_json(ASIA_DB_FILE, asia_db)
    _dump_json(SUBSCRIPTIONS_FILE, subscriptions_db)
    save_items_set()
    logger.info("Дамп всех БД выполнен успешно.")


async def dump_all_async() -> None:
    """Сериализует БД и асинхронно записывает на диск в отдельном потоке."""
    snapshots = [
        (USERS_FILE, json.dumps(users_db, ensure_ascii=False, separators=(",", ":"))),
        (EU_DB_FILE, json.dumps(eu_db, ensure_ascii=False, separators=(",", ":"))),
        (ASIA_DB_FILE, json.dumps(asia_db, ensure_ascii=False, separators=(",", ":"))),
        (SUBSCRIPTIONS_FILE, json.dumps(subscriptions_db, ensure_ascii=False, separators=(",", ":"))),
        (ITEMS_FILE, json.dumps(get_items_payload(), ensure_ascii=False, separators=(",", ":"))),
    ]

    def _write_all() -> None:
        for path, text in snapshots:
            _write_text_atomic(path, text)

    await asyncio.to_thread(_write_all)
    logger.info("Дамп всех БД выполнен успешно.")


def get_server_db(server: str) -> dict[str, dict]:
    """Возвращает прямую БД витрин (user_id -> витрина) для сервера ('eu' или 'asia')."""
    return asia_db if server == "asia" else eu_db


def get_server_items_db(server: str) -> dict[str, list[str]]:
    """Возвращает обратную БД предметов (предмет -> [user_id, ...]) для сервера."""
    return asia_items_db if server == "asia" else eu_items_db


def get_server_stall_db(server: str) -> dict[str, list[str]]:
    """Возвращает обратную БД прилавка (название -> [user_id, ...]) для сервера."""
    return asia_stall_db if server == "asia" else eu_stall_db


def add_items_to_server_db(server: str, user_id: str, items: list[str]) -> None:
    """Добавляет предметы в прямую и обратную БД для указанного пользователя."""
    shop = get_server_db(server).setdefault(user_id, {"photos": [], "items": []})
    items_db = get_server_items_db(server)
    for item in items:
        if item not in shop["items"]:
            shop["items"].append(item)
        owners = items_db.setdefault(item, [])
        if user_id not in owners:
            owners.append(user_id)
    touch_user_showcase(user_id)
    bump_cache_version()


def add_stall_to_server_db(server: str, user_id: str, stall_items: list[dict]) -> None:
    """Добавляет товары прилавка в прямую и обратную БД для указанного пользователя."""
    shop = get_server_db(server).setdefault(user_id, {"photos": [], "items": []})
    stall_list = shop.setdefault("stall", [])
    stall_db = get_server_stall_db(server)
    for entry in stall_items:
        sname = normalize_text(entry.get("name", ""))
        if not sname:
            continue
        count = max(1, int(entry.get("count", 1)))
        price = max(0, int(entry.get("price", 0)))
        existing = next((x for x in stall_list if normalize_text(x.get("name", "")) == sname), None)
        if existing:
            existing["count"] = count
            existing["price"] = price
        else:
            stall_list.append({"name": sname, "count": count, "price": price})
        owners = stall_db.setdefault(sname, [])
        if user_id not in owners:
            owners.append(user_id)
    touch_user_showcase(user_id)
    bump_cache_version()


def remove_item_from_showcase(server: str, user_id: str, item_id: str) -> bool:
    """Удаляет один предмет из витрины пользователя в прямой и обратной БД."""
    shop = get_server_db(server).get(user_id)
    removed = False
    if shop and item_id in shop.get("items", []):
        shop["items"].remove(item_id)
        removed = True

    items_db = get_server_items_db(server)
    owners = items_db.get(item_id)
    if owners and user_id in owners:
        owners.remove(user_id)
        if not owners:
            items_db.pop(item_id, None)
        removed = True

    if removed:
        bump_cache_version()
    return removed


def remove_stall_item_from_showcase(server: str, user_id: str, sname: str) -> bool:
    """Удаляет товар с прилавка пользователя."""
    shop = get_server_db(server).get(user_id)
    if not shop or not shop.get("stall"):
        return False
    norm = normalize_text(sname)
    before = len(shop["stall"])
    shop["stall"] = [x for x in shop["stall"] if normalize_text(x.get("name", "")) != norm]
    removed = len(shop["stall"]) < before
    if removed:
        stall_db = get_server_stall_db(server)
        owners = stall_db.get(norm)
        if owners and user_id in owners:
            owners.remove(user_id)
            if not owners:
                stall_db.pop(norm, None)
        bump_cache_version()
    return removed


def remove_user_showcase(server: str, user_id: str) -> bool:
    """Удаляет витрину пользователя из прямой и обратных БД."""
    removed = get_server_db(server).pop(user_id, None)
    if removed is None:
        return False
    items_db = get_server_items_db(server)
    for item in removed.get("items", []):
        owners = items_db.get(item)
        if owners and user_id in owners:
            owners.remove(user_id)
            if not owners:
                del items_db[item]
    stall_db = get_server_stall_db(server)
    for entry in removed.get("stall", []):
        sname = normalize_text(entry.get("name", ""))
        owners = stall_db.get(sname)
        if owners and user_id in owners:
            owners.remove(user_id)
            if not owners:
                del stall_db[sname]
    bump_cache_version()
    return True


def delete_item_from_db(item_id: str) -> dict | None:
    """Полностью удаляет предмет из базы предметов, всех витрин, подписок и жалоб."""
    info = remove_item(item_id)
    if not info:
        return None
    for server in ("eu", "asia"):
        for shop in get_server_db(server).values():
            items = shop.get("items", [])
            if item_id in items:
                shop["items"] = [iid for iid in items if iid != item_id]
        get_server_items_db(server).pop(item_id, None)
        subscriptions_db.pop(f"{server}:{item_id}", None)
        for k in [k for k in pending_fake_checks if k[0] == server and k[1] == item_id]:
            pending_fake_checks.pop(k, None)
    bump_cache_version()
    return info


def is_subscribed(server: str, item_id: str, user_id: int) -> bool:
    return user_id in subscriptions_db.get(f"{server}:{item_id}", [])


def toggle_subscription(server: str, item_id: str, user_id: int) -> bool:
    """Переключает подписку на уведомление о появлении предмета. Возвращает новое состояние."""
    key = f"{server}:{item_id}"
    subs = subscriptions_db.setdefault(key, [])
    if user_id in subs:
        subs.remove(user_id)
        if not subs:
            subscriptions_db.pop(key, None)
        return False
    subs.append(user_id)
    return True


def hide_shop_for_viewer(server: str, viewer_id: int, owner_id: str) -> None:
    """Скрывает витрину owner_id из просмотра для пользователя viewer_id до сброса сервера."""
    hidden_shops.setdefault(f"{server}:{viewer_id}", set()).add(owner_id)


def add_stall_subscription(server: str, query: str, user_id: int) -> bool:
    """Подписывает пользователя на появление товара на прилавке по подстроке."""
    key = f"stall:{server}:{normalize_text(query)}"
    subs = subscriptions_db.setdefault(key, [])
    if user_id in subs:
        return False
    subs.append(user_id)
    return True


async def periodic_dump_task() -> None:
    """Каждые 10 минут дампит все словари в JSON."""
    while True:
        await asyncio.sleep(DUMP_INTERVAL_SECONDS)
        try:
            await dump_all_async()
        except Exception as e:
            logger.exception("Ошибка при периодическом дампе БД: %s", e)


async def daily_reset_task() -> None:
    """Сбрасывает EU-базу в 08:00 МСК и Asia-базу в 01:00 МСК."""
    last_eu_reset_date = None
    last_asia_reset_date = None

    while True:
        now = datetime.now(MSK)
        today = now.date()

        if now.hour == 8 and now.minute == 0 and last_eu_reset_date != today:
            eu_db.clear()
            eu_items_db.clear()
            eu_stall_db.clear()
            for k in [k for k in pending_fake_checks if k[0] == "eu"]:
                pending_fake_checks.pop(k, None)
            for k in [k for k in hidden_shops if k.startswith("eu:")]:
                hidden_shops.pop(k, None)
            bump_cache_version()
            await _dump_json_async(EU_DB_FILE, eu_db)
            last_eu_reset_date = today
            logger.info("Европейская БД сброшена (08:00 МСК).")

        if now.hour == 1 and now.minute == 0 and last_asia_reset_date != today:
            asia_db.clear()
            asia_items_db.clear()
            asia_stall_db.clear()
            for k in [k for k in pending_fake_checks if k[0] == "asia"]:
                pending_fake_checks.pop(k, None)
            for k in [k for k in hidden_shops if k.startswith("asia:")]:
                hidden_shops.pop(k, None)
            bump_cache_version()
            await _dump_json_async(ASIA_DB_FILE, asia_db)
            last_asia_reset_date = today
            logger.info("Азиатская БД сброшена (01:00 МСК).")

        await asyncio.sleep(30)
