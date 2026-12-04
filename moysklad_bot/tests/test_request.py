"""_request: HTTP xatolarini MoySkladError ga aylantirishi (soxta aiohttp sessiya bilan)."""
import asyncio

import aiohttp
import pytest

import moysklad_api as api


class FakeResp:
    def __init__(self, status, text): self.status, self._t = status, text
    async def text(self): return self._t
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


class FakeSession:
    def __init__(self, resp=None, exc=None): self.resp, self.exc = resp, exc
    def request(self, *a, **k):
        if self.exc:
            raise self.exc
        return self.resp
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


def call(monkeypatch, resp=None, exc=None):
    monkeypatch.setattr(api.aiohttp, "ClientSession", lambda **k: FakeSession(resp, exc))
    return asyncio.run(api._request("GET", "/entity/x"))


def test_ok(monkeypatch):
    assert call(monkeypatch, FakeResp(200, '{"rows": [1]}')) == {"rows": [1]}


def test_empty_body(monkeypatch):
    assert call(monkeypatch, FakeResp(200, "")) == {}


@pytest.mark.parametrize("status,frag", [(401, "token"), (403, "ruxsat"), (404, "topilmadi"), (429, "limit")])
def test_known_statuses(monkeypatch, status, frag):
    with pytest.raises(api.MoySkladError, match=frag):
        call(monkeypatch, FakeResp(status, ""))


def test_412_includes_api_detail(monkeypatch):
    with pytest.raises(api.MoySkladError, match="Не заполнено поле"):
        call(monkeypatch, FakeResp(412, '{"errors":[{"error":"Не заполнено поле"}]}'))


def test_network_error_wrapped(monkeypatch):
    with pytest.raises(api.MoySkladError, match="aloqa"):
        call(monkeypatch, exc=aiohttp.ClientConnectionError("down"))


def test_timeout_wrapped(monkeypatch):
    with pytest.raises(api.MoySkladError, match="aloqa"):
        call(monkeypatch, exc=asyncio.TimeoutError())


def test_invalid_json(monkeypatch):
    with pytest.raises(api.MoySkladError):
        call(monkeypatch, FakeResp(200, "<html>"))


# ---------- qayta urinish (retry) va 404 ----------
class SeqSession:
    """Ketma-ket javoblar beradi (har bir element: FakeResp yoki istisno)."""
    def __init__(self, seq): self.seq, self.calls = list(seq), 0
    def request(self, *a, **k):
        self.calls += 1
        item = self.seq.pop(0)
        if isinstance(item, Exception):
            raise item
        return item
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


def seq_call(monkeypatch, seq, method="GET"):
    sess = SeqSession(seq)
    monkeypatch.setattr(api, "_get_session", lambda: sess)
    try:
        return asyncio.run(api._request(method, "/entity/x")), sess
    except api.MoySkladError as e:
        e.sess = sess
        raise


def test_get_retries_503_then_succeeds(monkeypatch):
    res, sess = seq_call(monkeypatch, [FakeResp(503, "<html>"), FakeResp(503, "<html>"), FakeResp(200, '{"rows": [1]}')])
    assert res == {"rows": [1]} and sess.calls == 3


def test_get_retries_network_error(monkeypatch):
    res, sess = seq_call(monkeypatch, [aiohttp.ClientConnectionError("x"), FakeResp(200, '{"a": 1}')])
    assert res == {"a": 1} and sess.calls == 2


def test_persistent_503_gives_friendly_message(monkeypatch):
    with pytest.raises(api.MoySkladError, match="vaqtincha") as ei:
        seq_call(monkeypatch, [FakeResp(503, "<html>")] * 4)
    assert ei.value.sess.calls == 4          # 1 ta asosiy + 3 ta qayta urinish


def test_post_is_never_retried(monkeypatch):
    with pytest.raises(api.MoySkladError) as ei:
        seq_call(monkeypatch, [FakeResp(503, "<html>")], method="POST")
    assert ei.value.sess.calls == 1          # hujjat ikki marta yaratilib qolmasin


def test_404_is_not_retried_and_has_own_type(monkeypatch):
    with pytest.raises(api.MoySkladNotFound) as ei:
        seq_call(monkeypatch, [FakeResp(404, '{"errors":[{"code":1003}]}')])
    assert ei.value.sess.calls == 1
