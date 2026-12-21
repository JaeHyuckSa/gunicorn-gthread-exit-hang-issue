import logging
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time

import gunicorn

HOST = "127.0.0.1"
GRACEFUL_TIMEOUT = 2
STALLED_UPLOAD = b"POST / HTTP/1.1\r\nHost: x\r\nContent-Length: 100\r\n\r\n"

logger = logging.getLogger(__name__)


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def restart(stalled: bool, timeout: int, workaround: bool) -> tuple[float | None, bool]:
    with socket.socket() as s:
        s.bind((HOST, 0))
        port = s.getsockname()[1]
    cmd = [sys.executable, "-m", "gunicorn", "app:app", "-b", f"{HOST}:{port}", "-k", "gthread", "--threads", "4",
           "--max-requests", "3", "--graceful-timeout", str(GRACEFUL_TIMEOUT), "--timeout", str(timeout)]
    if workaround:
        cmd += ["-c", "workaround.py"]
    server = subprocess.Popen(cmd, cwd=os.path.dirname(os.path.abspath(__file__)),
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    log = []

    def read() -> None:
        for line in server.stdout:
            log.append((time.monotonic(), line))

    def find(pattern: str) -> tuple[float, re.Match[str]] | None:
        return next(((t, m) for t, line in list(log) if (m := re.search(pattern, line))), None)

    threading.Thread(target=read, daemon=True).start()
    upload = None
    try:
        while not (booted := find(r"Booting worker with pid: (\d+)")):
            time.sleep(0.05)
        pid = int(booted[1][1])
        if stalled:
            upload = socket.create_connection((HOST, port))
            upload.sendall(STALLED_UPLOAD)
            time.sleep(0.5)
        while not (restarted := find("Autorestarting worker")):
            with socket.create_connection((HOST, port), timeout=5) as s:
                s.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
                s.recv(1024)
            time.sleep(0.3)

        while alive(pid) and time.monotonic() - restarted[0] < (timeout or 20) + 5:
            time.sleep(0.05)
        if alive(pid):
            return None, False
        gone = time.monotonic() - restarted[0]
        time.sleep(0.5)
        return gone, find(rf"WORKER TIMEOUT \(pid:{pid}\)") is not None
    finally:
        if upload:
            upload.close()
        server.terminate()
        server.wait()
        for _, line in log:
            if m := re.search(r"Booting worker with pid: (\d+)", line):
                try:
                    os.kill(int(m[1]), signal.SIGKILL)
                except ProcessLookupError:
                    pass


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    args = sys.argv[1:]
    timeout = int(args[args.index("--timeout") + 1]) if "--timeout" in args else 10
    workaround = "--workaround" in args

    logger.info("gunicorn %s, Python %s, --graceful-timeout %d, --timeout %d",
                gunicorn.__version__, sys.version.split()[0], GRACEFUL_TIMEOUT, timeout)
    for stalled in (False, True):
        gone, killed = restart(stalled, timeout, workaround)
        label = "Stalled upload" if stalled else "No request"
        if gone is None:
            logger.info("%s: worker still running", label)
        else:
            logger.info("%s: worker exited after %.1fs%s", label, gone, ", killed by WORKER TIMEOUT" if killed else "")

    if gone is None or killed:
        logger.info("HANG CONFIRMED")
    else:
        logger.info("NOT REPRODUCED")


if __name__ == "__main__":
    main()
