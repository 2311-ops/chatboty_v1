from app.llm.rate_limit import _parse_retry_duration


def test_parse_retry_duration_seconds():
    assert _parse_retry_duration("Please try again in 5.5s.") == 6.5


def test_parse_retry_duration_minutes_and_seconds():
    assert _parse_retry_duration("Please try again in 10m3.935999999s.") == 604.935999999


def test_parse_retry_duration_caps_long_waits():
    assert _parse_retry_duration("Please try again in 99m1s.") == 900.0
