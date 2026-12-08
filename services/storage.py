import asyncio
import json
import logging
import os
from datetime import datetime
from pathlib import Path

from config import (
    ASIA_DB_FILE,
    DUMP_INTERVAL_SECONDS,
    EU_DB_FILE,
    MSK,
    USERS_FILE,
    save_items_set,
)

logger = logging.getLogger(__name__)

# Словари в памяти
users_db: dict[str, dict] = {}
eu_db: dict[str, dict] = {}
asia_db: dict[str, dict] = {}


def _load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _dump_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, path)


def load_all() -> None:
    """Загружает все базы данных из JSON-файлов в память."""
    users_db.update(_load_json(USERS_FILE))
    eu_db.update(_load_json(EU_DB_FILE))
    asia_db.update(_load_json(ASIA_DB_FILE))
    logger.info(
        "БД загружены: users=%d, eu=%d, asia=%d",
        len(users_db),
        len(eu_db),
        len(asia_db),
    )


def has_profile(user_id: int | str) -> bool:
    """Проверяет, настроил ли пользователь игровой профиль."""
    user = users_db.get(str(user_id))
    return bool(user and user.get("server"))


def dump_all() -> None:
    """Сохраняет все словари из памяти на диск."""
    _dump_json(USERS_FILE, users_db)
    _dump_json(EU_DB_FILE, eu_db)
    _dump_json(ASIA_DB_FILE, asia_db)
    save_items_set()
    logger.info("Дамп всех БД выполнен успешно.")


def get_server_db(server: str) -> dict[str, dict]:
    """Возвращает словарь витрин для выбранного сервера ('eu' или 'asia')."""
    return asia_db if server == "asia" else eu_db


async def periodic_dump_task() -> None:
    """Каждые 10 минут дампит все словари в JSON."""
    while True:
        await asyncio.sleep(DUMP_INTERVAL_SECONDS)
        try:
            dump_all()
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
            _dump_json(EU_DB_FILE, eu_db)
            last_eu_reset_date = today
            logger.info("Европейская БД сброшена (08:00 МСК).")

        if now.hour == 1 and now.minute == 0 and last_asia_reset_date != today:
            asia_db.clear()
            _dump_json(ASIA_DB_FILE, asia_db)
            last_asia_reset_date = today
            logger.info("Азиатская БД сброшена (01:00 МСК).")

        await asyncio.sleep(30)
