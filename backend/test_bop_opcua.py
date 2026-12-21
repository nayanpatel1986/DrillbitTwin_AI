import os
import unittest
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException
from services.bop_opcua import Config, normalize, status, validate


class BopOpcUaTests(unittest.IsolatedAsyncioTestCase):
    def test_feedback_requires_both_boolean_values(self):
        for values, expected in [
            ({"pipe_open": True}, "Unknown"),
            ({"pipe_open": True, "pipe_close": True}, "Unknown"),
            ({"pipe_open": False, "pipe_close": False}, "Unknown"),
            ({"pipe_open": 1, "pipe_close": 0}, "Unknown"),
            ({"pipe_open": True, "pipe_close": False}, "Open"),
            ({"pipe_open": False, "pipe_close": True}, "Closed"),
        ]:
            self.assertEqual(normalize(values)[1]["pipe"], expected)

    def test_missing_pressure_is_not_zero(self):
        self.assertEqual(normalize({"AnnularPressure": 0, "ManifoldPressure": float("nan")})[0], {"AnnularPressure": 0})

    def test_bar_source_is_converted_to_psi(self):
        pressures, _ = normalize({"AnnularPressure": 10, "ManifoldPressure": 20}, {"AnnularPressure": "bar"})
        self.assertAlmostEqual(pressures["AnnularPressure"], 145.03773773)
        self.assertEqual(pressures["ManifoldPressure"], 20)

    def test_invalid_endpoints_and_mappings_rejected(self):
        for cfg in (Config(endpoint="http://host:4840"), Config(endpoint="opc.tcp://u:p@host:4840"),
                    Config(nodes={"unrecognized": "ns=2;s=Tag"}), Config(enabled=True)):
            with self.assertRaises(HTTPException):
                validate(cfg)

    async def test_default_and_uncommissioned_never_connect(self):
        with patch.dict(os.environ, {"DRILLBIT_ISOLATED_TEST": "0", "BOP_OPCUA_ALLOW_READ": "0"}), \
             patch("services.bop_opcua.load_config", return_value=Config()) as config, \
             patch("services.bop_opcua.read_nodes", new_callable=AsyncMock) as read:
            self.assertEqual((await status())["status"], "Disabled")
            config.return_value = Config(enabled=True, endpoint="opc.tcp://host:4840", nodes={"AnnularPressure": "ns=2;s=Example"})
            self.assertEqual((await status())["status"], "Not commissioned")
            with patch.dict(os.environ, {"DRILLBIT_ISOLATED_TEST": "1", "BOP_OPCUA_ALLOW_READ": "1"}):
                self.assertEqual((await status())["status"], "Disabled in isolated mode")
            read.assert_not_awaited()
