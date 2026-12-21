import unittest
from types import SimpleNamespace
from unittest.mock import patch
from services.witsml_history import merge_timestamp_rows, validate_window, read_assigned_page
from services.witsml_publishing import ChannelMapping, PublishedLog


class HistorySafetyTests(unittest.TestCase):
    def setUp(self):
        self.log = PublishedLog('well', 'bore', 'log', (
            ChannelMapping('WOH', 'HKLD', 'ton', True),
            ChannelMapping('RPM', 'RPM', 'rpm', True),
        ))
        self.start = '2026-01-01T00:00:00Z'
        self.stop = '2026-01-01T01:00:00Z'

    def test_rejects_unscoped_or_invalid_windows(self):
        for args in [('', self.start, self.stop, 5), ('DAQ', self.stop, self.start, 5),
                     ('DAQ', self.start, self.stop, 0), ('DAQ', self.start, self.stop, 1001)]:
            with self.assertRaises(ValueError):
                validate_window(*args)

    def test_merges_same_timestamp_without_filling_gaps(self):
        rows = merge_timestamp_rows([
            {'time': self.start, 'fields': {'WOH': 0}},
            {'time': self.start, 'fields': {'RPM': 42}},
            {'time': self.stop, 'fields': {'WOH': 3}},
        ], self.log)
        self.assertEqual(rows[0][1], {'HKLD': 0.0, 'RPM': 42.0})
        self.assertEqual(rows[1][1], {'HKLD': 3.0, 'RPM': None})

    def test_conflicting_samples_are_not_silently_overwritten(self):
        with self.assertRaises(ValueError):
            merge_timestamp_rows([{'time': self.start, 'fields': {'WOH': 1}},
                                  {'time': self.start, 'fields': {'WOH': 2}}], self.log)

    def test_open_assignment_remains_bounded_by_requested_window(self):
        assignment = SimpleNamespace(device_name='DAQ', well_id=1, wellbore_uid='bore',
                                     starts_at=self.start, ends_at=None)
        with patch('services.witsml_history.read_raw_page', return_value={'rows': [], 'next_after': None}) as read:
            read_assigned_page('engine', assignment, 1, 'bore', self.log, self.start, self.stop, limit=5)
            self.assertIsNone(read.call_args.kwargs['end_exclusive'])
            self.assertEqual(read.call_args.args[4].isoformat(), '2026-01-01T01:00:00+00:00')
        with self.assertRaises(ValueError):
            read_assigned_page('engine', assignment, 2, 'bore', self.log, self.start, self.stop)
        with self.assertRaises(ValueError):
            read_assigned_page('engine', assignment, 1, 'bore', self.log, '2025-12-31T23:59:59Z', self.stop)

    def test_closed_assignment_keeps_exclusive_end(self):
        assignment = SimpleNamespace(device_name='DAQ', well_id=1, wellbore_uid='bore',
                                     starts_at=self.start, ends_at=self.stop)
        with patch('services.witsml_history.read_raw_page', return_value={'rows': [], 'next_after': None}) as read:
            read_assigned_page('engine', assignment, 1, 'bore', self.log, self.start, self.stop)
            self.assertEqual(read.call_args.kwargs['end_exclusive'].isoformat(), '2026-01-01T01:00:00+00:00')
        with self.assertRaises(ValueError):
            read_assigned_page('engine', assignment, 1, 'bore', self.log, self.start, '2026-01-01T01:00:01Z')


if __name__ == '__main__':
    unittest.main()
