import unittest
from datetime import datetime, timedelta, timezone
from services.telemetry_contract import (convert_units_to_metric, FIELD_REGISTRY,
    DISCRETE_FIELDS, record_quality, reset_aware_delta, apply_dashboard_mapping)
from services.timescale import TimescaleWrapper


class ContractTests(unittest.TestCase):
    def test_rop_one_conversion_for_each_transport(self):
        for transport in ('HTTP latest', 'WebSocket', 'History', 'EDR', 'Reports', 'Export'):
            with self.subTest(transport=transport):
                result = convert_units_to_metric({'ROP': 100, 'BH': 20})
                self.assertEqual(result['ROP'], 30.48)
                self.assertEqual(result['BlockPosition'], 20)
                self.assertEqual(convert_units_to_metric(result)['ROP'], 30.48)

    def test_null_zero_invalid(self):
        self.assertIsNone(convert_units_to_metric({'ROP': None})['ROP'])
        self.assertEqual(convert_units_to_metric({'ROP': 0})['ROP'], 0)
        self.assertIsNone(convert_units_to_metric({'ROP': float('nan')})['ROP'])
        self.assertIsNone(convert_units_to_metric({'ROP': 'invalid'})['ROP'])

    def test_distinct_rotary_and_legacy_tong(self):
        result = convert_units_to_metric({'TORQUE': 5, 'TONG_TRQ': .495})
        self.assertEqual(result['Torque'], 5)
        self.assertEqual(result['TongTorque'], 990)
        self.assertNotEqual(FIELD_REGISTRY['Torque']['physical_quantity'], FIELD_REGISTRY['TongTorque']['physical_quantity'])
        self.assertIn('CONFIRMATION', FIELD_REGISTRY['TongTorque']['confirmation'])

    def test_stale_not_zero_per_tag_and_alias(self):
        now = datetime.now(timezone.utc)
        row = {'WOH': 10, 'RPM': 0, '_quality': {
            'WOH': record_quality(10, now-timedelta(seconds=60), now),
            'RPM': record_quality(0, now, now)}}
        apply_dashboard_mapping(row, {'WOH': 'HookLoad'})
        result = convert_units_to_metric(row)
        self.assertIsNone(result['HookLoad'])
        self.assertEqual(result['_quality']['WOH']['last_value'], 10)
        self.assertEqual(result['_quality']['HookLoad']['quality'], 'STALE')
        self.assertEqual(result['RPM'], 0)

    def test_latest_metadata_reports_partial_without_zeroing_state(self):
        now = datetime.now(timezone.utc)
        result = {'WOB': None, 'RPM': 0, '_quality': {
            'WOB': record_quality(10, now-timedelta(seconds=60), now),
            'RPM': record_quality(0, now, now)}}
        result['_quality']['WOB']['last_value'] = 10
        TimescaleWrapper._append_latest_metadata(result, now, now)
        self.assertIsNone(result['WOB'])
        self.assertEqual(result['_quality']['WOB']['last_value'], 10)
        self.assertEqual(result['RPM'], 0)
        self.assertEqual(result['_quality_state'], 'PARTIAL')

    def test_states_and_counters_are_not_analog(self):
        for key in ('activity', 'SLIPS_STAT', 'STROKES1', 'STROKES2', 'TOT_STRK'):
            self.assertIn(key, DISCRETE_FIELDS)
        self.assertEqual(FIELD_REGISTRY['SLIPS_STAT']['aggregation'], 'last')
        self.assertEqual(FIELD_REGISTRY['STROKES1']['total_aggregation'], 'reset_aware_delta')
        self.assertEqual(convert_units_to_metric({'SLIPS_STAT':1065353216})['SLIPS_STAT'], 1065353216)

    def test_counter_resets_and_missing(self):
        self.assertEqual(reset_aware_delta([100,110,3,8]), 18)
        self.assertEqual(reset_aware_delta([0,0]), 0)
        self.assertIsNone(reset_aware_delta([100,None,110]))

    def test_timescale_history_bucket_and_absolute_time_validation(self):
        self.assertEqual(TimescaleWrapper._bucket_seconds(2 * 60 * 60), 30)
        self.assertEqual(TimescaleWrapper._bucket_seconds(24 * 60 * 60), 120)
        self.assertEqual(TimescaleWrapper._utc('2026-09-06T10:00:00Z').isoformat(), '2026-09-06T10:00:00+00:00')
        with self.assertRaises(ValueError):
            TimescaleWrapper._utc('2026-09-06T10:00:00')


if __name__ == '__main__':
    unittest.main()
