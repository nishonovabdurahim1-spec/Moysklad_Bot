"""
webapp/auth.py — Telegram Mini App `initData` imzosini tekshirish.
https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app
"""
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qsl

MAX_AGE = 24 * 3600  # initData shu muddatdan keyin eskirgan hisoblanadi


class AuthError(Exception):
    """initData noto'g'ri, soxta yoki eskirgan."""


def validate_init_data(init_data: str, bot_token: str, max_age: int = MAX_AGE,
                       now: float | None = None) -> dict:
    """initData ni tekshiradi va foydalanuvchi dict'ini ({"id": ..., ...}) qaytaradi."""
    if not init_data:
        raise AuthError("Ilova Telegram ichida ochilishi kerak.")
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    received = pairs.pop("hash", None)
    if not received:
        raise AuthError("Imzo topilmadi.")

    check_string = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        raise AuthError("Imzo noto'g'ri.")

    try:
        auth_date = int(pairs["auth_date"])
        user = json.loads(pairs["user"])
        user_id = int(user["id"])
    except (KeyError, ValueError, TypeError):
        raise AuthError("Ma'lumot to'liq emas.") from None
    if (now if now is not None else time.time()) - auth_date > max_age:
        raise AuthError("Sessiya eskirgan, ilovani qayta oching.")
    user["id"] = user_id
    return user
