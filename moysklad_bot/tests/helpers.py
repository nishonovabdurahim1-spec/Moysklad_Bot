"""Testlar uchun umumiy yordamchilar."""


def ms_row(kind: str, rid: str, name: str | None = None, **extra) -> dict:
    return {"meta": {"href": f"https://api/entity/{kind}/{rid}", "type": kind},
            "id": rid, "name": name or f"{kind}-{rid}", **extra}


PAYMENT_NAMES = ["Без оплаты", "Оплата на карту", "Оплата наличными", "Оплачено", "Перечисление"]


def make_init_data(bot_token: str, user_id: int = 1, auth_date: int | None = None, **extra) -> str:
    """Telegram Mini App initData ni (to'g'ri imzo bilan) yasaydi — testlar uchun."""
    import hashlib
    import hmac
    import json
    import time
    from urllib.parse import urlencode

    fields = {
        "auth_date": str(auth_date if auth_date is not None else int(time.time())),
        "query_id": "AAH-test",
        "user": json.dumps({"id": user_id, "first_name": "Test"}),
        **extra,
    }
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)
