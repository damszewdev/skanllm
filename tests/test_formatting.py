import unittest

from skanllm_core.formatting import format_eta, format_speed


class FormattingTests(unittest.TestCase):
    def test_eta_uses_floor_and_two_units(self):
        self.assertEqual(format_eta(0), "0 s")
        self.assertEqual(format_eta(50), "50 s")
        self.assertEqual(format_eta(59.9), "59 s")
        self.assertEqual(format_eta(60), "1 min")
        self.assertEqual(format_eta(90), "1 min 30 s")
        self.assertEqual(format_eta(3599), "59 min 59 s")
        self.assertEqual(format_eta(3600), "1h")
        self.assertEqual(format_eta(4500), "1h 15 min")
        self.assertEqual(format_eta(90000), "1 d 1 h")
        self.assertEqual(format_eta(172800), "2 d")
        self.assertEqual(format_eta(None), "0 s")

    def test_slow_speed_switches_to_pages_per_minute(self):
        self.assertEqual(format_speed(0.4), (24.0, "min"))
        self.assertEqual(format_speed(0.1), (6.0, "min"))
        self.assertEqual(format_speed(0.5), (0.5, "s"))
        self.assertEqual(format_speed(2.0), (2.0, "s"))


if __name__ == "__main__":
    unittest.main()
