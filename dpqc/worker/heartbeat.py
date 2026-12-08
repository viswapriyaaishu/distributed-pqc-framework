"""Registration + heartbeat loop. Survives coordinator restarts and network
loss: it simply keeps retrying, and re-registers when the coordinator says it
does not know this worker (e.g. coordinator restarted)."""
from __future__ import annotations

import asyncio
import logging

import httpx

from ..distributed.protocol import AUTH_HEADER, EP_HEARTBEAT, EP_REGISTER

log = logging.getLogger("dpqc.worker.heartbeat")


class HeartbeatClient:
    def __init__(self, app_state):
        self.s = app_state            # WorkerState
        self.registered = False
        self.paused_until = 0.0       # set by 'partition' fault injection

    async def run(self) -> None:
        s = self.s
        headers = {AUTH_HEADER: s.token}
        interval = 2.0
        async with httpx.AsyncClient(base_url=s.coordinator_url, headers=headers, timeout=5.0) as client:
            await asyncio.sleep(0.5)  # let the HTTP server start accepting connections
            while True:
                try:
                    loop_time = asyncio.get_running_loop().time()
                    if loop_time < self.paused_until:
                        await asyncio.sleep(0.2)
                        continue
                    if not self.registered:
                        r = await client.post(EP_REGISTER, json=s.register_payload())
                        if r.status_code == 200:
                            body = r.json()
                            self.registered = True
                            interval = float(body.get("heartbeat_interval_s", interval))
                            if body.get("reachable"):
                                log.info("registered with coordinator as %s", s.worker_id)
                            else:
                                log.warning("registered, but the coordinator could NOT reach this worker at "
                                            "%s:%s - check Windows Firewall / advertised host. %s",
                                            s.advertise_host, s.port, body.get("detail", ""))
                        elif r.status_code in (401, 403):
                            log.error("coordinator rejected the auth token (HTTP %s)", r.status_code)
                        else:
                            log.warning("registration failed: HTTP %s %s", r.status_code, r.text[:200])
                    else:
                        r = await client.post(EP_HEARTBEAT, json=s.heartbeat_payload())
                        if r.status_code != 200 or not r.json().get("known", False):
                            log.warning("coordinator does not know this worker; re-registering")
                            self.registered = False
                            continue
                except (httpx.HTTPError, OSError) as exc:
                    if self.registered:
                        log.warning("lost contact with coordinator (%s); will re-register", type(exc).__name__)
                    self.registered = False
                await asyncio.sleep(interval)
