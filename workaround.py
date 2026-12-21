import os


def worker_exit(server, worker):
    for t in worker.tpool._threads:
        t.join(0.5)
    if any(t.is_alive() for t in worker.tpool._threads):
        os._exit(0)
