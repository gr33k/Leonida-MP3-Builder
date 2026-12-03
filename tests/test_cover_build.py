import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from leonida_player_tool import write_cover


class CoverBuildTests(unittest.TestCase):
    def test_progressive_cover_is_resized_and_stable_across_rebuilds(self):
        source = io.BytesIO()
        Image.new("RGB", (3000, 1500)).save(source, "JPEG", progressive=True)
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "cover.jpg"
            write_cover(source.getvalue(), target)
            with Image.open(target) as image:
                self.assertEqual(image.size, (2048, 1024))
                self.assertFalse(image.info.get("progression"))
            timestamp = target.stat().st_mtime_ns
            write_cover(source.getvalue(), target)
            self.assertEqual(timestamp, target.stat().st_mtime_ns)
