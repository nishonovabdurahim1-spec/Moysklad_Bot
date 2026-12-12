"""autoship.post_demand: MoySklad 412 (hujjat raqami band) bo'lsa bo'sh raqam bilan qayta uriniladi."""
import asyncio

import pytest

import autoship
import moysklad_api as api

CONFLICT = api.MoySkladError("MoySklad xatosi (412): Ошибка сохранения объекта: нарушено ограничение уникальности параметра 'name'")


def fake_factory(post_results, names):
    calls = {"posts": []}

    async def fake(method, path, *, params=None, json_body=None):
        if method == "GET":
            return {"rows": [{"name": n} for n in names]}
        calls["posts"].append(json_body)
        res = post_results.pop(0)
        if isinstance(res, Exception):
            raise res
        return res

    return fake, calls


def test_success_without_conflict_does_not_touch_name(monkeypatch):
    fake, calls = fake_factory([{"name": "00100"}], [])
    monkeypatch.setattr(api, "_request", fake)
    assert asyncio.run(autoship.post_demand({"agent": 1}))["name"] == "00100"
    assert "name" not in calls["posts"][0]


def test_conflict_retries_with_next_free_number_keeping_zero_padding(monkeypatch):
    fake, calls = fake_factory([CONFLICT, {"name": "19647"}], ["19646", "19645", "19644"])
    monkeypatch.setattr(api, "_request", fake)
    assert asyncio.run(autoship.post_demand({"agent": 1}))["name"] == "19647"
    assert calls["posts"][1]["name"] == "19647" and calls["posts"][1]["agent"] == 1


def test_second_conflict_tries_next_number_then_gives_up(monkeypatch):
    fake, calls = fake_factory([CONFLICT, CONFLICT, CONFLICT, CONFLICT], ["00513"])
    monkeypatch.setattr(api, "_request", fake)
    with pytest.raises(api.MoySkladError):
        asyncio.run(autoship.post_demand({}))
    assert [p.get("name") for p in calls["posts"]] == [None, "00514", "00515", "00516"]


def test_other_errors_are_not_retried(monkeypatch):
    fake, calls = fake_factory([api.MoySkladError("MoySklad xatosi (400): boshqa xato")], ["1"])
    monkeypatch.setattr(api, "_request", fake)
    with pytest.raises(api.MoySkladError):
        asyncio.run(autoship.post_demand({}))
    assert len(calls["posts"]) == 1
