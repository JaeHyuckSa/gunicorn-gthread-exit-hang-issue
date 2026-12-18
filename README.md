# gunicorn-gthread-exit-hang-issue

Reproduction: a gunicorn `gthread` worker that restarts (`max_requests`) while a request is still running does not exit after `--graceful-timeout`. The master kills it with SIGABRT at `--timeout`, or, with `--timeout 0`, never replaces it.

## Bug

After the grace period, `ThreadWorker.run()` calls `self.tpool.shutdown(wait=False)` and returns (`gunicorn/workers/gthread.py:458`), and the worker calls `sys.exit(0)` (`gunicorn/arbiter.py:753`). But `concurrent.futures` joins the pool's threads at interpreter shutdown (`concurrent/futures/thread.py:31`), so the process waits for the request still running, and nothing calls `notify()`. The master logs `[CRITICAL] WORKER TIMEOUT` and sends SIGABRT once `--timeout` has passed (`gunicorn/arbiter.py:618`). With `--timeout 0` it never checks and boots no replacement while the old worker runs (gunicorn 23.0.0 to 27.0.1 and master, Python 3.12 and 3.14). A request whose body never arrives waits in gunicorn's own reader (`gunicorn/http/unreader.py:100`); a slow view does the same.

```
gunicorn 27.0.1, Python 3.14.2, --graceful-timeout 2, --timeout 10
Restart with no request running: worker gone after 0.3s
Restart with a stalled upload running: worker gone after 11.4s, killed by WORKER TIMEOUT
Worker outlived --graceful-timeout by 9.4s  HANG CONFIRMED
```

## Reproduce

Requires Python 3.10+. The worker restarts through `--max-requests 3`: once with no request running, and once while a client holds an upload whose body never follows. That is what a client that goes away looks like behind a proxy that does not buffer request bodies.

```bash
uv sync
uv run python main.py
```

With a slow request instead, or without the master's timeout:

```bash
uv run python main.py --sleep
uv run python main.py --timeout 0
```

With the workaround:

```bash
uv run python main.py --workaround
```

## Expected Result

```
Worker outlived --graceful-timeout by 9.4s  HANG CONFIRMED
```

With `--timeout 0`:

```
Restart with a stalled upload running: worker still running after 25s, no replacement booted
```

## Workaround

Exit without joining the pool when requests are still running after the grace period, in the gunicorn config:

```python
def worker_exit(server, worker):
    threads = list(getattr(getattr(worker, "tpool", None), "_threads", ()))
    deadline = time.monotonic() + 0.5
    for t in threads:
        t.join(max(deadline - time.monotonic(), 0))
    if any(t.is_alive() for t in threads):
        os._exit(0)
```
