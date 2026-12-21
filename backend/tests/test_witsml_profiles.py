import unittest
from services.witsml_profiles import RigProfile, RigWellBinding, RigCurve, instantiate_template, publish_values, validate_catalog


class RigProfilesTests(unittest.TestCase):
    def test_two_rigs_have_distinct_sources_units_and_wells(self):
        a = RigProfile('rig-a', 'Rig A', 'land')
        b = RigProfile('rig-b', 'Rig B', 'offshore')
        ba = RigWellBinding('rig-a', 'well-a', 'bore-a', 'device-a')
        bb = RigWellBinding('rig-b', 'well-b', 'bore-b', 'device-b')
        validate_catalog((a, b), (ba, bb))
        with self.assertRaises(ValueError):
            validate_catalog((a, b), (ba, RigWellBinding('rig-b', 'well-a', 'other-bore', 'device-b')))
        ca = RigCurve('rig-a', 'field-a', 'LOAD', 'klbf', 'already scaled x0.45', 'ton', 'ton', True, True, 'rig A test evidence')
        cb = RigCurve('rig-b', 'field-b', 'LOAD', 'kN', 'none', 'kN', 'kN', True, True, 'rig B test evidence')
        self.assertEqual(publish_values(a, ba, 'well-a', 'bore-a', 'device-a', (ca,), {'field-a': 12}), {'LOAD': 12.0})
        self.assertEqual(publish_values(b, bb, 'well-b', 'bore-b', 'device-b', (cb,), {'field-b': 70}), {'LOAD': 70.0})
        self.assertEqual(publish_values(a, ba, 'well-a', 'bore-a', 'device-a', (ca,), {}), {'LOAD': None})
        with self.assertRaises(ValueError):
            publish_values(a, bb, 'well-b', 'bore-b', 'device-b', (ca,), {'field-a': 12})
        with self.assertRaises(ValueError):
            publish_values(a, ba, 'well-a', 'bore-a', 'device-a', (cb,), {'field-b': 70})

    def test_template_requires_per_rig_review_and_no_double_scaling(self):
        curve = RigCurve('rig-a', 'field', 'LOAD', 'lb', 'x0.45', 'ton', 'ton', True, True, 'approved')
        clone = instantiate_template((curve,), 'rig-b')[0]
        self.assertFalse(clone.enabled)
        self.assertFalse(clone.verified)
        self.assertEqual(clone.verification_evidence, '')
        with self.assertRaises(ValueError):
            RigCurve('rig-b', 'field', 'LOAD', 'lb', 'x0.45', 'ton', 'kN', True, True, 'approved')
        with self.assertRaises(ValueError):
            RigCurve('rig-b', 'field', 'LOAD', 'lb', 'x0.45', 'ton', 'ton', True, False, '')


if __name__ == '__main__':
    unittest.main()
