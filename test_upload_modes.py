import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from leonida_player_tool import App


class UploadModeTests(unittest.TestCase):
    def test_changed_cover_and_one_time_full_upload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            song = root / "Track"
            song.mkdir()
            remote = {"song.mp3": b"audio", "cover.jpg": b"old", "info.json": b"{}"}
            for name, data in remote.items():
                (song / name).write_bytes(data)
            (song / "notes.txt").touch()
            ftp = Mock()
            ftp.nlst.side_effect = lambda: list(remote)
            ftp.size.side_effect = lambda name: len(remote[name])
            ftp.storbinary.side_effect = lambda cmd, f: remote.update({cmd[5:]: f.read()})
            app = Mock(upload_state={})
            def upload(mode):
                ftp.storbinary.reset_mock()
                App.upload_tree(app, ftp, root, "/player", "console", mode=mode)
                return {call.args[0][5:] for call in ftp.storbinary.call_args_list}

            self.assertEqual(upload("changed"), set(remote))
            cover = song / "cover.jpg"
            previous = cover.stat()
            cover.write_bytes(b"new")
            os.utime(cover, ns=(previous.st_atime_ns, previous.st_mtime_ns))
            self.assertEqual(upload("missing"), set())
            self.assertEqual(upload("changed"), {"cover.jpg"})
            self.assertEqual(remote["cover.jpg"], b"new")
            self.assertEqual(upload("all"), set(remote))
            self.assertEqual(upload("changed"), set())
