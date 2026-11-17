"""Change events for every open browser: a per-app bus, and a watcher that notices the model file change on disk.

Routes run in worker threads; subscribers are async generators on an event loop. ``publish`` hands each event to
each subscriber's queue with ``loop.call_soon_threadsafe`` on the loop that subscriber runs on, so it may be called
from any thread (also under the app lock: it never blocks).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

from eaedit.ui.schemas import Event, EventType

log = logging.getLogger(__name__)

#: Events a subscriber may fall behind by before it is dropped (its browser reconnects and reloads).
QUEUE_LIMIT = 1000
#: Seconds between two looks at each model file.
STALE_INTERVAL = 2.0
#: Seconds a dropped author stream still counts as attached: a browser reconnecting is never seen as gone.
AUTHOR_GRACE_S = 10.0


@dataclass(eq=False)
class _Subscriber:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue
    #: The role the stream was opened with (``author``, ``reviewer``), None when not told.
    role: str | None = None


class _Overflow(Exception):
    pass


class EventBus:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seq: dict[str, int] = {}
        self._subscribers: dict[str, set[_Subscriber]] = {}
        #: When each model's author streams were dropped (``time.monotonic``), oldest first.
        self._dropped: dict[str, list[float]] = {}

    def publish(self, event: Event) -> Event:
        """Number ``event`` (``seq`` is the model's next) and queue it for every subscriber of its model."""
        with self._lock:
            seq = self._seq[event.model] = self._seq.get(event.model, 0) + 1
            event = event.model_copy(update={"seq": seq})
            subscribers = list(self._subscribers.get(event.model, ()))
        for sub in subscribers:
            with contextlib.suppress(RuntimeError):  # its loop has closed: the stream is gone
                sub.loop.call_soon_threadsafe(_offer, sub.queue, event)
        return event

    def emit(
        self,
        model: str,
        type: EventType,
        touched: list[str] | None = None,
        actor: str | None = None,
        items: int | None = None,
    ) -> Event:
        """Publish an event; ``items``: how many items the change itself touched (see ``Event.items``)."""
        return self.publish(Event(seq=0, type=type, model=model, touched=touched or [], actor=actor, items=items))

    def subscribers(self, model: str) -> int:
        with self._lock:
            return len(self._subscribers.get(model, ()))

    def author_subscribers(self, model: str) -> int:
        """Subscribers of ``model`` that subscribed as the author (the browsers that can commit or discard), and
        author streams dropped less than ``AUTHOR_GRACE_S`` ago: a stream that drops and reconnects is attached
        throughout."""
        with self._lock:
            live = sum(1 for sub in self._subscribers.get(model, ()) if sub.role == "author")
            return live + len(self._recent_drops(model))

    def subscribe(self, model: str, role: str | None = None) -> Subscription:
        """``model``'s events from this call on: registered before it returns (call it on the event loop that
        consumes it), so nothing published after it is missed; iterate it, and ``close`` it when done. ``role``: the
        subscriber's (``author_subscribers`` counts the author's)."""
        sub = _Subscriber(asyncio.get_running_loop(), asyncio.Queue(QUEUE_LIMIT + 1), role)
        with self._lock:
            self._subscribers.setdefault(model, set()).add(sub)
        return Subscription(self, model, sub)

    def _unsubscribe(self, model: str, sub: _Subscriber) -> None:
        with self._lock:
            subscribers = self._subscribers.get(model, set())
            if sub in subscribers and sub.role == "author":
                self._recent_drops(model).append(time.monotonic())
            subscribers.discard(sub)

    def _recent_drops(self, model: str) -> list[float]:
        """``model``'s author streams dropped less than ``AUTHOR_GRACE_S`` ago (their drop times), the older ones
        pruned. Call it holding the lock."""
        cutoff = time.monotonic() - AUTHOR_GRACE_S
        dropped = self._dropped.setdefault(model, [])
        dropped[:] = [at for at in dropped if at > cutoff]
        return dropped


class Subscription:
    """One consumer's events; ends when closed or when it falls ``QUEUE_LIMIT`` events behind."""

    def __init__(self, bus: EventBus, model: str, sub: _Subscriber) -> None:
        self._bus, self._model, self._sub = bus, model, sub

    async def __aiter__(self) -> AsyncIterator[Event]:
        try:
            while True:
                item = await self._sub.queue.get()
                if isinstance(item, _Overflow):
                    return
                yield item
        finally:
            self.close()

    def close(self) -> None:
        """Stop receiving (idempotent)."""
        self._bus._unsubscribe(self._model, self._sub)


def _offer(queue: asyncio.Queue, event: Event) -> None:
    if queue.qsize() >= QUEUE_LIMIT:
        if queue.empty() or not isinstance(queue._queue[-1], _Overflow):  # type: ignore[attr-defined]
            queue.put_nowait(_Overflow())
        return
    queue.put_nowait(event)


def _fingerprint(path: Path) -> tuple:
    """``(mtime_ns, size)`` of a model file and its ``-wal``; None for a missing one."""
    parts = []
    for p in (path, path.with_name(path.name + "-wal")):
        try:
            st = p.stat()
            parts.append((st.st_mtime_ns, st.st_size))
        except OSError:
            parts.append(None)
    return tuple(parts)


class StaleWatcher:
    """Emits ``stale`` once when a model's file changes on disk: with a session open, when ``workspace.stale()``
    turns true; without one, when the file's size or mtime moves (the browser reloads what it shows, from a snapshot
    that reloads by hash). Without a session nothing is loaded or hashed: a touched but identical file costs one
    needless reload in the browser, never a missed change of size or mtime."""

    def __init__(self, app) -> None:
        self.app = app
        self._stale: dict[str, bool] = {}
        self._seen: dict[str, tuple] = {}
        #: Completed looks at all models (lets a caller wait until the watcher has seen the files as they are).
        self.looks = 0

    def forget(self, name: str) -> None:
        """Start ``name`` afresh, after the UI itself opened, committed or discarded its session (call under the app
        lock): a commit changes the file, which is not news to the browsers."""
        self._stale.pop(name, None)
        self._seen.pop(name, None)

    def check(self) -> None:
        """One look at every model; runs in a worker thread, under the app lock."""
        state = self.app.state
        with state.lock:
            for name in state.models.names():
                try:
                    self._check(name, state.models.get(name))
                except Exception:  # a broken file must not stop the watcher for the others
                    log.exception("stale check of %s failed", name)
            self.looks += 1

    def _check(self, name: str, workspace) -> None:
        if workspace.session is not None:
            stale = workspace.stale()
            if stale and not self._stale.get(name):
                self.app.state.events.emit(name, "stale")
            self._stale[name] = stale
            self._seen.pop(name, None)  # the session's own commit changes the file: not news
            return
        self._stale[name] = False
        seen = _fingerprint(workspace.config.model)
        if name in self._seen and self._seen[name] != seen:
            self.app.state.events.emit(name, "stale")
        self._seen[name] = seen

    async def run(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.check)
            except Exception:  # one failed look must not end the watching for good
                log.exception("stale check failed")
            await asyncio.sleep(self.app.state.stale_interval)
