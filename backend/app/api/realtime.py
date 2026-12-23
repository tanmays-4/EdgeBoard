"""WebSocket fan-out of live match updates.

Protocol (server -> client, JSON):
  {"type": "snapshot", "matches": [MatchOut...]}   on connect: everything live now
  {"type": "update",   "matches": [MatchOut...]}   whenever the poller sees a change
  {"type": "events",   "match_id": N, "events": [MatchEvent...]}   a live timeline changed
  {"type": "ping"}                                   every 25 s to keep proxies from idling out
Clients filter by sport/date themselves; the payloads are small (changed rows only).
"""

from __future__ import annotations

import asyncio
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.api.schemas import match_out
from app.core.db import session_factory
from app.data.schema import Match

log = logging.getLogger(__name__)
router = APIRouter()


class LiveHub:
    """Tracks open sockets and broadcasts JSON messages to all of them."""

    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    @property
    def count(self) -> int:
        return len(self._clients)

    async def add(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.add(ws)

    async def remove(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    async def broadcast(self, message: dict) -> None:
        """Send to every client; drop any socket that errors."""
        async with self._lock:
            clients = list(self._clients)
        dead = []
        for ws in clients:
            try:
                await ws.send_json(message)
            except Exception:  # noqa: BLE001 - any send failure means the client is gone
                dead.append(ws)
        for ws in dead:
            await self.remove(ws)


hub = LiveHub()


async def broadcast_matches(rows: list[Match]) -> None:
    """Serialise changed rows and push them as one 'update' message."""
    if rows and hub.count:
        await hub.broadcast({"type": "update", "matches": [match_out(m).model_dump(mode="json") for m in rows]})


async def broadcast_events(match_id: int, events: list[dict]) -> None:
    """Push a live match's full (small) timeline after it changes."""
    if hub.count:
        await hub.broadcast({"type": "events", "match_id": match_id, "events": events})


@router.websocket("/ws/live")
async def live_socket(ws: WebSocket) -> None:
    """Accept a client, send the current live snapshot, then keep the socket open."""
    await ws.accept()
    await hub.add(ws)
    try:
        async with session_factory()() as s:
            rows = (await s.scalars(select(Match).where(Match.state == "live"))).unique().all()
            await ws.send_json({"type": "snapshot", "matches": [match_out(m).model_dump(mode="json") for m in rows]})
        while True:
            try:
                await asyncio.wait_for(ws.receive_text(), timeout=25)
            except TimeoutError:
                await ws.send_json({"type": "ping"})
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001
        log.debug("websocket closed: %s", exc)
    finally:
        await hub.remove(ws)


# --------------------------------------------------------------------------- odds channel
class OddsHub:
    """Per-match subscribers for /ws/odds/{match_id}."""

    def __init__(self) -> None:
        self._subs: dict[int, set[WebSocket]] = {}
        self._lock = asyncio.Lock()

    @property
    def count(self) -> int:
        return sum(len(v) for v in self._subs.values())

    def watching(self, match_id: int) -> bool:
        return bool(self._subs.get(match_id))

    async def add(self, match_id: int, ws: WebSocket) -> None:
        async with self._lock:
            self._subs.setdefault(match_id, set()).add(ws)

    async def remove(self, match_id: int, ws: WebSocket) -> None:
        async with self._lock:
            self._subs.get(match_id, set()).discard(ws)

    async def send(self, match_id: int, message: dict) -> None:
        async with self._lock:
            clients = list(self._subs.get(match_id, ()))
        for ws in clients:
            try:
                await ws.send_json(message)
            except Exception:  # noqa: BLE001
                await self.remove(match_id, ws)


odds_hub = OddsHub()


async def broadcast_odds(match_ids: set[int]) -> None:
    """Push the refreshed board + candidates to clients watching these matches."""
    from app.scoring.service import odds_summary

    targets = [mid for mid in match_ids if odds_hub.watching(mid)]
    if not targets:
        return
    async with session_factory()() as s:
        for mid in targets:
            await odds_hub.send(mid, {"type": "odds", **await odds_summary(s, mid)})


@router.websocket("/ws/odds/{match_id}")
async def odds_socket(ws: WebSocket, match_id: int) -> None:
    """Board for one match on connect, then a push whenever its odds or bet scores change."""
    from app.scoring.service import odds_summary

    await ws.accept()
    await odds_hub.add(match_id, ws)
    try:
        async with session_factory()() as s:
            await ws.send_json({"type": "odds", **await odds_summary(s, match_id)})
        while True:
            try:
                await asyncio.wait_for(ws.receive_text(), timeout=25)
            except TimeoutError:
                await ws.send_json({"type": "ping"})
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001
        log.debug("odds websocket closed: %s", exc)
    finally:
        await odds_hub.remove(match_id, ws)


# --------------------------------------------------------------------------- picks channel
picks_hub = LiveHub()


async def broadcast_picks(message: dict) -> None:
    """Agent runs, bets placed/settled, parlays built, candidate changes -> /ws/picks clients refresh."""
    if picks_hub.count:
        await picks_hub.broadcast(message)


@router.websocket("/ws/picks")
async def picks_socket(ws: WebSocket) -> None:
    """Event stream for the Picks, Parlays and Wallet pages."""
    await ws.accept()
    await picks_hub.add(ws)
    try:
        await ws.send_json({"type": "hello"})
        while True:
            try:
                await asyncio.wait_for(ws.receive_text(), timeout=25)
            except TimeoutError:
                await ws.send_json({"type": "ping"})
    except WebSocketDisconnect:
        pass
    except Exception as exc:  # noqa: BLE001
        log.debug("picks websocket closed: %s", exc)
    finally:
        await picks_hub.remove(ws)
