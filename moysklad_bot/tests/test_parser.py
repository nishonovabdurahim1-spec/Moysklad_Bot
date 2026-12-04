import asyncio

import pytest

import order_parser as op


def test_extract_plain_json():
    assert op._extract_json('{"a": 1}') == {"a": 1}


def test_extract_fenced_json():
    assert op._extract_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_extract_json_with_noise():
    assert op._extract_json('Mana natija: {"a": {"b": 2}} rahmat') == {"a": {"b": 2}}


@pytest.mark.parametrize("bad", ["", "salom", "[1,2]", '"str"'])
def test_extract_rejects_non_object(bad):
    with pytest.raises(ValueError):
        op._extract_json(bad)


def test_normalize_defaults_and_types():
    out = op._normalize({"direction": "weird", "counterparty": None, "items": "nope", "comment": 5})
    assert out == {"direction": "demand", "counterparty": "", "items": [], "comment": "5"}


def test_normalize_filters_bad_items():
    out = op._normalize({"direction": "supply", "items": [{"name": "a"}, "x", 3, None]})
    assert out["direction"] == "supply" and out["items"] == [{"name": "a"}]


class FakeResp:
    def __init__(self, status, text): self.status, self._t = status, text
    async def text(self): return self._t
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


class FakeSession:
    def __init__(self, resp): self.resp, self.sent = resp, None
    def post(self, url, headers=None, json=None):
        self.sent = json
        return self.resp
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


def _run_with(monkeypatch, resp):
    sess = FakeSession(resp)
    monkeypatch.setattr(op.aiohttp, "ClientSession", lambda **k: sess)
    return asyncio.run(op.parse_text_order("Akmalga 10 ta fanta")), sess


def test_parse_text_ok(monkeypatch):
    body = '{"content":[{"type":"text","text":"{\\"direction\\":\\"demand\\",\\"counterparty\\":\\"Akmal\\",\\"items\\":[{\\"name\\":\\"fanta\\",\\"quantity\\":10}]}"}]}'
    out, sess = _run_with(monkeypatch, FakeResp(200, body))
    assert out["counterparty"] == "Akmal" and out["items"][0]["name"] == "fanta"
    assert sess.sent["max_tokens"] >= 4096


def test_parse_api_error(monkeypatch):
    with pytest.raises(RuntimeError):
        _run_with(monkeypatch, FakeResp(500, '{"error":"x"}'))


def test_parse_garbage_reply(monkeypatch):
    with pytest.raises(RuntimeError, match="o'qib bo'lmadi"):
        _run_with(monkeypatch, FakeResp(200, '{"content":[{"type":"text","text":"kechirasiz"}]}'))
