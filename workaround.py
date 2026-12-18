"""Gunicorn config with the workaround from the README."""

import os
import time


def worker_exit(server, worker):
    threads = list(getattr(getattr(worker, "tpool", None), "_threads", ()))
    deadline = time.monotonic() + 0.5
    for t in threads:
        t.join(max(deadline - time.monotonic(), 0))
    if any(t.is_alive() for t in threads):
        os._exit(0)
