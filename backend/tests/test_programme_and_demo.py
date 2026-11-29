"""Unit tests: programme schema/validation/import and the demo simulator (test-only)."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import demo_source as demo  # noqa: E402
from services import programme_schema as prog  # noqa: E402
from services.drilling_analytics import analyse, merged_config  # noqa: E402


def _levels(issues, level):
    return [i for i in issues if i["level"] == level]


def test_blank_programme_needs_core_fields_for_activation():
    issues = prog.validate(prog.blank_programme(), for_activation=True)
    paths = {i["path"] for i in _levels(issues, "error")}
    assert {"identity.well_name", "identity.timezone", "identity.gto_revision", "sections"} <= paths


def test_value_without_unit_and_inverted_range_are_errors():
    p = prog.sample_programme()
    p["sections"][1]["discharge"]["unit"] = None
    p["sections"][1]["rpm"]["min"], p["sections"][1]["rpm"]["max"] = 150, 90
    msgs = [i["message"] for i in _levels(prog.validate(p), "error")]
    assert any("without a unit" in m for m in msgs)
    assert any("Minimum is greater" in m for m in msgs)


def test_overlapping_sections_rejected():
    p = prog.sample_programme()
    p["sections"][1]["md_from"] = 250  # overlaps 0-300
    assert any("overlaps" in i["message"] for i in prog.validate(p))


def test_bad_timezone_rejected():
    p = prog.sample_programme()
    p["identity"]["timezone"] = "Mars/Olympus"
    assert any(i["path"] == "identity.timezone" and i["level"] == "error" for i in prog.validate(p))


def test_sample_programme_is_valid_and_clearly_sample():
    p = prog.sample_programme()
    assert not _levels(prog.validate(p, for_activation=True), "error")
    blob = json.dumps(p)
    assert "sample" in blob.lower() and "GGBE" not in blob and "E-1400" not in blob


def test_section_selection_by_md():
    p = prog.sample_programme()
    assert prog.section_at(p, 0)["name"].startswith("17")
    assert prog.section_at(p, 299.9)["name"].startswith("17")
    assert prog.section_at(p, 300)["name"].startswith("12")
    assert prog.section_at(p, 2999)["name"].startswith("8")
    assert prog.section_at(p, 3500) is None
    tvd = json.loads(json.dumps(p))
    tvd["sections"][0]["depth_basis"] = "TVD"
    assert prog.section_at(tvd, 100) is None  # MD lookups never use TVD-based sections


def test_csv_import_keeps_blanks_and_flags():
    text = prog.csv_template() + "Surface,0,300,MD,17.5,17.5,13.375,300,4,8,t,60,90,,,,500,900,psi,Spud,1.03,1.08,sp.gr,,,,,,,,9,9.5,GTO p1,\n" \
                                 "Inter,300,abc,,12.25,12.25,,,,,,80,120,900,1000,,,,,,,,,,,,,,,,,,GTO p1,discharge unit missing\n"
    parsed = prog.sections_from_csv(text)
    s1, s2 = parsed["sections"]
    assert s1["wob"]["min"] == 4 and s1["wob"]["unit"] == "t" and s1["discharge"]["min"] is None
    assert s2["md_to"] is None and any("not a number" in f for f in s2["flags"])
    assert s2["depth_basis"] is None and any("depth basis" in f for f in s2["flags"])
    p = prog.blank_programme()
    p["sections"] = [s1, s2]
    errs = [i["message"] for i in _levels(prog.validate(p), "error")]
    assert any("without a unit" in m for m in errs)  # discharge 900-1000 without unit


def test_unit_conversion_is_exact_and_refuses_unknown():
    assert prog.range_in({"min": 100, "max": 200, "unit": "kg/cm2"}, prog.TO_PSI) == {"min": 1422.334, "max": 2844.669}
    assert prog.range_in({"min": 1, "max": 2, "unit": None}, prog.TO_PSI) is None


def test_demo_is_deterministic_and_window_independent():
    epoch = 1_790_000_000.0
    a, _ = demo.demo_rows(epoch, epoch + 86400, epoch + 90000)
    demo._schedules.clear()
    b, _ = demo.demo_rows(epoch, epoch + 80000, epoch + 90000)
    tb = {r["t"]: r for r in b}
    common = [r for r in a if r["t"] in tb]
    assert common and all(abs(r["depth"] - tb[r["t"]]["depth"]) < 1e-9 for r in common)


def test_demo_through_real_calculations():
    epoch = 1_790_000_000.0
    start, stop = epoch, epoch + 6.5 * 86400  # covers casing point and section change
    rows, step = demo.demo_rows(epoch, start, stop, 30)
    cfg = merged_config(demo.DEMO_CONFIG)
    sizes = sorted((a["t"], a["bit_size_in"]) for a in demo.demo_annotations(epoch, 0, stop) if a["kind"] == "equipment" and a.get("bit_size_in"))
    cfg["bit_sizes"] = sizes
    res = analyse(rows, start, stop, cfg, sample_s=step)
    assert res["connections"]["count"] > 10
    dirs = [t["direction"] for t in res["trips"]["items"]]
    assert "TRIP_OUT" in dirs and "TRIP_IN" in dirs
    assert res["quality"]["gaps"], "simulated communication gaps"
    bins = res["rop"]["by_depth"]
    above = [b for b in bins if b["depth"] < 1800 and b["mse_psi"]]
    below = [b for b in bins if b["depth"] > 1800 and b["mse_psi"]]
    assert above and below  # MSE uses 12.25" then 8.5" bit records
    assert max(r["depth"] for r in rows) <= demo.TD_MD


if __name__ == "__main__":
    import inspect
    import traceback
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            try:
                t = time.time()
                fn()
                print(f"PASS {name} ({time.time() - t:.1f}s)")
            except Exception:
                failed += 1
                print("FAIL", name)
                traceback.print_exc()
    sys.exit(1 if failed else 0)
