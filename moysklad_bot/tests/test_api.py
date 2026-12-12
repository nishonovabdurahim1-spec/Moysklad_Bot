import asyncio

import pytest

import moysklad_api as api


def run(coro):
    return asyncio.run(coro)


def test_entity_id():
    assert api.entity_id({"meta": {"href": "https://x/entity/product/abc-123"}}) == "abc-123"
    assert api.entity_id({"meta": {"href": "https://x/entity/product/abc?expand=a"}}) == "abc"


def test_make_meta():
    m = api.make_meta("store", "S1")["meta"]
    assert m["type"] == "store" and m["href"].endswith("/entity/store/S1")


def test_price_conversion():
    assert api.get_product_price({"salePrices": [{"value": 1250000}]}) == 12500
    assert api.get_product_price({}) == 0.0
    assert api.get_product_price({"salePrices": [{}]}) == 0.0


def test_build_positions_price_in_minor_units():
    pos = api._build_positions([
        {"product_id": "P1", "quantity": 3, "price": 12500.5},
        {"product_id": "P2", "quantity": 1, "price": None},
    ])
    assert pos[0]["price"] == 1250050
    assert "price" not in pos[1]
    assert pos[0]["assortment"]["meta"]["type"] == "product"


def test_total_stock():
    assert api.total_stock([]) == 0
    assert api.total_stock([{"stock": 5}, {"stock": 2.0}]) == 7
    assert api.total_stock([{"stock": 1.5}, {"stock": None}]) == 1.5


def test_api_message_extraction():
    assert api._api_message('{"errors":[{"error":"Поле обязательно"}]}') == "Поле обязательно"
    assert api._api_message("not json") == ""


def _capture(monkeypatch):
    calls = []

    async def fake(method, path, *, params=None, json_body=None):
        calls.append((method, path, params, json_body))
        return {"id": "D1", "name": "00001"}

    monkeypatch.setattr(api, "_request", fake)
    return calls


def test_create_demand_body(monkeypatch):
    calls = _capture(monkeypatch)
    attrs = [{"meta": {"href": "a"}, "value": {"meta": {"href": "v"}}}]
    res = run(api.create_document("demand", "O1", "S1", [{"product_id": "P", "quantity": 2, "price": 10}],
                                   agent_id="C1", description="izoh", attributes=attrs))
    assert res["id"] == "D1"
    method, path, _, body = calls[0]
    assert (method, path) == ("POST", "/entity/demand")
    assert body["agent"]["meta"]["type"] == "counterparty"
    assert body["attributes"] == attrs and body["description"] == "izoh"
    assert body["organization"]["meta"]["type"] == "organization"
    assert body["store"]["meta"]["type"] == "store"


def test_loss_needs_no_agent(monkeypatch):
    calls = _capture(monkeypatch)
    run(api.create_document("loss", "O1", "S1", [{"product_id": "P", "quantity": 1}]))
    assert "agent" not in calls[0][3] and "attributes" not in calls[0][3]


@pytest.mark.parametrize("doc_type", ["supply", "demand"])
def test_supply_demand_require_agent(monkeypatch, doc_type):
    _capture(monkeypatch)
    with pytest.raises(api.MoySkladError):
        run(api.create_document(doc_type, "O1", "S1", [{"product_id": "P", "quantity": 1}]))


def test_unknown_doc_type_rejected(monkeypatch):
    _capture(monkeypatch)
    with pytest.raises(api.MoySkladError):
        run(api.create_document("hacker", "O1", "S1", []))


def test_stock_uses_filter_param(monkeypatch):
    calls = _capture(monkeypatch)
    run(api.get_stock(product_id="P1", store_id="S1"))
    params = calls[0][2]
    assert params["filter"].startswith("product=") and ";store=" in params["filter"]
    assert "product" not in params  # eski (noto'g'ri) parametr ishlatilmasin


def test_stock_without_filters(monkeypatch):
    calls = _capture(monkeypatch)
    run(api.get_stock())
    assert calls[0][2] is None


# ---------- spravochnik ID ni href dan ajratish (logda "/entity/customentity/metadata" xatosi edi) ----------
import pytest as _pytest

@_pytest.mark.parametrize("href,expected", [
    ("https://api.moysklad.ru/api/remap/1.2/context/companysettings/metadata/customEntities/CE1", "CE1"),
    ("https://api.moysklad.ru/api/remap/1.2/entity/customentity/CE1", "CE1"),
    ("https://api.moysklad.ru/api/remap/1.2/entity/customentity/CE1/metadata", "CE1"),
    ("https://api.moysklad.ru/api/remap/1.2/entity/customentity/metadata", None),
])
def test_custom_entity_id(href, expected):
    assert api.custom_entity_id(href) == expected


def test_list_custom_entity_values_uses_real_id(monkeypatch):
    import asyncio
    calls = []

    async def fake(method, path, **kw):
        calls.append(path)
        return {"rows": [{"name": "x"}]}

    monkeypatch.setattr(api, "_request", fake)
    asyncio.run(api.list_custom_entity_values("https://h/entity/customentity/CE9/metadata"))
    assert calls == ["/entity/customentity/CE9"]


# ---------- mahsulot rasmi: token faqat MoySklad'ga ketadi, imzolangan manzilga ketmaydi ----------
class _Resp:
    def __init__(self, status, headers=None, body=b""):
        self.status, self.headers = status, headers or {}
        self._body = body
        self.content = self
    async def read(self, n=-1): return self._body[:n] if n >= 0 else self._body
    async def iter_chunked(self, n):
        for i in range(0, len(self._body), 2):      # kichik bo'laklar: to'liq yig'ilishini tekshiradi
            yield self._body[i:i + 2]
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


class _Sess:
    def __init__(self, resps): self.resps, self.calls = list(resps), []
    def get(self, url, headers=None, allow_redirects=True):
        self.calls.append((url, headers, allow_redirects))
        return self.resps.pop(0)

    def request(self, method, url, headers=None, json=None, allow_redirects=True):
        return self.get(url, headers=headers, allow_redirects=allow_redirects)


def test_fetch_product_image_follows_redirect_without_token(monkeypatch):
    import asyncio

    async def fake_request(method, path, **kw):
        return {"rows": [{"miniature": {"href": "https://api.moysklad.ru/api/remap/1.2/download/abc"}}]}

    sess = _Sess([_Resp(307, {"Location": "https://s3.example/signed?x=1"}),
                  _Resp(200, {"Content-Type": "image/png"}, b"PNG")])
    monkeypatch.setattr(api, "_request", fake_request)
    monkeypatch.setattr(api, "_get_session", lambda: sess)
    assert asyncio.run(api.fetch_product_image("P1")) == (b"PNG", "image/png")
    assert sess.calls[0][1] and "Bearer" in sess.calls[0][1]["Authorization"] and sess.calls[0][2] is False
    assert sess.calls[1][0] == "https://s3.example/signed?x=1" and not sess.calls[1][1]     # tokensiz


def test_fetch_product_image_none_cases(monkeypatch):
    import asyncio

    async def no_rows(method, path, **kw): return {"rows": []}
    monkeypatch.setattr(api, "_request", no_rows)
    assert asyncio.run(api.fetch_product_image("P1")) is None

    async def one(method, path, **kw): return {"rows": [{"miniature": {"href": "https://x/d"}}]}
    monkeypatch.setattr(api, "_request", one)
    monkeypatch.setattr(api, "_get_session", lambda: _Sess([_Resp(200, {"Content-Type": "text/html"}, b"<html>")]))
    import pytest
    with pytest.raises(api.MoySkladError):                              # rasm bo'lmagan javob — vaqtincha xato, eslanmaydi
        asyncio.run(api.fetch_product_image("P1"))


def test_export_print_pdf_no_token_to_storage(monkeypatch):
    import asyncio
    pdf = b"%PDF-1.4 x\n%%EOF\n"
    sess = _Sess([_Resp(307, {"Location": "https://api.moysklad.ru/api/remap/1.2/download/abc"}),
                  _Resp(307, {"Location": "https://prod-files.moysklad.ru/temp/x/operationdocument/y.pdf"}),
                  _Resp(200, {"Content-Type": "application/pdf"}, pdf)])
    monkeypatch.setattr(api, "_get_session", lambda: sess)
    assert asyncio.run(api.export_print_pdf("demand", "d1", {"href": "t"})) == pdf
    assert "Bearer" in sess.calls[0][1]["Authorization"]
    assert "Bearer" in sess.calls[1][1]["Authorization"]
    assert not sess.calls[2][1]                      # fayl saqlash manziliga token yuborilmaydi (aks holda 400)


# ---------- 429 (so'rovlar limiti) ----------
class _FakeResp:
    def __init__(self, status, body="{}", headers=None):
        self.status, self._body, self.headers = status, body, headers or {}

    async def text(self):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _FakeSession:
    def __init__(self, statuses):
        self.statuses, self.calls = list(statuses), []

    def request(self, method, url, **kw):
        self.calls.append(method)
        return _FakeResp(self.statuses.pop(0), '{"ok": true}', {"X-Lognex-Retry-After": "0"})


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_429_is_retried_for_every_method(monkeypatch, method):
    sess = _FakeSession([429, 429, 200])
    monkeypatch.setattr(api, "_get_session", lambda: sess)
    out = run(api._request(method, "/entity/product", json_body={} if method == "POST" else None))
    assert out == {"ok": True} and len(sess.calls) == 3          # 429 so'rovni bajarmaydi — POST ni takrorlash xavfsiz


def test_429_gives_up_after_all_attempts(monkeypatch):
    sess = _FakeSession([429] * 20)
    monkeypatch.setattr(api, "_get_session", lambda: sess)
    with pytest.raises(api.MoySkladError, match="429"):
        run(api._request("GET", "/entity/product"))
    assert len(sess.calls) == len(api._RATE_LIMIT_DELAYS) + 1


def test_non_429_post_error_is_not_retried(monkeypatch):
    sess = _FakeSession([503, 200])
    monkeypatch.setattr(api, "_get_session", lambda: sess)
    with pytest.raises(api.MoySkladError):
        run(api._request("POST", "/entity/demand", json_body={}))
    assert len(sess.calls) == 1                                    # 503 da POST qayta yuborilmaydi (dublikat xavfi)
