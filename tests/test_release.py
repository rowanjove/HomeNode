"""Release privacy guards use synthetic fixtures only."""
import contextlib
import io
import ipaddress
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from privacy_check import check
from release_files import public_files

class Release(unittest.TestCase):
    def test_public_inventory_excludes_runtime_and_local_artifacts(self):
        for path in public_files():
            self.assertFalse(set(path.relative_to(ROOT).parts) & {"state", "__pycache__", ".test-output", "node_modules", "release"})
            self.assertNotEqual(path.name, "devices.json")

    def test_non_example_ip_and_compressed_copy_are_rejected(self):
        import gzip
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            path = Path(folder) / "sample.txt"
            # Deliberately synthetic private network fixture, never published as data.
            path.write_text(str(ipaddress.IPv4Address(0x0A000001)), encoding="utf-8")
            for target in (path, path.with_suffix(".gz")):
                if target.suffix == ".gz": target.write_bytes(gzip.compress(path.read_bytes()))
                with patch("privacy_check.public_files", return_value=[target]):
                    with self.assertRaises(SystemExit): check()
            path.write_text("192.0.2.10", encoding="utf-8")
            with patch("privacy_check.public_files", return_value=[path]), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(check(), [path])

if __name__ == "__main__": unittest.main()
