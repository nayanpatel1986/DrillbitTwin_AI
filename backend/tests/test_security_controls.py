"""Security controls: PLC write gate, Manager PIN lockout, reserved preferences, token redaction.

No database, PLC or network: endpoint functions are called directly with fakes.
"""
import asyncio
import inspect
import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

os.environ.setdefault("JWT_SECRET", "test-secret")
os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi import HTTPException  # noqa: E402

import auth.pin as pin  # noqa: E402
import auth.router as auth_router  # noqa: E402
import services.edge_sync as edge_sync  # noqa: E402
import services.modbus_router as modbus_router  # noqa: E402
import services.preferences as preferences  # noqa: E402


class FakeQuery:
    def __init__(self, rows):
        self.rows = rows
        self.address = None

    def filter(self, *conditions):
        for cond in conditions:
            # ModbusRegister.address == N  ->  remember N so first() can pick the row
            if getattr(getattr(cond, "left", None), "key", None) == "address":
                self.address = cond.right.value
        return self

    def first(self):
        if self.address is None:
            return self.rows.get("device")
        return self.rows.get(("register", self.address))


class FakeDB:
    def __init__(self, rows):
        self.rows = rows

    def query(self, model):
        return FakeQuery(self.rows if model.__name__ == "ModbusRegister" else {"device": self.rows.get("device")})


DEVICE = SimpleNamespace(id=1, ip_address="10.0.0.5", port=502, slave_id=1)
OPERATOR = SimpleNamespace(username="op1", role="operator")


def run(coro):
    return asyncio.run(coro)


class ManagerPinTests(unittest.TestCase):
    def setUp(self):
        pin.reset_pin_failures()
        self.env = patch.dict(os.environ, {"MANAGER_PIN": "4821"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        pin.reset_pin_failures()

    def test_correct_pin_passes(self):
        pin.check_manager_pin("4821", "op1")

    def test_wrong_pin_is_403_not_401(self):
        # 401 would log the user out in the frontend
        with self.assertRaises(HTTPException) as ctx:
            pin.check_manager_pin("0000", "op1")
        self.assertEqual(ctx.exception.status_code, 403)

    def test_lockout_after_repeated_failures(self):
        for _ in range(pin.MAX_FAILURES):
            with self.assertRaises(HTTPException):
                pin.check_manager_pin("0000", "op1")
        with self.assertRaises(HTTPException) as ctx:
            pin.check_manager_pin("4821", "op1")  # even the right PIN is refused while locked
        self.assertEqual(ctx.exception.status_code, 429)
        pin.check_manager_pin("4821", "op2")  # other users are unaffected

    def test_missing_pin_does_not_count_towards_lockout(self):
        for _ in range(pin.MAX_FAILURES + 2):
            with self.assertRaises(HTTPException) as ctx:
                pin.check_manager_pin(None, "op1")
            self.assertEqual(ctx.exception.status_code, 403)
        pin.check_manager_pin("4821", "op1")

    def test_unconfigured_pin_is_refused(self):
        with patch.dict(os.environ, {"MANAGER_PIN": ""}):
            with self.assertRaises(HTTPException) as ctx:
                pin.check_manager_pin("4821", "op1")
        self.assertEqual(ctx.exception.status_code, 503)

    def test_verify_pin_requires_operator_login(self):
        dep = inspect.signature(auth_router.verify_pin).parameters["current_user"].default
        self.assertIs(dep.dependency, auth_router.require_operator_or_admin)


class ModbusWriteGateTests(unittest.TestCase):
    def setUp(self):
        pin.reset_pin_failures()

    def test_writes_disabled_by_default(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("MODBUS_WRITE_ENABLED", None)
            with self.assertRaises(HTTPException) as ctx:
                modbus_router.require_writes_enabled()
        self.assertEqual(ctx.exception.status_code, 403)
        with patch.dict(os.environ, {"MODBUS_WRITE_ENABLED": "true"}):
            modbus_router.require_writes_enabled()

    def test_every_write_route_is_gated(self):
        for route in modbus_router.router.routes:
            deps = [d.dependency for d in route.dependencies]
            self.assertIn(modbus_router.require_writes_enabled, deps, route.path)

    def test_non_exempt_float_needs_pin(self):
        writer = AsyncMock(return_value={"success": True})
        payload = modbus_router.WriteFloatRequest(device_id=1, address=9999, value=1.0)
        with patch.dict(os.environ, {"MANAGER_PIN": "4821"}), \
                patch.object(modbus_router.modbus_writer, "write_float", writer):
            with self.assertRaises(HTTPException) as ctx:
                run(modbus_router.write_float(payload, db=FakeDB({"device": DEVICE}), x_safety_pin=None, user=OPERATOR))
            self.assertEqual(ctx.exception.status_code, 403)
            writer.assert_not_called()
            run(modbus_router.write_float(payload, db=FakeDB({"device": DEVICE}), x_safety_pin="4821", user=OPERATOR))
            writer.assert_awaited_once()

    def test_exempt_float_address_needs_no_pin(self):
        writer = AsyncMock(return_value={"success": True})
        payload = modbus_router.WriteFloatRequest(device_id=1, address=1242, value=100.0)
        with patch.object(modbus_router.modbus_writer, "write_float", writer):
            run(modbus_router.write_float(payload, db=FakeDB({"device": DEVICE}), x_safety_pin=None, user=OPERATOR))
        writer.assert_awaited_once()

    def test_coil_always_needs_pin(self):
        writer = AsyncMock(return_value={"success": True})
        payload = modbus_router.WriteCoilRequest(device_id=1, address=0, value=True)
        with patch.dict(os.environ, {"MANAGER_PIN": "4821"}), \
                patch.object(modbus_router.modbus_writer, "write_coil", writer):
            with self.assertRaises(HTTPException):
                run(modbus_router.write_coil(payload, db=FakeDB({"device": DEVICE}), x_safety_pin="1111", user=OPERATOR))
        writer.assert_not_called()

    def test_bulk_write_applies_register_limits(self):
        writer = AsyncMock(return_value={"success": True})
        limited = SimpleNamespace(min_value=0.0, max_value=50.0, scale=1.0, unit="bar")
        db = FakeDB({"device": DEVICE, ("register", 101): limited})
        payload = modbus_router.WriteBulkRegistersRequest(device_id=1, address=100, values=[10, 60])
        with patch.dict(os.environ, {"MANAGER_PIN": "4821"}), \
                patch.object(modbus_router.modbus_writer, "write_registers", writer):
            with self.assertRaises(HTTPException) as ctx:
                run(modbus_router.write_registers_bulk(payload, db=db, x_safety_pin="4821", user=OPERATOR))
        self.assertEqual(ctx.exception.status_code, 400)
        writer.assert_not_called()

    def test_zero_scale_does_not_crash_limit_check(self):
        reg = SimpleNamespace(min_value=0.0, max_value=10.0, scale=0, unit="")
        modbus_router._check_limits(FakeDB({("register", 5): reg}), 1, 5, 3)


class PreferenceTests(unittest.TestCase):
    def test_reserved_keys_refused_for_read_and_write(self):
        for key in ("sync_config", "etp_config", "analytics_data_mode", "mud_pump_config_1"):
            with self.assertRaises(HTTPException) as ctx:
                preferences.get_preference(key, db=None, _=None)
            self.assertEqual(ctx.exception.status_code, 403, key)
            with self.assertRaises(HTTPException) as ctx:
                run(preferences.set_preference(key, value={}, db=None, _=None))
            self.assertEqual(ctx.exception.status_code, 403, key)

    def test_malformed_key_refused(self):
        with self.assertRaises(HTTPException) as ctx:
            preferences.get_preference("../x" + "a" * 200, db=None, _=None)
        self.assertEqual(ctx.exception.status_code, 400)

    def test_ui_keys_still_allowed(self):
        for key in ("rig_name", "edr-main", "edr-genset-dg1", "drillingTwinLayout_admin_v11"):
            preferences._check_key(key)

    def test_get_requires_login(self):
        dep = inspect.signature(preferences.get_preference).parameters["_"].default
        self.assertIs(dep.dependency, preferences.get_current_user)


class SyncConfigTests(unittest.TestCase):
    def test_device_token_never_returned(self):
        with patch.object(edge_sync, "ca_status", return_value={}):
            out = edge_sync._public_sync_config({"centralUrl": "https://c", "deviceToken": "s3cret"})
        self.assertNotIn("deviceToken", out)
        self.assertTrue(out["deviceTokenSet"])


if __name__ == "__main__":
    unittest.main()
