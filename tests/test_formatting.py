import unittest

from skanllm_core.formatting import format_eta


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
        self.assertEqual(format_eta(90000), "25h")
        self.assertEqual(format_eta(None), "0 s")


if __name__ == "__main__":
    unittest.main()
