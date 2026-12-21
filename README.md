# gunicorn-gthread-exit-hang-issue

Reproduction: a gunicorn `gthread` worker restarted by `max_requests` while a request is running does not exit after `--graceful-timeout`.

## Bug

After the grace period, `ThreadWorker.run()` calls `self.tpool.shutdown(wait=False)` and returns (`gunicorn/workers/gthread.py:458`). At interpreter exit, `concurrent.futures` joins the pool threads (`concurrent/futures/thread.py:31`), so the worker waits for the running request and stops calling `notify()`. The master kills it with SIGABRT at `--timeout` and logs `WORKER TIMEOUT`. With `--timeout 0`, the worker does not exit until the request ends. Reproduced on gunicorn 23.0.0 to 27.0.1 with Python 3.12 and 3.14.

```
gunicorn 27.0.1, Python 3.14.2, --graceful-timeout 2, --timeout 10
No request: worker exited after 0.3s
Stalled upload: worker exited after 11.3s, killed by WORKER TIMEOUT
HANG CONFIRMED
```

## Reproduce

Requires Python 3.10+. A client sends the headers of a POST and never sends the body.

```bash
uv sync
uv run python main.py
```

With the workaround:

```bash
uv run python main.py --workaround
```

## Expected Result

```
HANG CONFIRMED
```

## Workaround

In the gunicorn config, exit without the join when a request is still running:

```python
def worker_exit(server, worker):
    for t in worker.tpool._threads:
        t.join(0.5)
    if any(t.is_alive() for t in worker.tpool._threads):
        os._exit(0)
```
