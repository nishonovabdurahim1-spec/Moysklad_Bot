"""Snabjeniya nazorati: takror nakladnoy va narx o'zgarishi."""
import asyncio

import pytest

import config
import database
import kirim_check as kc
from handlers import kirim as kh
from tests.test_kirim import bot, cb, gm, setup  # noqa: F401  (soxta AI / MoySklad)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def clean():
    with database._conn() as c:
        c.execute("DELETE FROM vil_meta WHERE k LIKE 'kirim_img:%' OR k LIKE 'kirim_price:%'")
        c.execute("DELETE FROM kirim_log")


def test_same_photo_twice_warns(setup):  # noqa: F811
    sid1 = run(kh.process_image(bot(), gm(1), "aGk=", "image/jpeg"))
    assert not kh._SESS[sid1]["dups"]
    b = bot()
    sid2 = run(kh.process_image(b, gm(2), "aGk=", "image/jpeg"))
    dups = kh._SESS[sid2]["dups"]
    assert any("Aynan shu rasm" in d for d in dups)
    assert "takror bo'lishi mumkin" in b.send_message.call_args.args[1]


def test_same_supplier_number_warns_with_status(setup):  # noqa: F811
    database.kirim_log_save("old", supplier="Ice Lab Tash", number="N12", status="tasdiqlandi", enter_name="00042")
    sid = run(kh.process_image(bot(), gm(3), "b3RoZXI=", "image/jpeg"))
    d = kh._SESS[sid]["dups"]
    assert len(d) == 1 and "№ N12" in d[0] and "00042" in d[0]


def test_other_number_no_warning(setup):  # noqa: F811
    database.kirim_log_save("old", supplier="Ice Lab Tash", number="N11", status="tasdiqlandi")
    sid = run(kh.process_image(bot(), gm(4), "eHl6", "image/jpeg"))
    assert kh._SESS[sid]["dups"] == []


def test_price_change_detected_after_confirm(setup, monkeypatch):  # noqa: F811
    monkeypatch.setattr(config, "KIRIM_PRICE_ALERT_PCT", 5)
    kc.remember_prices([{"product_id": "p0", "name": "Лёд 3 кг", "price": 12000}], "Ice Lab Tash")
    b = bot()
    sid = run(kh.process_image(b, gm(5), "bmV3", "image/jpeg"))
    text = b.send_message.call_args.args[1]
    assert "Narx o'zgargan" in text and "12 000 → 14 000" in text and kh._SESS[sid]


def test_small_change_ignored(monkeypatch):
    monkeypatch.setattr(config, "KIRIM_PRICE_ALERT_PCT", 5)
    kc.remember_prices([{"product_id": "p9", "name": "X", "price": 10000}])
    assert kc.price_changes([{"product_id": "p9", "name": "X", "price": 10300}]) == []
    assert kc.price_changes([{"product_id": "p9", "name": "X", "price": 9000}])[0].startswith("📉")


def test_confirm_remembers_prices(setup, monkeypatch):  # noqa: F811
    from unittest.mock import AsyncMock

    import moysklad_api as api
    monkeypatch.setattr(api, "create_document", AsyncMock(return_value={"id": "e1", "name": "00050"}))
    sid = run(kh.process_image(bot(), gm(6), "Y29uZg==", "image/jpeg"))
    s = kh._SESS[sid]
    s["skipped"].add(1)
    run(kh.cb_confirm(cb(f"ky:{sid}")))
    assert database.vil_meta_get("kirim_price:p0")
