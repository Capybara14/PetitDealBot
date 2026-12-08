import time
from collections import defaultdict, deque

from aiogram import BaseMiddleware

from config import ADMIN_IDS
from services.storage import users_db


class AntiSpamMiddleware(BaseMiddleware):
    """Ограничивает частоту запросов от обычных пользователей."""

    def __init__(self, limit: int = 60, window: int = 60):
        self.limit = limit
        self.window = window
        self.history: dict[int, deque[float]] = defaultdict(deque)
        self._calls = 0

    async def __call__(self, handler, event, data: dict):
        user = data.get("event_from_user")
        if not user or user.is_bot or user.id in ADMIN_IDS:
            return await handler(event, data)

        now = time.monotonic()
        self._calls += 1
        if self._calls >= 500:
            self._calls = 0
            stale = [uid for uid, dq in self.history.items() if not dq or now - dq[-1] > self.window]
            for uid in stale:
                del self.history[uid]

        timestamps = self.history[user.id]
        while timestamps and now - timestamps[0] > self.window:
            timestamps.popleft()

        if len(timestamps) >= self.limit:
            if getattr(event, "callback_query", None):
                try:
                    await event.callback_query.answer("Слишком быстро, подождите пару секунд.")
                except Exception:
                    pass
            return

        timestamps.append(now)
        return await handler(event, data)


async def ban_middleware(handler, event, data: dict):
    """Игнорирует все апдейты от заблокированных пользователей."""
    user = data.get("event_from_user")
    if user and user.id not in ADMIN_IDS:
        if users_db.get(str(user.id), {}).get("is_banned"):
            return
    return await handler(event, data)
