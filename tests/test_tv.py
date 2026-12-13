import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock, patch
import tkinter as tk
from tkinter import ttk

from leonida_player_tool import (App, check_stream, clean_episode_name, collect_video_files,
                                convert_for_tv, parse_m3u, probe_media, render_m3u,
                                sanitize_media_name, show_name_for)


class TvHelpersTests(unittest.TestCase):
    def test_names_are_console_safe_and_unique(self):
        self.assertEqual(sanitize_media_name("Café del Mar: Live?"), "Cafe del Mar Live.ts")
        self.assertEqual(sanitize_media_name("CON"), "TV channel.ts")
        self.assertEqual(sanitize_media_name("Show", ".ts", {"Show.ts"}), "Show (2).ts")
        self.assertEqual(sanitize_media_name("  ..  "), "TV channel.ts")
        self.assertLessEqual(len(sanitize_media_name("x" * 200)), 67)

    def test_folder_scan_takes_videos_in_episode_order(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / "Season 1"
            folder.mkdir()
            for name in ("Show - S01E10 - Finale.mkv", "Show - S01E02 - Mijo.mp4",
                         "Show - S01E02 - Mijo.nfo", "thumb.jpg", "notes.txt"):
                (folder / name).write_bytes(b"x")
            files = collect_video_files([folder])
            self.assertEqual([f.name for f in files],
                             ["Show - S01E02 - Mijo.mp4", "Show - S01E10 - Finale.mkv"])

    def test_season_folder_is_named_after_its_show(self):
        self.assertEqual(show_name_for(Path(r"Z:\TV_Shows\Better Call Saul\Season 1")),
                         "Better Call Saul")
        self.assertEqual(show_name_for(Path(r"Z:\TV_Shows\Better Call Saul\S01")), "Better Call Saul")
        self.assertEqual(show_name_for(Path(r"Z:\TV_Shows\Better Call Saul")), "Better Call Saul")

    def test_release_tags_are_dropped_from_display_names(self):
        self.assertEqual(clean_episode_name("Better Call Saul - S01E01 - Uno Bluray-1080p"),
                         "Better Call Saul - S01E01 - Uno")
        self.assertEqual(clean_episode_name("Show.S01E02.720p.WEB-DL.x264"), "Show S01E02")
        self.assertEqual(clean_episode_name("Marathon"), "Marathon")

    def test_playlist_round_trip_keeps_attrs_and_names(self):
        text = ('\ufeff#EXTM3U\n#EXTINF:-1 group-title="Movies" tvg-logo="x.png",My Movie\n'
                "https://example.com/movie.m3u8\n#EXTINF:-1,Local\n/data/leonida/tv/Local.ts\n")
        channels = parse_m3u(text)
        self.assertEqual([c["name"] for c in channels], ["My Movie", "Local"])
        self.assertEqual(channels[0]["group"], "Movies")
        self.assertEqual(channels[0]["logo"], "x.png")
        self.assertEqual(parse_m3u(render_m3u(channels)), channels)


class StreamCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ts = (b"\x47" + b"\0" * 187) * 3

        class Handler(BaseHTTPRequestHandler):
            routes = {
                "/ok.m3u8": (200, "application/vnd.apple.mpegurl",
                             b"#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=800000,CODECS=\"avc1.4d401f,mp4a.40.2\"\na.m3u8\n"),
                "/enc.m3u8": (200, "application/vnd.apple.mpegurl",
                              b"#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI=\"key.bin\"\n#EXTINF:4,\na.ts\n"),
                "/hevc.m3u8": (200, "application/vnd.apple.mpegurl",
                               b"#EXTM3U\n#EXT-X-STREAM-INF:CODECS=\"hvc1.1.6.L93.B0\"\na.m3u8\n"),
                "/live.ts": (200, "video/mp2t", ts),
                "/login.ts": (401, "text/plain", b"no"),
            }

            def do_GET(self):
                status, kind, body = self.routes.get(self.path, (404, "text/plain", b"missing"))
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def test_hls_and_mpeg_ts(self):
        self.assertEqual(check_stream(self.base + "/ok.m3u8")[0], "OK")
        self.assertEqual(check_stream(self.base + "/live.ts")[0], "OK")

    def test_rejects_what_the_menu_cannot_play(self):
        self.assertEqual(check_stream("https://example.com/stream.mpd")[0], "Unsupported")
        self.assertEqual(check_stream(self.base + "/enc.m3u8")[0], "Encrypted")
        self.assertEqual(check_stream(self.base + "/hevc.m3u8")[0], "Unsupported")
        self.assertEqual(check_stream(self.base + "/login.ts")[0], "Login")

    def test_local_path_is_not_requested(self):
        self.assertEqual(check_stream("/data/leonida/tv/show.ts")[0], "Local")


@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not installed")
class ConversionTests(unittest.TestCase):
    def test_convert_keeps_h264_and_caps_resolution(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            source = folder / "clip.mp4"
            subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                            "testsrc=size=2560x1440:rate=24:duration=2", "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", str(source)], check=True)
            target = convert_for_tv(source, folder / "clip.ts")
            info = probe_media(target)
            self.assertEqual(info["video"], "h264")
            self.assertEqual((info["width"], info["height"]), (1920, 1080))


class RemoteTvLibraryTests(unittest.TestCase):
    def test_lists_and_deletes_remote_tv_files(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(Path, "home", return_value=Path(directory)):
            app = App()
            app.update()
            ftp = MagicMock()
            ftp.__enter__.return_value = ftp
            sizes = {"tv.m3u": 100, "Episode 1.ts": 1000, "Episode 2.ts": 2000}
            ftp.size.side_effect = lambda name: sizes.get(name)
            ftp.nlst.return_value = ["Episode 1.ts", "Episode 2.ts"]
            app.host.set("127.0.0.1")
            app.tv_channels = [{"name": "Episode 1", "source": "/data/leonida/tv/Episode 1.ts"}]
            app.save_tv_channels()

            def walk(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from walk(child)

            def interact():
                library = next(w for w in app.winfo_children()
                               if isinstance(w, tk.Toplevel) and w.title() == "PS5 TV library")
                widgets = list(walk(library))
                table = next(w for w in widgets if isinstance(w, ttk.Treeview))
                self.assertEqual(set(table.get_children()), {"Episode 1.ts", "Episode 2.ts"})
                self.assertEqual(table.set("Episode 1.ts", "playlist"), "✓")
                table.selection_set(("Episode 1.ts", "Episode 2.ts"))
                with patch("leonida_player_tool.messagebox.askyesno", return_value=True):
                    next(w for w in widgets if isinstance(w, ttk.Button)
                         and w["text"] == "Delete selected…").invoke()
                ftp.delete.assert_any_call("Episode 1.ts")
                ftp.delete.assert_any_call("Episode 2.ts")
                ftp.storbinary.assert_called()
                self.assertEqual(app.tv_channels, [])
                next(w for w in widgets if isinstance(w, ttk.Button) and w["text"] == "Close").invoke()

            app.show_tv_menu()
            library_button = next(w for w in walk(app) if w.winfo_class() in ("TButton", "Button")
                                  and w["text"] == "PS5 TV library…")
            with patch.object(app, "ftp_login", return_value=ftp):
                app.after(200, interact)
                library_button.invoke()
            app.destroy()


class TvWindowTests(unittest.TestCase):
    def test_window_renames_checks_and_removes_channels(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(Path, "home", return_value=Path(directory)):
            home = Path(directory)
            media = home / "tv"
            media.mkdir()
            video = media / "show.ts"
            video.write_bytes(b"\x47" + b"\0" * 376)
            app = App()
            app.update()
            app.host.set("127.0.0.1")
            app.tv_channels = [
                {"name": "Show", "source": "/data/leonida/tv/show.ts", "kind": "Local video",
                 "status": "Ready", "local": str(video)},
                {"name": "Live", "source": "https://example.com/live.m3u8", "kind": "Stream",
                 "status": "OK"}]
            app.save_tv_channels()
            done = []

            def walk(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from walk(child)

            def inspect():
                dialog = next(w for w in app.winfo_children() if isinstance(w, tk.Toplevel))
                widgets = list(walk(dialog))
                table = next(w for w in widgets if isinstance(w, ttk.Treeview))
                self.assertEqual(len(table.get_children()), 2)
                table.selection_set("0")
                with patch("leonida_player_tool.simpledialog.askstring", return_value="Renamed"), \
                        patch("leonida_player_tool.check_stream", return_value=("OK", ["test"])):
                    next(w for w in widgets if isinstance(w, ttk.Button) and w["text"] == "Rename").invoke()
                    self.assertEqual(table.set("0", "name"), "Renamed")
                    self.assertIn("Renamed", app.tv_playlist_path.read_text(encoding="utf-8"))
                    next(w for w in widgets if isinstance(w, ttk.Button) and w["text"] == "Check all").invoke()
                    self.assertEqual(table.set("0", "status"), "Ready")
                ftp = MagicMock()
                ftp.__enter__.return_value = ftp
                ftp.nlst.return_value = ["show.ts"]
                ftp.size.side_effect = lambda name: video.stat().st_size if name == "show.ts" else None
                ftp.retrbinary.side_effect = lambda command, callback: callback(
                    b"#EXTM3U\nhttps://example.com/live.m3u8\n")
                with patch.object(app, "ftp_login", return_value=ftp):
                    next(w for w in widgets if isinstance(w, ttk.Button)
                         and w["text"] == "Check PS5 sync").invoke()
                self.assertEqual(table.set("0", "ps5"), "Synced")
                self.assertEqual(table.set("1", "ps5"), "In playlist")
                next(w for w in widgets if isinstance(w, ttk.Button) and w["text"] == "Remove").invoke()
                self.assertEqual(len(app.tv_channels), 1)
                done.append(True)
                dialog.destroy()

            app.show_tv_menu()
            app.after_idle(inspect)
            app.update()
            self.assertTrue(done)
            self.assertIn("Live", app.tv_playlist_path.read_text(encoding="utf-8"))
            app.destroy()
