from platezhok.presentation.routes import LoginLimiter


def test_login_attempts_are_bounded_across_usernames() -> None:
    limiter = LoginLimiter()
    for index in range(20):
        assert limiter.allow(f"user-{index}")
        limiter.release()
    assert limiter.allow("user-extra") is False


def test_login_checks_do_not_overlap() -> None:
    limiter = LoginLimiter()
    assert limiter.allow("owner") is True
    assert limiter.allow("other") is False
    limiter.release()
    assert limiter.allow("other") is True


def test_login_failures_stay_on_one_username() -> None:
    limiter = LoginLimiter()
    for _ in range(8):
        assert limiter.allow("owner")
        limiter.fail("owner")
        limiter.release()
    assert limiter.allow("owner") is False
    assert limiter.allow("other") is True
