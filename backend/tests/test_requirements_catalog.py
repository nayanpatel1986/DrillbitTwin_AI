"""Requirements catalogue: every referenced input exists; status rules. Run: python tests/test_requirements_catalog.py"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from services import requirements_catalog as rqc  # noqa: E402
from services.drilling_analytics import DEFAULT_CONFIG, SIGNALS  # noqa: E402

ISO = lambda t: "t"  # noqa: E731


def _ctx(**kw):
    c = {"tags": {}, "cfg": dict(DEFAULT_CONFIG), "saved_cfg": {}, "defaults": DEFAULT_CONFIG, "unverified_tags": [], "records": [], "active_bit": None,
         "programme": None, "rig_profile": {}, "well": None, "offsets_n": 0, "iso": ISO}
    c.update(kw)
    return c


def test_catalogue_consistent():
    ids = {i["id"] for i in rqc.INPUTS}
    assert len(ids) == len(rqc.INPUTS), "duplicate input id"
    for f in rqc.FEATURES:
        for x in f[3] + f[4]:
            assert x in ids, f"{f[2]} references unknown input {x}"
    for x in rqc.ENTER_FIRST:
        assert x in ids
    for i in rqc.INPUTS:
        if i["check"][0] == "tag":
            assert i["check"][1] in SIGNALS
        if i["check"][0] == "cfg":
            assert i["check"][1] in DEFAULT_CONFIG, i["check"][1]
        assert i["where"] and i["when"] and i["unit"] is not None and i["type"] in rqc.TYPE_LABEL


def test_empty_real_setup_blocks_and_flags():
    out = rqc.evaluate(_ctx())
    st = {i["id"]: i["status"] for i in out["inputs"]}
    assert st["tag:depth"] == "unmapped" and st["rec:mud_mw"] == "missing" and st["prg:datum"] == "missing"
    assert st["cfg:stand_length_m"] == "unverified"          # factory default, not saved
    assert st["cfg:torque_unit"] == "missing"
    assert all(f["status"] == "Blocked" for f in out["features"] if f["required"])
    assert out["groups"]["C_calculated"] and out["groups"]["D_not_implemented"]


def test_tags_records_and_programme():
    tags = {"depth": {"mapped": True, "has_data": True, "verified": True, "names": ["DEPTH"]},
            "bit_depth": {"mapped": True, "has_data": False, "verified": True, "names": ["BITDEPTH"]},
            "wob": {"mapped": True, "has_data": True, "verified": False, "names": ["WOB"]}}
    recs = [{"kind": "mud_check", "event_time": 1, "payload": {"mud_weight_sg": 1.2, "fann_600": 50, "fann_300": 30}},
            {"kind": "benchmark", "event_time": 1, "payload": {"approval": "draft"}},
            {"kind": "equipment", "event_time": 1, "payload": {"bit_size_in": 8.5}}]
    prog = {"sections": [{"md_from": 0, "md_to": 500, "wob": {"min": 2, "max": 8}}], "depth_reference": {"datum": "RKB"}, "identity": {"well_name": "W"}}
    out = rqc.evaluate(_ctx(tags=tags, records=recs, programme=prog, active_bit=recs[2], saved_cfg={"stand_length_m": 28}))
    st = {i["id"]: i for i in out["inputs"]}
    assert st["tag:depth"]["status"] == "available" and st["tag:bit_depth"]["status"] == "missing" and st["tag:wob"]["status"] == "unverified"
    assert st["rec:mud_rheo"]["status"] == "available" and st["rec:benchmark"]["status"] == "missing" and "draft" in st["rec:benchmark"]["detail"]
    assert st["prg:datum"]["status"] == "available" and st["prg:drill_ranges"]["status"] == "available" and st["cfg:stand_length_m"]["status"] == "available"
    assert st["rec:bit"]["status"] == "available"
    out2 = rqc.evaluate(_ctx(records=recs, active_bit=None))
    assert {i["id"]: i["status"] for i in out2["inputs"]}["rec:bit"] == "missing"   # bit pulled


if __name__ == "__main__":
    import inspect
    import traceback
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and inspect.isfunction(fn):
            try:
                fn()
                print("PASS", name)
            except Exception:
                failed += 1
                print("FAIL", name)
                traceback.print_exc()
    print(f"{'FAILED' if failed else 'ALL'} {failed} failed")
    sys.exit(1 if failed else 0)
