"""Worker entry point:  python -m dpqc.worker.main --coordinator-url http://IP:8000 --port 9001"""
from __future__ import annotations

import argparse
import logging
import os
import socket
from urllib.parse import urlparse

import uvicorn

from ..config import load_settings
from ..sysinfo import detect_local_ip
from .api import WorkerState, create_app


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="DPQC verification worker")
    p.add_argument("--coordinator-url", help="e.g. http://<COORDINATOR-IP>:8000")
    p.add_argument("--host", help="interface to listen on (default 0.0.0.0)")
    p.add_argument("--port", type=int)
    p.add_argument("--advertise-host", help="address the coordinator should use to reach this worker "
                                            "(default: auto-detected LAN IP)")
    p.add_argument("--worker-id", help="unique name (default: <hostname>-<port>)")
    p.add_argument("--token", help="shared auth token (or env DPQC_AUTH_TOKEN)")
    p.add_argument("--verify-processes", type=int, default=1,
                   help="OS processes used for verification (1 = single core; keep equal across workers)")
    p.add_argument("--enable-fault-injection", action="store_true",
                   help="allow authenticated fault-injection requests (testing only)")
    p.add_argument("--no-calibration", action="store_true")
    p.add_argument("--log-level", default="info")
    return p


def main(argv=None) -> None:
    a = build_parser().parse_args(argv)
    s = load_settings(overrides={"coordinator_url": a.coordinator_url, "worker_host": a.host,
                                 "worker_port": a.port, "auth_token": a.token})
    if not s.auth_token:
        raise SystemExit("No auth token. Set DPQC_AUTH_TOKEN or pass --token (see .env.example).")
    parsed = urlparse(s.coordinator_url)
    advertise = a.advertise_host or detect_local_ip(parsed.hostname or "8.8.8.8", parsed.port or 80)
    worker_id = a.worker_id or f"{socket.gethostname()}-{s.worker_port}".replace(" ", "_")
    logging.basicConfig(level=a.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    state = WorkerState(worker_id, s.auth_token, s.coordinator_url, s.worker_port, advertise,
                        a.verify_processes, a.enable_fault_injection, not a.no_calibration)
    logging.getLogger("dpqc.worker").info("worker %s listening on %s:%s, advertising %s, coordinator %s",
                                          worker_id, s.worker_host, s.worker_port, advertise, s.coordinator_url)
    uvicorn.run(create_app(state), host=s.worker_host, port=s.worker_port, log_level=a.log_level)


if __name__ == "__main__":
    main()
