import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PARSER = ROOT / "scripts" / "parse_cfdi_xml.py"
PRIVATE_FIXTURES = ROOT / "private_fixtures"


@unittest.skipUnless(PRIVATE_FIXTURES.is_dir(), "private_fixtures directory is absent")
class PrivateFixtureTests(unittest.TestCase):
    def test_private_xml_has_only_controlled_exit_codes(self):
        for path in sorted(PRIVATE_FIXTURES.glob("*.xml")):
            with self.subTest(filename=path.name):
                result = subprocess.run(
                    [sys.executable, str(PARSER), str(path)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                )
                self.assertIn(result.returncode, (0, 2, 3))


if __name__ == "__main__":
    unittest.main()
