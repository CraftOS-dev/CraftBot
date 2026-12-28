"""A scripted service for tests of integrations built on ``providers/_rest.py``.

httpx runs against a mock transport, so the requests a test sees are the real
encoded ones and nothing reaches the network::

    @pytest.fixture
    def api(monkeypatch):
        return FakeApi(monkeypatch)

    api.on("GET", "/v1/things", {"things": []})
"""

from __future__ import annotations

import inspect
import json
from typing import Any, Dict, List
from urllib.parse import parse_qs

import httpx

import craftos_integrations.providers._rest as rest


class Seq(list):
    """One answer per call; the last one repeats."""


class FakeApi:
    """``on(method, path, answer)``: a body, a Response, a Seq of them, or a
    function of the request. ``path`` starts with ``https://`` for another
    host than the service's own."""

    def __init__(self, monkeypatch) -> None:
        self.routes: Dict[Any, Any] = {}
        self.calls: List[httpx.Request] = []
        self.pauses: List[float] = []
        real = httpx.Client

        def request(method, url, **kwargs):
            timeout = kwargs.pop("timeout", None)
            follow = kwargs.pop("follow_redirects", False)
            with real(
                transport=httpx.MockTransport(self._answer),
                timeout=timeout,
                follow_redirects=follow,
            ) as http:
                return http.request(method, url, **kwargs)

        monkeypatch.setattr(rest.httpx, "request", request)
        monkeypatch.setattr(rest.time, "sleep", self.pauses.append)

    def on(self, method: str, path: str, answer: Any) -> None:
        self.routes[(method, path)] = answer

    def _answer(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.calls.append(request)
        full = f"https://{request.url.host}{request.url.path}"
        key = (request.method, full)
        answer = self.routes.get(key, self.routes.get((key[0], request.url.path)))
        if isinstance(answer, Seq):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if callable(answer) and not isinstance(answer, httpx.Response):
            answer = answer(request)
        if answer is None:
            return httpx.Response(404, json={"message": "Not found"})
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json=answer)

    # what was sent

    def json(self, n: int = -1) -> Any:
        return json.loads(self.calls[n].content)

    def form(self, n: int = -1) -> Dict[str, str]:
        sent = parse_qs(self.calls[n].content.decode(), keep_blank_values=True)
        return {k: v[0] for k, v in sent.items()}

    def query(self, n: int = -1) -> Dict[str, str]:
        return dict(self.calls[n].url.params)

    def paths(self) -> List[str]:
        return [f"{c.method} {c.url.path}" for c in self.calls]


def error(status: int, body: Any = None, **headers: str) -> httpx.Response:
    names = {k.replace("_", "-"): v for k, v in headers.items()}
    return httpx.Response(status, json=body or {"message": "No"}, headers=names)


def check_inputs(provider: Any) -> None:
    """Every input of every operation is an argument of its client method, and
    the required ones are exactly those without a default."""
    client = provider.client_cls()
    for op in provider.operations():
        method = inspect.getclosurevars(op.fn).nonlocals["method"]
        params = inspect.signature(getattr(client, method)).parameters
        assert set(op.input_schema) == set(params), op.name
        needed = {n for n, p in params.items() if p.default is inspect.Parameter.empty}
        required = {k for k, s in op.input_schema.items() if s["required"]}
        assert required == needed, op.name
