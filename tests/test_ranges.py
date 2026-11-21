from datetime import datetime, timedelta, timezone

import pytest

from music_recap.ranges import RangeError, parse_range

TZ = timezone(timedelta(hours=1))
NOW = datetime(2026, 3, 31, 12, 0, 0, tzinfo=TZ)


def test_default_is_7d():
    r = parse_range(None, None, None, now=NOW)
    assert r.label == "7d"
    assert r.end == NOW
    assert r.start == NOW - timedelta(days=7)


@pytest.mark.parametrize(
    "value, expected_start",
    [
        ("7d", datetime(2026, 3, 24, 12, tzinfo=TZ)),
        ("1m", datetime(2026, 2, 28, 12, tzinfo=TZ)),  # 31/03 menos 1 mes: fim de fevereiro
        ("3m", datetime(2025, 12, 31, 12, tzinfo=TZ)),
        ("6m", datetime(2025, 9, 30, 12, tzinfo=TZ)),
        ("12m", datetime(2025, 3, 31, 12, tzinfo=TZ)),
    ],
)
def test_presets(value, expected_start):
    r = parse_range(value, None, None, now=NOW)
    assert r.start == expected_start
    assert r.label == value


def test_month_arithmetic_leap_year():
    now = datetime(2024, 3, 30, tzinfo=TZ)
    assert parse_range("1m", None, None, now=now).start == datetime(2024, 2, 29, tzinfo=TZ)


def test_all_has_no_start():
    r = parse_range("all", None, None, now=NOW)
    assert r.start is None and r.start_ts is None
    assert r.end == NOW


def test_case_and_spaces():
    assert parse_range(" 7D ", None, None, now=NOW).label == "7d"


def test_from_to_inclusive_local_day():
    r = parse_range(None, "2026-01-01", "2026-01-31", now=NOW)
    # Fuso local da maquina, com o offset vigente em cada data.
    assert r.start == datetime(2026, 1, 1, 0, 0, 0).astimezone()
    assert r.end == datetime(2026, 1, 31, 23, 59, 59).astimezone()
    assert r.start.utcoffset() == r.start.astimezone().utcoffset()
    assert r.label == "2026-01-01_2026-01-31"


def test_to_in_future_is_clamped_to_now():
    r = parse_range(None, "2026-03-01", "2026-12-31", now=NOW)
    assert r.end == NOW


def test_from_only_ends_now():
    r = parse_range(None, "2026-03-01", None, now=NOW)
    assert r.end == NOW
    assert r.label == "2026-03-01_2026-03-31"


@pytest.mark.parametrize(
    "args",
    [
        ("10x", None, None),
        ("0d", None, None),
        ("", None, "2026-01-01x"),
        (None, "2026/01/01", None),
        (None, "2026-02-01", "2026-01-01"),
        ("7d", "2026-01-01", None),
    ],
)
def test_invalid(args):
    with pytest.raises(RangeError):
        parse_range(*args, now=NOW)
