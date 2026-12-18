"""Minimal WSGI app that reads the request body, as web frameworks do."""

import time


def app(environ, start_response):
    if environ["PATH_INFO"] == "/sleep":
        time.sleep(60)
    length = int(environ.get("CONTENT_LENGTH") or 0)
    environ["wsgi.input"].read(length)
    start_response("200 OK", [("Content-Type", "text/plain")])
    return [b"ok\n"]
