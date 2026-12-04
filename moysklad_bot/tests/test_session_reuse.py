"""MoySklad so'rovlari bitta umumiy sessiyadan foydalanadi (har safar yangi TLS aloqa o'rnatilmaydi)."""
import asyncio

import pytest

import moysklad_api as api


class Resp:
    status = 200
    async def text(self): return '{"rows": []}'
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False


class Session:
    created = 0

    def __init__(self, **kw):
        Session.created += 1
        self.closed = False
        self.requests = 0

    def request(self, *a, **k):
        self.requests += 1
        return Resp()

    async def close(self): self.closed = True


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    Session.created = 0
    api._session = None
    monkeypatch.setattr(api.aiohttp, "ClientSession", Session)
    yield
    api._session = None


def test_one_session_serves_many_requests():
    async def go():
        for _ in range(5):
            await api._request("GET", "/entity/x")
        return api._session
    s = asyncio.run(go())
    assert Session.created == 1 and s.requests == 5


def test_parallel_requests_share_the_session():
    async def go():
        await asyncio.gather(*(api._request("GET", "/entity/x") for _ in range(8)))
        return api._session
    s = asyncio.run(go())
    assert Session.created == 1 and s.requests == 8


def test_new_event_loop_gets_a_fresh_session():
    asyncio.run(api._request("GET", "/entity/x"))
    asyncio.run(api._request("GET", "/entity/x"))
    assert Session.created == 2, "eski event loop'ga bog'langan sessiya qayta ishlatilmasligi kerak"


def test_close_session_closes_it_and_next_call_recreates():
    async def go():
        await api._request("GET", "/entity/x")
        first = api._session
        await api.close_session()
        closed = first.closed
        await api._request("GET", "/entity/x")
        return closed, api._session is first
    closed, same = asyncio.run(go())
    assert closed and not same and Session.created == 2


def test_close_session_without_session_is_safe():
    asyncio.run(api.close_session())
