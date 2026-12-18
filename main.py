"""A gunicorn gthread worker that restarts while a request is still running does not exit after --graceful-timeout.

Usage:
    uv run python main.py [--sleep] [--timeout N] [--workaround]
"""

import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time

import gunicorn

HOST: str = "127.0.0.1"
GRACEFUL_TIMEOUT: int = 2
MAX_REQUESTS: int = 3
STALLED_UPLOAD: bytes = b"POST / HTTP/1.1\r\nHost: x\r\nContent-Length: 100\r\n\r\n"  # the body never follows
SLOW_REQUEST: bytes = b"GET /sleep HTTP/1.1\r\nHost: x\r\n\r\n"


class Gunicorn:
    """One gthread worker behind a gunicorn master, with each log line kept with the time it arrived."""

    def __init__(self, timeout: int, workaround: bool) -> None:
        with socket.socket() as s:
            s.bind((HOST, 0))
            self.port: int = s.getsockname()[1]
        cmd = [sys.executable, "-m", "gunicorn", "app:app", "--bind", f"{HOST}:{self.port}",
               "--worker-class", "gthread", "--workers", "1", "--threads", "4",
               "--max-requests", str(MAX_REQUESTS), "--graceful-timeout", str(GRACEFUL_TIMEOUT),
               "--timeout", str(timeout)]
        if workaround:
            cmd += ["--config", "workaround.py"]
        self.lines: list[tuple[float, str]] = []
        self.proc = subprocess.Popen(cmd, cwd=os.path.dirname(os.path.abspath(__file__)),
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        for line in self.proc.stdout:
            self.lines.append((time.monotonic(), line))

    def find(self, pattern: str) -> list[tuple[float, re.Match[str]]]:
        """Returns the arrival time and match of each log line matching pattern."""
        return [(t, m) for t, line in list(self.lines) if (m := re.search(pattern, line))]

    def wait_for(self, pattern: str) -> tuple[float, re.Match[str]]:
        """Polls the log until a line matches pattern."""
        deadline: float = time.monotonic() + 30
        while not (found := self.find(pattern)):
            if time.monotonic() > deadline:
                raise RuntimeError(f"Timed out waiting for {pattern!r}")
            time.sleep(0.05)
        return found[0]

    def get(self) -> None:
        """Sends a GET and waits for the answer."""
        with socket.create_connection((HOST, self.port), timeout=5) as s:
            s.sendall(b"GET / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n")
            s.recv(1024)

    def stop(self) -> None:
        """Stops the master and any worker it left behind."""
        self.proc.terminate()
        try:
            self.proc.wait(10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        for _, m in self.find(r"Booting worker with pid: (\d+)"):
            try:
                os.kill(int(m[1]), signal.SIGKILL)
            except ProcessLookupError:
                pass


def alive(pid: int) -> bool:
    """Returns whether the process still exists."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def restart(running: bytes | None, timeout: int, workaround: bool) -> tuple[float | None, str]:
    """Restarts the worker through max_requests, with one request still running if given.

    Returns the seconds until the old worker was gone (None if it was not) and what happened to it.
    """
    server = Gunicorn(timeout, workaround)
    held: socket.socket | None = None
    try:
        _, m = server.wait_for(r"Booting worker with pid: (\d+)")
        pid: int = int(m[1])
        if running:
            held = socket.create_connection((HOST, server.port))
            held.sendall(running)
            time.sleep(0.5)
        while not server.find("Autorestarting worker"):
            server.get()
            time.sleep(0.3)
        restarted, _ = server.find("Autorestarting worker")[0]

        watch: float = (timeout or 20) + 5
        while alive(pid) and time.monotonic() - restarted < watch:
            time.sleep(0.05)
        if alive(pid):
            replaced: bool = len(server.find("Booting worker")) > 1
            return None, f"worker still running after {watch:.0f}s" + ("" if replaced else ", no replacement booted")
        gone: float = time.monotonic() - restarted
        time.sleep(0.5)
        killed: bool = bool(server.find(rf"WORKER TIMEOUT \(pid:{pid}\)"))
        return gone, f"worker gone after {gone:.1f}s" + (", killed by WORKER TIMEOUT" if killed else "")
    finally:
        if held:
            held.close()
        server.stop()


def main() -> None:
    """Restarts a gthread worker with no request running, then with one request still running."""
    args: list[str] = sys.argv[1:]
    sleep: bool = "--sleep" in args
    workaround: bool = "--workaround" in args
    timeout: int = int(args[args.index("--timeout") + 1]) if "--timeout" in args else 10

    print(f"gunicorn {gunicorn.__version__}, Python {sys.version.split()[0]}, "
          f"--graceful-timeout {GRACEFUL_TIMEOUT}, --timeout {timeout}")
    _, idle = restart(None, timeout, workaround)
    print(f"Restart with no request running: {idle}")
    gone, busy = restart(SLOW_REQUEST if sleep else STALLED_UPLOAD, timeout, workaround)
    print(f"Restart with {'a slow request' if sleep else 'a stalled upload'} running: {busy}")

    if gone is None:
        print("Worker never exited  HANG CONFIRMED")
    elif gone > GRACEFUL_TIMEOUT + 1:
        print(f"Worker outlived --graceful-timeout by {gone - GRACEFUL_TIMEOUT:.1f}s  HANG CONFIRMED")
    else:
        print("Worker exited within --graceful-timeout  NOT REPRODUCED")


if __name__ == "__main__":
    main()
