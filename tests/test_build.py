import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build  # noqa: E402


class Serial(unittest.TestCase):
    def test_cta_2063_manufacturer_code(self):
        # 4-char code, hex length char E = 14, then 14 characters
        self.assertEqual(build.split_serial("2224ELV502026080001")["mfr_code"], "2224")

    def test_length_char_must_match(self):
        self.assertIsNone(build.split_serial("2224FLV502026080001")["mfr_code"])

    def test_letters_o_and_i_are_not_allowed(self):
        self.assertIsNone(build.split_serial("1581OABC")["mfr_code"])


if __name__ == "__main__":
    unittest.main()
