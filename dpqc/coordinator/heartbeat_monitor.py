"""Background task: declares workers UNAVAILABLE after heartbeat silence."""
from __future__ import annotations

import asyncio

from .worker_registry import WorkerRegistry


class HeartbeatMonitor:
    def __init__(self, registry: WorkerRegistry, check_interval_s: float = 0.5):
        self.registry, self.check_interval_s = registry, check_interval_s
        self._task: asyncio.Task | None = None

    async def _run(self):
        while True:
            self.registry.check_heartbeats()
            await asyncio.sleep(self.check_interval_s)

    def start(self):
        self._task = asyncio.create_task(self._run())

    async def stop(self):
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
