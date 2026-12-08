"""Coordinator entry point:  python -m dpqc.coordinator.main --port 8000"""
from __future__ import annotations

import argparse
import logging

import uvicorn

from ..config import load_settings
from .api import create_app


def main(argv=None):
    p = argparse.ArgumentParser(description="DPQC coordinator")
    p.add_argument("--host")
    p.add_argument("--port", type=int)
    p.add_argument("--token")
    p.add_argument("--db")
    p.add_argument("--results-dir")
    p.add_argument("--policy", help="default scheduling policy")
    p.add_argument("--log-level", default="info")
    a = p.parse_args(argv)
    s = load_settings(overrides={"coordinator_host": a.host, "coordinator_port": a.port, "auth_token": a.token,
                                 "db_path": a.db, "results_dir": a.results_dir, "scheduling_policy": a.policy})
    if not s.auth_token:
        raise SystemExit("No auth token. Set DPQC_AUTH_TOKEN or pass --token (see .env.example).")
    logging.basicConfig(level=a.log_level.upper(), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    uvicorn.run(create_app(s), host=s.coordinator_host, port=s.coordinator_port, log_level=a.log_level)


if __name__ == "__main__":
    main()
