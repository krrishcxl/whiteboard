import asyncio
from collections import defaultdict
from typing import Any


# Internal message: who can open a board, or what they may do, changed, so connections must recheck access
ACCESS_CHANGED = "access.changed"
# Sent on to browsers, which then fetch the comments again
COMMENTS_CHANGED = "comments.changed"


class PubSub:
    def __init__(self) -> None:
        self._subs: defaultdict[str, list[asyncio.Queue]] = defaultdict(list)

    def subscribe(self, whiteboard_id: str) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue()
        self._subs[whiteboard_id].append(q)
        return q

    def unsubscribe(self, whiteboard_id: str, q: asyncio.Queue) -> None:
        try:
            self._subs[whiteboard_id].remove(q)
        except ValueError:
            pass
        if whiteboard_id in self._subs and not self._subs[whiteboard_id]:
            del self._subs[whiteboard_id]

    async def publish(self, whiteboard_id: str, message: Any) -> None:
        for q in list(self._subs.get(whiteboard_id, [])):
            await q.put(message)

    async def publish_all(self, message: Any) -> None:
        """Send to every open board, e.g. when an account is signed out or turned off."""
        for whiteboard_id in list(self._subs):
            await self.publish(whiteboard_id, message)


pubsub = PubSub()
