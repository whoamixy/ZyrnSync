"""Entrypoint.  ROLE=all (default) | web | worker

  all    FastAPI + bot (polling or webhook) + worker pool in one process
  web    FastAPI (+ webhook updates if USE_WEBHOOK=true), no workers
  worker headless worker pool (scale horizontally: docker compose up --scale worker=3)
"""
from __future__ import annotations

import asyncio
import logging
import signal
import sys

import uvicorn

from .config import settings


def _logging() -> None:
    logging.basicConfig(level=settings.log_level.upper(),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")


async def _worker_only() -> None:
    from .runtime import runtime

    asyncio.get_running_loop().set_exception_handler(_loop_exception_handler)
    await runtime.start("worker")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    await stop.wait()
    await runtime.stop()


def _excepthook(tp, val, tb) -> None:
    logging.getLogger("main").critical("unhandled exception", exc_info=(tp, val, tb))


def _loop_exception_handler(loop, ctx) -> None:
    logging.getLogger("main").error("unhandled asyncio error: %s", ctx.get("message"),
                                    exc_info=ctx.get("exception"))


def main() -> None:
    _logging()
    sys.excepthook = _excepthook
    logging.getLogger("main").info("starting role=%s on %s:%s", settings.role, settings.host, settings.port)
    if settings.role == "worker":
        asyncio.run(_worker_only())
    else:
        uvicorn.run("app.web.api:app", host=settings.host, port=settings.port, proxy_headers=True,
                    forwarded_allow_ips="*", log_level=settings.log_level.lower(),
                    timeout_graceful_shutdown=20)


if __name__ == "__main__":
    main()
