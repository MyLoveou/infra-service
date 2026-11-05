import time

from infra.pools.cookie_pool import Cookie, CookiePool
from infra.pools.token_pool import Token, TokenPool


def test_cookie_expiry_is_checked_before_issue():
    pool = CookiePool(redis=None)
    expired = Cookie.make("fanqie", "session=old", expires_at=time.time() - 1)
    valid = Cookie.make("fanqie", "session=new", expires_at=time.time() + 60)

    assert not pool.is_usable(expired)
    assert pool.is_usable(valid)


def test_token_expiry_is_checked_before_issue():
    pool = TokenPool(redis=None)
    expired = Token.make("ttwid", "old", expires_at=time.time() - 1)
    valid = Token.make("ttwid", "new", expires_at=time.time() + 60)

    assert not pool.is_usable(expired)
    assert pool.is_usable(valid)


def test_cookie_key_uses_stable_hash_not_truncated_sha1():
    first = Cookie.make("fanqie", "session=one")
    second = Cookie.make("fanqie", "session=one")

    assert first.key == second.key
    assert len(first.key.split(":", 1)[1]) == 16
