"""Shared HTTP fakes: no real network is ever touched."""

import json
from urllib.parse import urlparse

import requests


def make_response(status=200, body=None, headers=None):
    response = requests.Response()
    response.status_code = status
    response._content = b"" if body is None else json.dumps(body).encode()
    response.headers.update(headers or {})
    return response


class FakeSession:
    """Routes ``(METHOD, url-path)`` -> response, list of responses or exception.

    The last queued response repeats. Every call is recorded in ``calls`` as
    ``(method, path, request kwargs)``.
    """

    def __init__(self):
        self.routes = {}
        self.calls = []

    def add(self, method, path, *responses):
        self.routes[(method, path)] = list(responses)

    def request(self, method, url, **kwargs):
        path = urlparse(url).path
        self.calls.append((method, path, kwargs))
        queue = self.routes.get((method, path))
        if not queue:
            raise AssertionError(f"unexpected call {method} {path}")
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item

    def calls_to(self, method, path):
        return [c for c in self.calls if c[:2] == (method, path)]

    def close(self):
        pass
