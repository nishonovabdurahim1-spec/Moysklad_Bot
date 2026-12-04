import time

import pytest

from tests.helpers import make_init_data
from webapp.auth import AuthError, validate_init_data

TOKEN = "123:secret-token"


def test_valid():
    user = validate_init_data(make_init_data(TOKEN, user_id=42), TOKEN)
    assert user["id"] == 42


def test_wrong_token_rejected():
    with pytest.raises(AuthError):
        validate_init_data(make_init_data("999:other"), TOKEN)


def test_tampered_payload_rejected():
    data = make_init_data(TOKEN, user_id=1)
    with pytest.raises(AuthError):
        validate_init_data(data.replace("%22id%22%3A+1", "%22id%22%3A+2"), TOKEN)


def test_extra_field_added_after_signing_rejected():
    with pytest.raises(AuthError):
        validate_init_data(make_init_data(TOKEN) + "&start_param=hack", TOKEN)


def test_expired():
    old = int(time.time()) - 3 * 24 * 3600
    with pytest.raises(AuthError, match="eskirgan"):
        validate_init_data(make_init_data(TOKEN, auth_date=old), TOKEN)


@pytest.mark.parametrize("bad", ["", "hash=abc", "auth_date=1&user=%7B%7D"])
def test_garbage(bad):
    with pytest.raises(AuthError):
        validate_init_data(bad, TOKEN)


def test_missing_user():
    with pytest.raises(AuthError):
        validate_init_data(make_init_data(TOKEN, user=""), TOKEN)  # user bo'sh qiymat bilan qayta yoziladi
