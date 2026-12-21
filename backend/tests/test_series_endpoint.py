"""Chart series prepared by the server: peaks kept, gaps reported, nothing invented.

These cover the pure parts of /rig/series (no database needed): turning bucket envelopes into points, and finding
the stretches where the rig recorded nothing.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services.chart_series import envelope_marks, gap_ranges  # noqa: E402


def env(**buckets):
    """{bucket epoch: (tmin, vmin, tmax, vmax)} -> the shape envelope_rows returns."""
    return {(int(k[1:]), "SPP"): {"tmin": v[0], "vmin": v[1], "tmax": v[2], "vmax": v[3], "vlast": v[3], "n": 9}
            for k, v in buckets.items()}


def test_a_spike_inside_a_bucket_survives():
    # one bucket: quiet at 2000 psi with a single 3400 psi spike. An average would show ~2000 and hide it.
    marks = envelope_marks(env(b100=(100.0, 2000.0, 142.0, 3400.0)), "SPP")
    assert [v for _t, v in marks] == [2000.0, 3400.0]
    assert [t for t, _v in marks] == [100.0, 142.0]          # the real sample times, not bucket edges


def test_marks_are_in_time_order_even_when_the_high_came_first():
    marks = envelope_marks(env(b100=(170.0, 1800.0, 110.0, 2600.0)), "SPP")
    assert marks == [(110.0, 2600.0), (170.0, 1800.0)]


def test_a_flat_bucket_contributes_one_point_not_two():
    assert envelope_marks(env(b100=(120.0, 2000.0, 120.0, 2000.0)), "SPP") == [(120.0, 2000.0)]


def test_only_the_asked_for_field_is_returned():
    mixed = env(b100=(100.0, 1.0, 110.0, 2.0))
    mixed[(100, "RPM")] = {"tmin": 100.0, "vmin": 50.0, "tmax": 110.0, "vmax": 60.0, "vlast": 60.0, "n": 9}
    assert [v for _t, v in envelope_marks(mixed, "SPP")] == [1.0, 2.0]
    assert [v for _t, v in envelope_marks(mixed, "RPM")] == [50.0, 60.0]


def test_buckets_are_ordered_by_time():
    marks = envelope_marks(env(b200=(205.0, 3.0, 206.0, 4.0), b100=(105.0, 1.0, 106.0, 2.0)), "SPP")
    assert [t for t, _v in marks] == [105.0, 106.0, 205.0, 206.0]


def test_a_long_stop_in_recording_is_reported():
    # 10 s buckets from 0 to 1000; nothing recorded between 300 and 700
    have = {b for b in range(0, 1000, 10) if not 300 <= b < 700}
    gaps = gap_ranges(have, 0, 1000, 10)
    assert gaps == [[300000, 700000]]


def test_one_missing_bucket_is_not_called_a_gap():
    have = {b for b in range(0, 1000, 10) if b != 500}
    assert gap_ranges(have, 0, 1000, 10) == []


def test_recording_that_never_resumes_is_reported_to_the_end():
    have = {b for b in range(0, 400, 10)}
    assert gap_ranges(have, 0, 1000, 10) == [[400000, 1000000]]


def test_raw_windows_report_no_gaps_from_this_path():
    assert gap_ranges(set(), 0, 1000, 0) == []


from services.chart_series import envelope_history_rows  # noqa: E402

BUCKET = 10


def env2(bucket_epoch, **per_field):
    return {(bucket_epoch, f): {"tmin": v[0], "vmin": v[1], "tmax": v[2], "vmax": v[3],
                                "vlast": v[4] if len(v) > 4 else v[3], "n": 9}
            for f, v in per_field.items()}


def test_history_rows_carry_the_low_and_the_high_of_every_field():
    env = env2(100, STP_PRS=(101.0, 2000.0, 107.0, 3400.0), RPM=(103.0, 110.0, 108.0, 125.0))
    rows = envelope_history_rows(env, {"STP_PRS", "RPM"}, BUCKET)
    assert len(rows) == 2
    assert rows[0]["STP_PRS"] == 2000.0 and rows[0]["RPM"] == 110.0
    assert rows[1]["STP_PRS"] == 3400.0 and rows[1]["RPM"] == 125.0
    assert rows[0]["time"] == 100 and rows[1]["time"] == 105.0        # both inside their own bucket
    assert rows[0]["_sample_interval_ms"] == 10000


def test_code_fields_keep_their_last_value_not_a_minimum():
    env = env2(100, SLIPS_STAT=(101.0, 0.0, 107.0, 1.0, 1.0))
    rows = envelope_history_rows(env, {"SLIPS_STAT"}, BUCKET, discrete=("SLIPS_STAT",))
    assert [r["SLIPS_STAT"] for r in rows] == [1.0, 1.0]              # vlast in both rows, never 0 then 1


def test_buckets_with_no_samples_produce_no_rows():
    env = {}
    env.update(env2(100, STP_PRS=(101.0, 1.0, 102.0, 2.0)))
    env.update(env2(400, STP_PRS=(401.0, 3.0, 402.0, 4.0)))
    rows = envelope_history_rows(env, {"STP_PRS"}, BUCKET)
    assert [r["time"] for r in rows] == [100, 105.0, 400, 405.0]      # nothing invented between 110 and 400


def test_rows_come_out_in_time_order():
    env = {}
    env.update(env2(300, STP_PRS=(301.0, 5.0, 302.0, 6.0)))
    env.update(env2(100, STP_PRS=(101.0, 1.0, 102.0, 2.0)))
    assert [r["time"] for r in envelope_history_rows(env, {"STP_PRS"}, BUCKET)] == [100, 105.0, 300, 305.0]


def test_fields_that_were_not_asked_for_are_left_out():
    env = env2(100, STP_PRS=(101.0, 1.0, 102.0, 2.0), RPM=(101.0, 50.0, 102.0, 60.0))
    rows = envelope_history_rows(env, {"STP_PRS"}, BUCKET)
    assert "RPM" not in rows[0] and "STP_PRS" in rows[0]


# --- the analytics warmer starts with the application, not under the first person to open a page ---

def test_warmer_can_be_given_a_settle_time():
    import inspect
    from services import drilling_analytics_api as api
    assert "settle_s" in inspect.signature(api.start_warmer).parameters
    assert "settle_s" in inspect.signature(api._warm_loop).parameters
    assert inspect.signature(api._warm_loop).parameters["settle_s"].default == 5.0


def test_startup_starts_the_warmer_so_nobody_waits_for_it():
    import inspect
    from services import drilling_analytics_api as api
    source = inspect.getsource(api._start_alert_engine_on_startup)
    assert "start_warmer(settle_s=45.0)" in source


def test_the_first_pass_leaves_room_for_a_page_someone_opened():
    import inspect
    from services import drilling_analytics_api as api
    body = inspect.getsource(api._warm_loop)
    assert "time.sleep(2)" in body        # a gap between the default views it computes at start-up
