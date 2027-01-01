"""Priority-based global LLM generation queue for single-slot llama-server."""

from __future__ import annotations

import asyncio
import heapq
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Optional

PRIORITY_USER = 0
PRIORITY_MANUAL = 1
PRIORITY_SOCIAL = 2
PRIORITY_PROACTIVE = 3
PRIORITY_BACKGROUND = 4


class GenerationQueueCancelled(Exception):
    """Raised when a queued generation job is cancelled or interrupted before running."""


@dataclass
class GenerationTicket:
    """Metadata for an acquired LLM generation slot."""

    job_id: int
    character_id: int
    kind: str
    priority: int
    enqueued_at: float
    started_at: float
    wait_ms: float


@dataclass
class _QueueEntry:
    job_id: int
    character_id: int
    kind: str
    priority: int
    enqueued_at: float
    future: asyncio.Future[None]
    granted: bool = False
    cancelled: bool = False
    started_at: float = 0.0
    seq: int = field(default=0)


class GenerationQueue:
    """Async priority queue serializing llama-server access across all characters and tasks."""

    def __init__(self, max_concurrency: int = 1) -> None:
        self._max_concurrency = max(1, int(max_concurrency))
        self._seq: int = 0
        self._waiters: list[tuple[int, int, _QueueEntry]] = []
        self._active_jobs: dict[int, _QueueEntry] = {}

    @property
    def active_count(self) -> int:
        return len(self._active_jobs)

    @property
    def pending_count(self) -> int:
        return sum(
            1
            for _, _, entry in self._waiters
            if not entry.cancelled and not entry.granted
        )

    def is_busy(self) -> bool:
        return self.active_count > 0 or self.pending_count > 0

    def has_user_work(self) -> bool:
        if any(e.priority == PRIORITY_USER for e in self._active_jobs.values()):
            return True
        return any(
            not e.cancelled and not e.granted and e.priority == PRIORITY_USER
            for _, _, e in self._waiters
        )

    def has_character_job(self, character_id: int) -> bool:
        cid = int(character_id)
        if any(e.character_id == cid for e in self._active_jobs.values()):
            return True
        return any(
            not e.cancelled and not e.granted and e.character_id == cid
            for _, _, e in self._waiters
        )

    def snapshot(self) -> dict[str, Any]:
        now = time.monotonic()
        active = [
            {
                "job_id": e.job_id,
                "character_id": e.character_id,
                "kind": e.kind,
                "priority": e.priority,
                "wait_ms": round(max(0.0, (e.started_at - e.enqueued_at) * 1000.0), 1),
                "run_ms": round(max(0.0, (now - e.started_at) * 1000.0), 1),
            }
            for e in self._active_jobs.values()
        ]
        pending_entries = sorted(
            (
                (p, seq, e)
                for p, seq, e in self._waiters
                if not e.cancelled and not e.granted
            ),
            key=lambda item: (item[0], item[1]),
        )
        pending = [
            {
                "job_id": e.job_id,
                "character_id": e.character_id,
                "kind": e.kind,
                "priority": e.priority,
                "queued_ms": round(max(0.0, (now - e.enqueued_at) * 1000.0), 1),
            }
            for _, _, e in pending_entries
        ]
        return {
            "max_concurrency": self._max_concurrency,
            "active_count": len(active),
            "pending_count": len(pending),
            "active": active,
            "pending": pending,
        }

    def _prune_waiters(self) -> None:
        if not self._waiters:
            return
        kept = [
            item
            for item in self._waiters
            if not item[2].cancelled and not item[2].granted
        ]
        if len(kept) != len(self._waiters):
            heapq.heapify(kept)
            self._waiters = kept

    def _has_live_higher_or_equal_waiter(self, priority: int) -> bool:
        return any(
            not entry.cancelled and not entry.granted and p <= priority
            for p, _, entry in self._waiters
        )

    def _release(self, entry: _QueueEntry) -> None:
        if entry.job_id in self._active_jobs:
            self._active_jobs.pop(entry.job_id, None)
        self._dispatch_next()

    def _dispatch_next(self) -> None:
        while len(self._active_jobs) < self._max_concurrency and self._waiters:
            _, _, entry = heapq.heappop(self._waiters)
            if entry.cancelled or entry.future.done():
                continue
            entry.granted = True
            entry.started_at = time.monotonic()
            self._active_jobs[entry.job_id] = entry
            entry.future.set_result(None)

    def cancel_all(self) -> None:
        for _, _, entry in self._waiters:
            entry.cancelled = True
            if not entry.future.done():
                entry.future.cancel()
        self._waiters.clear()

    @asynccontextmanager
    async def slot(
        self,
        *,
        character_id: int,
        kind: str,
        priority: int = PRIORITY_USER,
        interrupt_event: Optional[asyncio.Event] = None,
        on_wait: Optional[Callable[[int], Awaitable[None]]] = None,
    ) -> AsyncIterator[GenerationTicket]:
        """Acquire a generation slot in priority order, releasing cleanly on exit or interrupt."""
        if interrupt_event is not None and interrupt_event.is_set():
            raise GenerationQueueCancelled("interrupted before enqueue")

        loop = asyncio.get_running_loop()
        self._seq += 1
        seq = self._seq
        now = time.monotonic()
        entry = _QueueEntry(
            job_id=seq,
            character_id=int(character_id),
            kind=kind,
            priority=int(priority),
            enqueued_at=now,
            future=loop.create_future(),
            seq=seq,
        )

        # Fast path when capacity is available and no live higher/equal waiter is ahead
        if (
            len(self._active_jobs) < self._max_concurrency
            and not self._has_live_higher_or_equal_waiter(entry.priority)
        ):
            entry.granted = True
            entry.started_at = now
            self._active_jobs[entry.job_id] = entry
            entry.future.set_result(None)
            ticket = GenerationTicket(
                job_id=entry.job_id,
                character_id=entry.character_id,
                kind=entry.kind,
                priority=entry.priority,
                enqueued_at=entry.enqueued_at,
                started_at=entry.started_at,
                wait_ms=0.0,
            )
            try:
                yield ticket
            finally:
                self._release(entry)
            return

        heapq.heappush(self._waiters, (entry.priority, seq, entry))

        interrupt_task: Optional[asyncio.Task[bool]] = None
        try:
            if on_wait is not None:
                ahead = self.active_count + max(0, self.pending_count - 1)
                await on_wait(ahead)

            if interrupt_event is not None and interrupt_event.is_set():
                if entry.granted:
                    self._release(entry)
                else:
                    entry.cancelled = True
                    self._prune_waiters()
                raise GenerationQueueCancelled("interrupted while enqueueing")

            if not entry.granted:
                if interrupt_event is None:
                    await asyncio.wait({entry.future})
                else:
                    interrupt_task = asyncio.create_task(interrupt_event.wait())
                    done, _ = await asyncio.wait(
                        {entry.future, interrupt_task},
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if interrupt_task in done and interrupt_event.is_set():
                        if entry.granted:
                            self._release(entry)
                        else:
                            entry.cancelled = True
                            self._prune_waiters()
                        raise GenerationQueueCancelled("interrupted while waiting in queue")
            if not entry.granted:
                raise GenerationQueueCancelled("cancelled while waiting in queue")
        except BaseException:
            if entry.granted:
                self._release(entry)
            else:
                entry.cancelled = True
                if not entry.future.done():
                    entry.future.cancel()
                self._prune_waiters()
            raise
        finally:
            if interrupt_task is not None:
                if not interrupt_task.done():
                    interrupt_task.cancel()
                try:
                    await interrupt_task
                except BaseException:
                    pass

        if interrupt_event is not None and interrupt_event.is_set():
            self._release(entry)
            raise GenerationQueueCancelled("interrupted upon slot grant")

        ticket = GenerationTicket(
            job_id=entry.job_id,
            character_id=entry.character_id,
            kind=entry.kind,
            priority=entry.priority,
            enqueued_at=entry.enqueued_at,
            started_at=entry.started_at,
            wait_ms=max(0.0, (entry.started_at - entry.enqueued_at) * 1000.0),
        )
        try:
            yield ticket
        finally:
            self._release(entry)
