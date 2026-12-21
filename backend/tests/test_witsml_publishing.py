import math
import unittest
from datetime import datetime, timezone

from services.witsml_publishing import ChannelMapping, PublishedLog, numeric_sample, prepare_sample, utc_timestamp


class PublishingSafetyTests(unittest.TestCase):
    def test_mapping_requires_verified_unit(self):
        with self.assertRaises(ValueError):
            ChannelMapping('WOH', 'HKLD', 'ton')
        with self.assertRaises(ValueError):
            ChannelMapping('WOH', '', 'ton', True)

    def test_timestamps_are_not_invented(self):
        for value in (None, '', '2026-01-01T12:00:00'):
            with self.assertRaises(ValueError):
                utc_timestamp(value)
        self.assertEqual(utc_timestamp('2026-01-01T12:00:00+05:30'),
                         datetime(2026, 1, 1, 6, 30, tzinfo=timezone.utc))

    def test_invalid_values_remain_missing(self):
        channel = ChannelMapping('WOH', 'HKLD', 'ton', True)
        for value in (None, True, '4', math.nan, math.inf):
            self.assertIsNone(numeric_sample({'WOH': value}, channel))
        self.assertIsNone(numeric_sample({}, channel))
        self.assertEqual(numeric_sample({'WOH': 0}, channel), 0.0)

    def test_explicit_identifiers_and_unambiguous_channels(self):
        a = ChannelMapping('WOH', 'HKLD', 'ton', True)
        b = ChannelMapping('other', 'hkld', 'ton', True)
        with self.assertRaises(ValueError):
            PublishedLog('', 'bore', 'log', (a,))
        with self.assertRaises(ValueError):
            PublishedLog('well', 'bore', 'log', (a, b))
        self.assertEqual(PublishedLog('well', 'bore', 'log', (a,)).well_uid, 'well')

    def test_sample_preserves_gaps_and_original_time(self):
        channels = (ChannelMapping('WOH', 'HKLD', 'ton', True),
                    ChannelMapping('RPM', 'RPM', 'rpm', True))
        timestamp, values = prepare_sample({'time': '2026-01-01T12:00:00Z', 'WOH': 0}, channels)
        self.assertEqual(timestamp, datetime(2026, 1, 1, 12, tzinfo=timezone.utc))
        self.assertEqual(values, {'HKLD': 0.0, 'RPM': None})


if __name__ == '__main__':
    unittest.main()
