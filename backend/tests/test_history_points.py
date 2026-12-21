"""Display-ready history: the server, not the browser, decides how many samples a chart receives.

A client may pass points=N to /rig/history and /rig/history-range. The server then averages into a coarser bucket
until the window fits in N samples, so the device only draws. Without the parameter nothing changes.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services.timescale import TimescaleWrapper as T, RAW_SAMPLE_S  # noqa: E402

HOUR = 3600
WINDOWS = {"1m": 60, "5m": 300, "15m": 900, "30m": 1800, "1h": HOUR, "2h": 2 * HOUR,
           "6h": 6 * HOUR, "12h": 12 * HOUR, "24h": 24 * HOUR, "7d": 7 * 86400}


def points_of(span, bucket):
    return span / (bucket or RAW_SAMPLE_S)


def test_without_points_every_window_is_unchanged():
    for span in WINDOWS.values():
        base = T._bucket_seconds(span)
        for arg in (0, None, "", "not a number", -5):
            assert T._bucket_for_points(span, base, arg) == base


def test_a_window_never_returns_more_samples_than_asked_for():
    for name, span in WINDOWS.items():
        for target in (120, 300, 600, 900):
            bucket = T._bucket_for_points(span, T._bucket_seconds(span), target)
            assert points_of(span, bucket) <= target, (name, target, bucket)


def test_the_finest_bucket_that_fits_is_chosen():
    # 6 h defaults to 30 s buckets (720 samples); a 300-point chart gets 120 s (180), not something coarser
    assert T._bucket_seconds(6 * HOUR) == 30
    assert T._bucket_for_points(6 * HOUR, 30, 300) == 120
    # 24 h defaults to 120 s (720); 300 points -> 600 s (144)
    assert T._bucket_for_points(24 * HOUR, 120, 300) == 600


def test_detail_is_kept_when_the_window_already_fits():
    # a 1-minute window is 120 unaveraged samples: a 300-point chart must still get them unaveraged
    assert T._bucket_for_points(60, 0, 300) == 0
    # the same window on a chart that can only show 60 points is averaged instead
    assert T._bucket_for_points(60, 0, 60) == 3


def test_the_bucket_is_never_made_finer_than_the_default():
    for span in WINDOWS.values():
        base = T._bucket_seconds(span)
        chosen = T._bucket_for_points(span, base, 5000)
        assert chosen >= base or chosen == base


def test_bucket_for_buckets_hits_the_requested_number_of_buckets():
    # 1 h into about 150 buckets -> 24 s each (300 envelope points)
    assert T.bucket_for_buckets(HOUR, 150) == 24
    assert T.bucket_for_buckets(24 * HOUR, 300) == 288


def test_bucket_for_buckets_never_queries_finer_than_the_server_default():
    # a client asking for 2000 buckets on a 1 h window still gets the server's own 10 s bucket
    assert T.bucket_for_buckets(HOUR, 2000) == T._bucket_seconds(HOUR)


def test_bucket_for_buckets_keeps_unaveraged_windows_unaveraged():
    assert T.bucket_for_buckets(60, 10) == 0          # 1 min is raw, and stays raw


def test_bucket_for_buckets_falls_back_on_a_bad_number():
    assert T.bucket_for_buckets(HOUR, None) == T._bucket_seconds(HOUR)
    assert T.bucket_for_buckets(HOUR, 0) == T._bucket_seconds(HOUR)
