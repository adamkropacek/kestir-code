import tempfile
from pathlib import Path
import unittest

from phone_parakeet import correct


class Vocabulary(unittest.TestCase):
    def test_local_only_optional_and_literal(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"terms.txt"
            line = "Please use blue stone for the project."
            self.assertEqual(correct(line, path), line)
            path.write_text("Bluestone = blue stone | bluestown ? project\n", encoding="utf-8")
            self.assertEqual(correct(line, path), "Please use Bluestone for the project.")
            self.assertEqual(correct("a blue stone", path), "a blue stone")
            keep = "project: `blue stone` bluestown.com user@bluestown.org /bluestown"
            self.assertEqual(correct(keep, path), keep)
            path.write_text("BlueStone = blue stone", encoding="utf-8")
            self.assertIn("BlueStone", correct(line, path))
            path.write_bytes(b"x"*256001)
            self.assertEqual(correct(line, path), line)
