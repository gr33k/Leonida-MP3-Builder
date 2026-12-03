#!/usr/bin/env python3
"""Build and optionally FTP-upload Leonida Player song folders."""

import ftplib
import difflib
import json
import os
import re
import shutil
import struct
import tkinter as tk
import urllib.parse
import urllib.request

try:
    import keyring
except ImportError:
    keyring = None
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

MAX_SONGS = 256
MAX_MP3 = 64 * 1024 * 1024
INVALID = re.compile(r'[\\/:"*?<>|]')
KEYRING_SERVICE = "Leonida MP3 Builder FTP"


def safe_name(value):
    # Keep readable words, but remove punctuation that creates odd folder names.
    value = re.sub(r"[^\w\s-]", "", value, flags=re.UNICODE)
    value = re.sub(r"[_]+", " ", value)
    value = re.sub(r"\s+", " ", value).strip(" .-_")
    if not value or value in {".", ".."}:
        raise ValueError("Song folder name is empty or invalid.")
    return value


def cover_dimensions(path):
    """Return (width, height, progressive) for PNG/JPEG; reject other formats."""
    with open(path, "rb") as f:
        data = f.read(2 * 1024 * 1024)
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        return struct.unpack(">II", data[16:24]) + (False,)
    if not data.startswith(b"\xff\xd8"):
        raise ValueError("Cover must be a JPG or PNG.")
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        while i < len(data) and data[i] == 0xFF:
            i += 1
        if i >= len(data):
            break
        marker = data[i]
        i += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if i + 2 > len(data):
            break
        length = int.from_bytes(data[i:i + 2], "big")
        if length < 2 or i + length > len(data):
            break
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height, width = struct.unpack(">HH", data[i + 3:i + 7])
            return width, height, marker in (0xC2, 0xC6, 0xCA, 0xCE)
        i += length
    raise ValueError("Could not read the JPG cover dimensions.")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Leonida MP3 Builder")
        self.geometry("930x570")
        self.minsize(760, 430)
        self.songs = []
        self.selected_song_path = None
        self.editing_song_path = None
        self.config_path = Path.home() / ".leonida_player" / "settings.json"
        self.saved_settings = self.load_settings()
        self.last_output_dir = self.load_output_dir()
        self.upload_state_path = self.config_path.parent / "uploads.json"
        self.upload_state = self.load_upload_state()
        if self.last_output_dir is None:
            self.last_output_dir = Path(self.saved_settings.get("output_dir", Path.home() / "Documents" / "LeonidaPlayer"))
        self.saved_host = self.saved_settings.get("ps5_host", "")
        self.remote_path = tk.StringVar(value="/data/leonida/player")
        self.only_new = tk.BooleanVar(value=False)
        self._ui()
        self.protocol("WM_DELETE_WINDOW", self.close_app)

    def load_settings(self):
        try:
            return json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}

    def load_output_dir(self):
        value = self.saved_settings.get("output_dir")
        return Path(value) if value else None

    def save_output_dir(self, path):
        self.last_output_dir = Path(path)
        self.save_settings()

    def save_settings(self):
        self.saved_settings["output_dir"] = str(self.last_output_dir)
        self.saved_settings["ps5_host"] = self.host.get().strip() if hasattr(self, "host") else self.saved_host
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            json.dumps(self.saved_settings, indent=2), encoding="utf-8")

    def close_app(self):
        self.save_settings()
        self.destroy()

    def load_upload_state(self):
        try:
            return json.loads(self.upload_state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save_upload_state(self):
        self.upload_state_path.parent.mkdir(parents=True, exist_ok=True)
        self.upload_state_path.write_text(
            json.dumps(self.upload_state, indent=2), encoding="utf-8")

    def _ui(self):
        top = ttk.Frame(self, padding=10)
        top.pack(fill="x")
        ttk.Button(top, text="Add songs (MP3)…", command=self.add_songs).pack(side="left")
        ttk.Button(top, text="Remove selected", command=self.remove_selected).pack(side="left", padx=8)
        ttk.Button(top, text="Find metadata + covers for all", command=self.lookup_all).pack(side="left", padx=4)
        ttk.Button(top, text="PS5 library…", command=self.show_remote_library).pack(side="left", padx=4)
        ttk.Button(top, text="Local builds…", command=self.show_local_library).pack(side="left", padx=4)
        ttk.Label(top, text="Add songs for audio; choose a cover for the selected song.").pack(side="left", padx=10)

        cols = ("file", "title", "artist", "cover")
        self.table = ttk.Treeview(self, columns=cols, show="headings", selectmode="browse")
        for col, label, width in (
            ("file", "Source MP3 / local folder", 330), ("title", "Title / folder", 210),
            ("artist", "Artist", 170), ("cover", "Cover", 180)):
            self.table.heading(col, text=label)
            self.table.column(col, width=width, anchor="w")
        self.table.pack(fill="both", expand=True, padx=10)
        self.table.bind("<<TreeviewSelect>>", self.select_song)

        edit = ttk.LabelFrame(self, text="Selected song", padding=8)
        edit.pack(fill="x", padx=10, pady=8)
        self.title_var, self.artist_var, self.cover_var = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.auto_match = tk.BooleanVar(value=True)
        for col, (label, var) in enumerate((("Title", self.title_var), ("Artist", self.artist_var))):
            ttk.Label(edit, text=label).grid(row=0, column=col * 2, sticky="w", padx=4)
            entry = ttk.Entry(edit, textvariable=var, width=30 if col == 0 else 24)
            entry.grid(row=0, column=col * 2 + 1, sticky="ew", padx=4)
            entry.bind("<FocusIn>", self.remember_edit_target)
            entry.bind("<KeyRelease>", self.capture_edit_draft)
            entry.bind("<FocusOut>", self.capture_edit_draft)
        ttk.Label(edit, text="Cover image").grid(row=1, column=0, sticky="w", padx=4, pady=(7, 0))
        ttk.Entry(edit, textvariable=self.cover_var, state="readonly").grid(
            row=1, column=1, columnspan=3, sticky="ew", padx=4, pady=(7, 0))
        ttk.Button(edit, text="Choose cover…", command=self.choose_cover).grid(
            row=1, column=4, padx=4, pady=(7, 0))
        ttk.Button(edit, text="Find cover online", command=self.fetch_cover).grid(
            row=1, column=5, padx=4, pady=(7, 0))
        ttk.Button(edit, text="Remove cover", command=self.clear_cover).grid(
            row=1, column=6, padx=4, pady=(7, 0))
        edit.columnconfigure(1, weight=1)
        edit.columnconfigure(3, weight=1)

        bottom = ttk.Frame(self, padding=10)
        bottom.pack(fill="x")
        ttk.Button(bottom, text="Build folders…", command=self.build).pack(side="left")
        ttk.Checkbutton(bottom, text="Auto-match metadata online during build", variable=self.auto_match).pack(side="left", padx=8)
        ttk.Button(bottom, text="Settings…", command=self.settings).pack(side="left", padx=4)
        ttk.Checkbutton(bottom, text="Only upload new songs", variable=self.only_new).pack(side="left", padx=4)
        ttk.Separator(bottom, orient="vertical").pack(side="left", fill="y", padx=12)
        self.host = tk.StringVar(value=self.saved_host)
        ttk.Label(bottom, text="PS5 IP:").pack(side="left")
        host_entry = ttk.Entry(bottom, textvariable=self.host, width=18)
        host_entry.pack(side="left", padx=5)
        host_entry.bind("<FocusOut>", lambda _event: self.save_settings())
        ttk.Button(bottom, text="Build + Upload to FTP", command=self.build_upload).pack(side="left", padx=5)
        ttk.Label(bottom, text="FTP port 2121").pack(side="left", padx=7)
        remote = ttk.Frame(self, padding=(10, 0, 10, 6))
        remote.pack(fill="x")
        ttk.Label(remote, text="FTP destination path:").pack(side="left")
        ttk.Entry(remote, textvariable=self.remote_path).pack(side="left", fill="x", expand=True, padx=6)
        self.status = tk.StringVar(value="Ready")
        ttk.Label(self, textvariable=self.status, anchor="w", padding=(10, 0, 10, 8)).pack(fill="x")

    def settings(self):
        selected = filedialog.askdirectory(
            title="Choose where generated song folders are saved",
            initialdir=str(self.last_output_dir) if self.last_output_dir.exists() else str(Path.home()))
        if selected:
            try:
                self.save_output_dir(selected)
                self.status.set(f"Build folder: {self.last_output_dir}")
            except OSError as e:
                messagebox.showerror("Settings could not be saved", str(e))

    def add_songs(self):
        paths = filedialog.askopenfilenames(title="Select MP3 songs", filetypes=[("MP3 audio", "*.mp3")])
        for raw in paths:
            p = Path(raw)
            if p.suffix.lower() != ".mp3" or any(s["path"] == p for s in self.songs):
                continue
            if len(self.songs) >= MAX_SONGS:
                messagebox.showwarning("Song limit", f"Maximum is {MAX_SONGS} songs.")
                break
            stem = p.stem
            artist, title = ("", stem)
            if " - " in stem:
                artist, title = stem.split(" - ", 1)
            self.songs.append({"path": p, "title": safe_name(title) or "Untitled",
                               "artist": artist, "cover": "", "matched": False})
        self.refresh()

    def remove_selected(self):
        i = self.current()
        if i is None:
            return
        removed_path = self.songs[i]["path"].resolve()
        del self.songs[i]
        if self.selected_song_path is not None and self.selected_song_path.resolve() == removed_path:
            self.selected_song_path = None
        self.refresh()
        self.title_var.set("")
        self.artist_var.set("")
        self.cover_var.set("")

    def refresh(self):
        self.table.delete(*self.table.get_children())
        for i, s in enumerate(self.songs):
            source_label = (f"Local build · {s['path'].parent.name}"
                            if s["path"].name.lower() == "song.mp3" else s["path"].name)
            self.table.insert("", "end", iid=str(i), values=(
                source_label, s["title"], s["artist"], Path(s["cover"]).name if s["cover"] else "—"))
        if self.selected_song_path is not None:
            for i, song in enumerate(self.songs):
                if song["path"].resolve() == self.selected_song_path.resolve():
                    self.table.selection_set(str(i))
                    self.table.focus(str(i))
                    break

    def current(self):
        selected = self.table.selection()
        if selected:
            index = int(selected[0])
            if 0 <= index < len(self.songs):
                self.selected_song_path = self.songs[index]["path"].resolve()
                return index
        if self.selected_song_path is not None:
            for index, song in enumerate(self.songs):
                if song["path"].resolve() == self.selected_song_path.resolve():
                    return index
        return None

    def select_song(self, _event=None):
        i = self.current()
        if i is not None:
            s = self.songs[i]
            self.title_var.set(s.get("_draft_title", s["title"]))
            self.artist_var.set(s.get("_draft_artist", s["artist"]))
            self.cover_var.set(s["cover"])

    def sync_selected_editor(self):
        i = self.current()
        if i is not None:
            song = self.songs[i]
            self.title_var.set(song.get("_draft_title", song["title"]))
            self.artist_var.set(song.get("_draft_artist", song["artist"]))
            self.cover_var.set(song["cover"])

    def remember_edit_target(self, _event=None):
        i = self.current()
        if i is not None:
            self.editing_song_path = self.songs[i]["path"].resolve()

    def capture_edit_draft(self, _event=None):
        if self.editing_song_path is None:
            return
        selected = self.table.selection()
        if selected:
            selected_path = self.songs[int(selected[0])]["path"].resolve()
            if selected_path != self.editing_song_path:
                return
        for song in self.songs:
            if song["path"].resolve() == self.editing_song_path:
                song["_draft_title"] = self.title_var.get()
                song["_draft_artist"] = self.artist_var.get()
                return

    def save_edit(self, _event=None):
        """Commit pending title/artist drafts when building, not while typing."""
        selected_index = self.current()
        if selected_index is not None:
            self.songs[selected_index]["_draft_title"] = self.title_var.get()
            self.songs[selected_index]["_draft_artist"] = self.artist_var.get()
        for i, song in enumerate(self.songs):
            if "_draft_title" not in song and "_draft_artist" not in song:
                continue
            title = song.pop("_draft_title", song["title"])
            artist = song.pop("_draft_artist", song["artist"])
            song["title"] = safe_name(title) if title.strip() else song["title"]
            song["artist"] = artist.strip()
            item = str(i)
            if self.table.exists(item):
                self.table.set(item, "title", song["title"])
                self.table.set(item, "artist", song["artist"])
        i = self.current()
        if i is not None:
            self.title_var.set(self.songs[i]["title"])
            self.artist_var.set(self.songs[i]["artist"])
            self.editing_song_path = self.songs[i]["path"].resolve()

    def choose_cover(self):
        i = self.current()
        if i is None:
            messagebox.showinfo("Select a song", "Select a song first.")
            return
        p = filedialog.askopenfilename(filetypes=[("Cover images", "*.jpg *.jpeg *.png")])
        if p:
            self.songs[i]["cover"] = p
            self.cover_var.set(p)
            self.table.set(str(i), "cover", Path(p).name)

    def clear_cover(self):
        i = self.current()
        if i is not None:
            if not self.songs[i].get("cover"):
                self.status.set("This song has no cover assigned.")
                return
            if not messagebox.askyesno(
                    "Remove cover",
                    "Remove this song's cover?\n\nThe original image file will not be deleted. "
                    "Build + Upload will remove the generated/PS5 cover (unless Only upload new songs is enabled).",
                    parent=self):
                return
            self.songs[i]["cover"] = ""
            self.cover_var.set("")
            self.table.set(str(i), "cover", "—")
            self.status.set(f"Removed cover assignment for {self.songs[i]['title']}.")

    def fetch_cover(self):
        i = self.current()
        if i is None:
            messagebox.showinfo("Select a song", "Select a song first.")
            return
        song = self.songs[i]
        title_input = self.title_var.get().strip()
        artist_input = self.artist_var.get().strip()
        query_song = dict(song, title=title_input or song["title"],
                          artist=artist_input or song["artist"])
        song["_draft_title"] = title_input
        song["_draft_artist"] = artist_input
        try:
            self.lookup_song(query_song, self.lookup_term(query_song))
            song.update(title=query_song["title"], artist=query_song["artist"],
                        cover=query_song["cover"], matched=True)
            song.pop("_draft_title", None)
            song.pop("_draft_artist", None)
            self.title_var.set(song["title"])
            self.artist_var.set(song["artist"])
            self.cover_var.set(song["cover"])
            self.refresh()
            self.editing_song_path = song["path"].resolve()
            self.status.set(f"Matched metadata for {song['title']}")
        except Exception as e:
            messagebox.showerror("Song lookup failed", f"Could not find matching metadata:\n{e}")

    @staticmethod
    def lookup_term(song):
        path = Path(song["path"])
        title = song.get("_draft_title", song.get("title", "")).strip()
        artist = song.get("_draft_artist", song.get("artist", "")).strip()
        if title and artist:
            return f"{title} {artist}"
        if title:
            return title
        return path.stem

    @staticmethod
    def lookup_song(song, filename):
        query = urllib.parse.urlencode({"q": filename})
        url = "https://api.deezer.com/search?" + query
        request = urllib.request.Request(url, headers={"User-Agent": "LeonidaPlayerBuilder/1.0"})
        with urllib.request.urlopen(request, timeout=12) as response:
            results = json.loads(response.read().decode("utf-8")).get("data", [])
        if not results:
            raise ValueError(f"No online match for “{filename}”.")
        def normalized(value):
            return re.sub(r"[^a-z0-9]+", "", value.lower())

        title_query = normalized(song.get("_draft_title", song.get("title", "")))
        artist_query = normalized(song.get("_draft_artist", song.get("artist", "")))

        def match_score(item):
            title = normalized(item.get("title", ""))
            artist = normalized(item.get("artist", {}).get("name", ""))
            title_score = difflib.SequenceMatcher(None, title_query, title).ratio() if title_query else 0
            artist_score = difflib.SequenceMatcher(None, artist_query, artist).ratio() if artist_query else 0
            return 0.8 * title_score + 0.2 * artist_score

        match = max(results, key=match_score)
        if title_query and match_score(match) < 0.5:
            raise ValueError("Online results did not closely match this song's title. Choose a cover manually.")
        title = safe_name(match.get("title", "")) or song["title"]
        artist = match.get("artist", {}).get("name", "").strip() or song["artist"]
        art_url = match.get("album", {}).get("cover_xl")
        if not art_url:
            raise ValueError(f"Found “{title}”, but it has no cover art.")
        request = urllib.request.Request(art_url, headers={"User-Agent": "LeonidaPlayerBuilder/1.0"})
        with urllib.request.urlopen(request, timeout=15) as response:
            image = response.read(10 * 1024 * 1024 + 1)
        if len(image) > 10 * 1024 * 1024:
            raise ValueError("Downloaded cover exceeds 10 MB.")
        cache = Path.home() / ".leonida_player" / "covers"
        cache.mkdir(parents=True, exist_ok=True)
        cover_path = cache / (safe_name(title) + ".jpg")
        cover_path.write_bytes(image)
        song.update(title=title, artist=artist, cover=str(cover_path))
        song.pop("_draft_title", None)
        song.pop("_draft_artist", None)
        song["matched"] = True

    def lookup_all(self):
        if not self.songs:
            messagebox.showinfo("No songs", "Add MP3 files first.")
            return
        failures = []
        pending = [s for s in self.songs if not s.get("matched")]
        if not pending:
            messagebox.showinfo("Already searched", "All songs have already been matched. Add more songs or use Build to refresh them.")
            return
        for n, song in enumerate(pending, 1):
            self.status.set(f"Searching {n}/{len(pending)}: {song['path'].name}")
            self.update_idletasks()
            try:
                self.lookup_song(song, self.lookup_term(song))
            except Exception as e:
                failures.append(f"{song['path'].name}: {e}")
        self.refresh()
        self.sync_selected_editor()
        if failures:
            messagebox.showwarning("Search finished with misses",
                                   f"Matched {len(pending) - len(failures)} of {len(pending)} songs.\n\n" +
                                   "\n".join(failures[:10]))
        else:
            messagebox.showinfo("Search complete", f"Found metadata and cover art for all {len(pending)} songs.")
        self.status.set(f"Search complete: {len(pending) - len(failures)}/{len(pending)} matched")

    def build(self, output_dir=None, ask_for_folder=False):
        self.save_edit()
        if not self.songs:
            messagebox.showwarning("No songs", "Add at least one MP3 file.")
            return None
        if self.auto_match.get():
            failures = []
            pending = [song for song in self.songs if not song.get("matched")]
            for n, song in enumerate(pending, 1):
                self.status.set(f"Looking up metadata {n}/{len(self.songs)}: {song['path'].name}")
                self.update_idletasks()
                try:
                    self.lookup_song(song, self.lookup_term(song))
                except Exception as e:
                    failures.append(f"{song['path'].name}: {e}")
            self.refresh()
            self.sync_selected_editor()
            if failures and not messagebox.askyesno(
                    "Some matches failed",
                    f"{len(failures)} song(s) could not be matched online. Build using their current metadata?\n\n" +
                    "\n".join(failures[:8])):
                self.status.set("Build cancelled.")
                return None
        dest = Path(output_dir or self.last_output_dir)
        dest = Path(dest)
        try:
            self.make_folders(dest)
            self.save_output_dir(dest)
        except Exception as e:
            messagebox.showerror("Could not build", str(e))
            return None
        self.status.set(f"Built {len(self.songs)} song folders in {dest}")
        return Path(dest)

    def make_folders(self, root):
        if len(self.songs) > MAX_SONGS:
            raise ValueError(f"Maximum is {MAX_SONGS} songs.")
        seen = set()
        prepared = []
        for s in self.songs:
            src = s["path"]
            if not src.is_file() or src.stat().st_size > MAX_MP3:
                raise ValueError(f"{src.name} is missing or larger than 64 MB.")
            folder = safe_name(s["title"] or src.stem)
            if folder.casefold() in seen:
                raise ValueError(f"Duplicate song folder name: {folder}")
            seen.add(folder.casefold())
            cover = s["cover"]
            if cover:
                w, h, progressive = cover_dimensions(cover)
                if w > 2048 or h > 2048 or progressive:
                    raise ValueError(f"Cover must be non-progressive and at most 2048×2048: {cover}")
            prepared.append((s, folder, cover))
        root.mkdir(parents=True, exist_ok=True)
        for s, folder, cover in prepared:
            out = root / folder
            out.mkdir(parents=True, exist_ok=True)
            song_target = out / "song.mp3"
            if s["path"].resolve() != song_target.resolve():
                shutil.copy2(s["path"], song_target)
            info_path = out / "info.json"
            info_contents = json.dumps({
                "title": s["title"].strip() or folder,
                "artist": s["artist"].strip()
            }, ensure_ascii=False, indent=2)
            if not info_path.exists() or info_path.read_text(encoding="utf-8") != info_contents:
                info_path.write_text(info_contents, encoding="utf-8")
            cover_names = ("cover.jpg", "cover.jpeg", "cover.png")
            if cover:
                ext = ".png" if Path(cover).suffix.lower() == ".png" else ".jpg"
                cover_target = out / ("cover" + ext)
                for name in cover_names:
                    stale = out / name
                    if stale != cover_target and stale.exists():
                        stale.unlink()
                if Path(cover).resolve() != cover_target.resolve():
                    shutil.copy2(cover, cover_target)
            else:
                for name in cover_names:
                    stale = out / name
                    if stale.exists():
                        stale.unlink()

    def build_upload(self):
        # Build from the current song list into the configured local folder,
        # then upload that output directly without asking for a folder.
        root = self.build(output_dir=self.last_output_dir)
        if root is None:
            return
        host = self.host.get().strip()
        if not host:
            host = simpledialog.askstring("PS5 FTP", "PS5 IP address:")
        if not host:
            return
        target = self.remote_path.get().strip()
        if not target.startswith("/"):
            messagebox.showerror("Invalid FTP path", "Destination must be an absolute path beginning with /.")
            return
        credentials = self.ftp_credentials(host)
        if credentials is None:
            return
        user, password = credentials
        try:
            self.status.set(f"Connecting to {host}:2121…")
            self.update_idletasks()
            with self.ftp_login(host, user, password) as ftp:
                remote_folders = self.remote_folders(ftp, target)
                file_count, skipped, existing_count = self.upload_tree(
                    ftp, root, target, host, remote_folders, only_new=self.only_new.get())
            self.status.set(
                f"Upload complete: {file_count} uploaded, {skipped} existing files skipped; "
                f"{existing_count} folders already existed.")
            messagebox.showinfo("Upload complete",
                                f"Uploaded {file_count} changed/new files; skipped {skipped} existing/unchanged files. "
                                f"{existing_count} song folders already existed.\n\n"
                                f"From: {root}\nTo: {target} on {host}.")
        except Exception as e:
            self.status.set("FTP upload failed.")
            messagebox.showerror("FTP upload failed", str(e))

    def ftp_credentials(self, host):
        dialog = tk.Toplevel(self)
        dialog.title("FTP credentials")
        dialog.transient(self)
        dialog.resizable(False, False)
        dialog.grab_set()
        dialog.columnconfigure(1, weight=1)
        saved = {}
        if keyring is not None:
            try:
                stored = keyring.get_password(KEYRING_SERVICE, host)
                if stored:
                    saved = json.loads(stored)
            except Exception:
                saved = {}
        ttk.Label(dialog, text="Username (blank for anonymous):").grid(row=0, column=0, sticky="w", padx=10, pady=(12, 4))
        username = ttk.Entry(dialog, width=34)
        username.grid(row=0, column=1, padx=10, pady=(12, 4))
        username.insert(0, saved.get("username", ""))
        ttk.Label(dialog, text="Password:").grid(row=1, column=0, sticky="w", padx=10, pady=4)
        password = ttk.Entry(dialog, width=34, show="*")
        password.grid(row=1, column=1, padx=10, pady=4)
        password.insert(0, saved.get("password", ""))
        remember = tk.BooleanVar(value=bool(saved))
        remember_box = ttk.Checkbutton(
            dialog, text="Remember securely in the OS credential store", variable=remember)
        remember_box.grid(row=2, column=0, columnspan=2, sticky="w", padx=10, pady=6)
        if keyring is None:
            remember_box.state(["disabled"])
            ttk.Label(dialog, text="Secure credential storage requires: pip install keyring",
                      foreground="#a33").grid(row=3, column=0, columnspan=2, sticky="w", padx=10)
        result = {"value": None}

        def submit():
            login = username.get()
            secret = password.get()
            if remember.get() and keyring is not None:
                try:
                    keyring.set_password(
                        KEYRING_SERVICE, host,
                        json.dumps({"username": login, "password": secret}))
                except Exception as e:
                    messagebox.showerror(
                        "Could not save credentials securely",
                        f"Credentials will be used for this connection only.\n\n{e}",
                        parent=dialog)
            elif not remember.get() and saved and keyring is not None:
                try:
                    keyring.delete_password(KEYRING_SERVICE, host)
                except Exception:
                    pass
            result["value"] = (login, secret)
            dialog.destroy()

        def cancel():
            dialog.destroy()

        buttons = ttk.Frame(dialog)
        buttons.grid(row=4, column=0, columnspan=2, sticky="e", padx=10, pady=10)
        ttk.Button(buttons, text="Cancel", command=cancel).pack(side="right", padx=(6, 0))
        ttk.Button(buttons, text="Connect", command=submit).pack(side="right")
        dialog.bind("<Return>", lambda _event: submit())
        dialog.bind("<Escape>", lambda _event: cancel())
        dialog.update_idletasks()
        dialog.lift()
        dialog.attributes("-topmost", True)
        dialog.after(400, lambda: dialog.attributes("-topmost", False) if dialog.winfo_exists() else None)
        username.focus_set()
        self.wait_window(dialog)
        return result["value"]

    @staticmethod
    def ftp_login(host, user, password):
        ftp = ftplib.FTP()
        ftp.connect(host, 2121, timeout=15)
        if user:
            ftp.login(user, password)
        else:
            try:
                ftp.login("anonymous", password)
            except ftplib.error_perm:
                if password:
                    ftp.quit()
                    raise
                ftp.login()
        ftp.set_pasv(True)
        return ftp

    @staticmethod
    def remote_folders(ftp, target):
        ftp.cwd(target)
        names = ftp.nlst()
        folders = set()
        for name in names:
            name = name.rstrip("/").split("/")[-1]
            if not name or name in (".", ".."):
                continue
            try:
                ftp.cwd(name)
                folders.add(name)
                ftp.cwd(target)
            except ftplib.error_perm:
                try:
                    ftp.cwd(target)
                except ftplib.error_perm:
                    pass
        ftp.cwd(target)
        return folders

    def show_remote_library(self):
        host = self.host.get().strip()
        if not host:
            host = simpledialog.askstring("PS5 FTP", "PS5 IP address:", parent=self)
        if not host:
            return
        target = self.remote_path.get().strip()
        if not target.startswith("/"):
            messagebox.showerror("Invalid FTP path", "Destination must be an absolute path beginning with /.")
            return
        credentials = self.ftp_credentials(host)
        if credentials is None:
            return
        user, password = credentials
        ftp = None
        try:
            self.status.set(f"Reading PS5 library from {target}…")
            self.update_idletasks()
            ftp = self.ftp_login(host, user, password)
            ftp.sock.settimeout(300)
            names = sorted(self.remote_folders(ftp, target), key=str.casefold)
            action, selected_indices = self.show_checklist(
                f"PS5 library — {host}", names,
                f"{len(names)} remote song folders at {target}. Check songs to delete.",
                "from PS5")
            selected = [names[n] for n in selected_indices]
            if action == "delete" and selected and messagebox.askyesno(
                    "Delete PS5 songs",
                    f"Permanently delete {len(selected)} selected song folder(s) from {target}?",
                    parent=self):
                deleted = 0
                for name in selected:
                    ftp.cwd(target)
                    ftp.cwd(name)
                    for entry in ftp.nlst():
                        entry = entry.rstrip("/").split("/")[-1]
                        if not entry or entry in (".", ".."):
                            continue
                        try:
                            ftp.delete(entry)
                        except ftplib.error_perm:
                            # Only remove files; never recursively delete unknown
                            # nested folders from a song directory.
                            continue
                    ftp.cwd(target)
                    ftp.rmd(name)
                    deleted += 1
                self.status.set(f"Deleted {deleted} PS5 song folders.")
                messagebox.showinfo("PS5 library", f"Deleted {deleted} song folder(s).")
            else:
                self.status.set(f"Loaded {len(names)} PS5 song folders.")
        except Exception as e:
            self.status.set("Could not read PS5 library.")
            messagebox.showerror("PS5 library failed", str(e))
        finally:
            if ftp is not None:
                try:
                    ftp.quit()
                except Exception:
                    ftp.close()

    def show_local_library(self):
        root = self.last_output_dir
        if not root.is_dir():
            messagebox.showinfo("Local builds", f"No built song folders found at:\n{root}")
            return
        folders = [p for p in sorted(root.iterdir()) if p.is_dir() and (p / "song.mp3").is_file()]
        labels = []
        for folder in folders:
            title = folder.name
            info = folder / "info.json"
            try:
                title = json.loads(info.read_text(encoding="utf-8")).get("title", title)
            except (OSError, ValueError, TypeError):
                pass
            labels.append(f"{title}  —  {folder.name}")
        action, selected_indices = self.show_checklist(
            "Local builds", labels,
            f"{len(folders)} built song folders in {root}. Check songs to delete.",
            "locally", "Add to main song list")
        selected = [folders[n] for n in selected_indices]
        if action == "add":
            added = 0
            for folder in selected:
                mp3 = folder / "song.mp3"
                if any(song["path"].resolve() == mp3.resolve() for song in self.songs):
                    continue
                title, artist, cover = folder.name, "", ""
                try:
                    info = json.loads((folder / "info.json").read_text(encoding="utf-8"))
                    title = info.get("title", title)
                    artist = info.get("artist", "")
                except (OSError, ValueError, TypeError):
                    pass
                cover_file = next((p for p in (folder / "cover.jpg", folder / "cover.jpeg", folder / "cover.png")
                                   if p.is_file()), None)
                if cover_file:
                    cover = str(cover_file)
                self.songs.append({"path": mp3, "title": title, "artist": artist,
                                   "cover": cover, "matched": True})
                added += 1
            self.refresh()
            self.status.set(f"Added {added} local song(s) to the song list.")
        elif action == "delete" and selected and messagebox.askyesno(
                "Delete local builds",
                f"Permanently delete {len(selected)} selected folder(s) and their files?",
                parent=self):
            errors = []
            for folder in selected:
                try:
                    shutil.rmtree(folder)
                except OSError as e:
                    errors.append(f"{folder.name}: {e}")
            if errors:
                messagebox.showerror("Some folders could not be deleted", "\n".join(errors[:10]))
            else:
                messagebox.showinfo("Local builds", f"Deleted {len(selected)} local song folder(s).")
            self.status.set(f"Local builds: {len(selected) - len(errors)} deleted.")

    def show_checklist(self, title, items, description, action_label, extra_action_label=None):
        dialog = tk.Toplevel(self)
        dialog.title(title)
        dialog.geometry("540x520")
        dialog.minsize(420, 300)
        dialog.transient(self)
        ttk.Label(dialog, text=description, wraplength=450).pack(anchor="w", padx=12, pady=10)
        select_all = tk.BooleanVar(value=False)
        ttk.Checkbutton(dialog, text="Select all", variable=select_all).pack(anchor="w", padx=12)
        listing = ttk.Frame(dialog)
        listing.pack(fill="both", expand=True, padx=12, pady=6)
        canvas = tk.Canvas(listing, highlightthickness=0)
        scrollbar = ttk.Scrollbar(listing, orient="vertical", command=canvas.yview)
        body = ttk.Frame(canvas)
        body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=body, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        selected_vars = [tk.BooleanVar(value=False) for _ in items]

        def toggle_all(*_):
            for var in selected_vars:
                var.set(select_all.get())

        select_all.trace_add("write", toggle_all)
        for item, var in zip(items, selected_vars):
            ttk.Checkbutton(body, text=item, variable=var).pack(anchor="w", fill="x", pady=2)
        result = {"action": "close", "indices": []}

        def finish(action):
            result["action"] = action
            result["indices"] = [n for n, var in enumerate(selected_vars) if var.get()]
            dialog.destroy()

        buttons = ttk.Frame(dialog)
        buttons.pack(fill="x", padx=12, pady=10, side="bottom")
        ttk.Separator(dialog, orient="horizontal").pack(fill="x", padx=12)
        ttk.Button(buttons, text="Close", command=dialog.destroy).pack(side="right")
        tk.Button(buttons, text=f"Delete selected {action_label}",
                  command=lambda: finish("delete"), bg="#a93636", fg="white",
                  activebackground="#862929", activeforeground="white",
                  relief="flat", padx=12, pady=6, cursor="hand2").pack(side="right", padx=8)
        if extra_action_label:
            tk.Button(buttons, text=f"＋  {extra_action_label}",
                      command=lambda: finish("add"), bg="#286c55", fg="white",
                      activebackground="#205440", activeforeground="white",
                      relief="flat", padx=12, pady=6, cursor="hand2").pack(side="left")
        dialog.grab_set()
        dialog.wait_window()
        return result["action"], result["indices"]

    def upload_tree(self, ftp, root, target, host, remote_folders=None, only_new=False):
        # Fail loudly rather than guessing relative to a server's chroot/root.
        # This avoids accidentally creating /data/data/... on chrooted FTP servers.
        ftp.cwd(target)
        folders = [folder for folder in sorted(root.iterdir()) if folder.is_dir()]
        remote_folders = {name.casefold() for name in (remote_folders or set())}
        existing_count = sum(folder.name.casefold() in remote_folders for folder in folders)
        total = sum(1 for folder in folders for file in folder.iterdir() if file.is_file())
        sent = 0
        skipped = 0
        # v2 invalidates the old cache: earlier builds could leave files in
        # the parent folder because directory navigation happened per-file.
        cache_key = f"{host}|{target}|v2"
        cache = self.upload_state.setdefault(cache_key, {})
        for folder in folders:
            if not folder.is_dir():
                continue
            try:
                ftp.mkd(folder.name)
            except ftplib.error_perm:
                pass
            ftp.cwd(folder.name)
            try:
                remote_files = {
                    name.rstrip("/").split("/")[-1].casefold()
                    for name in ftp.nlst()
                }
            except ftplib.all_errors:
                remote_files = None
            if not only_new:
                local_covers = {
                    p.name.casefold() for p in folder.iterdir()
                    if p.is_file() and p.name.casefold() in {"cover.jpg", "cover.jpeg", "cover.png"}
                }
                remote_cover_names = {"cover.jpg", "cover.jpeg", "cover.png"}
                known_remote_covers = (remote_files & remote_cover_names
                                       if remote_files is not None else remote_cover_names)
                for name in known_remote_covers - local_covers:
                    try:
                        ftp.delete(name)
                    except ftplib.error_perm:
                        pass
            for file in folder.iterdir():
                if file.is_file():
                    rel = f"{folder.name}/{file.name}"
                    stat = file.stat()
                    signature = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
                    prior = cache.get(rel)
                    remote_size = None
                    try:
                        response = ftp.size(file.name)
                        remote_size = int(response) if response is not None else None
                    except ftplib.error_perm as e:
                        if not str(e).startswith(("500", "502", "504")):
                            remote_size = None
                        else:
                            remote_size = "UNSUPPORTED"
                    remote_exists = (file.name.casefold() in remote_files
                                     if remote_files is not None else None)
                    if only_new and (remote_exists is True or
                                     (remote_exists is None and isinstance(remote_size, int))):
                        skipped += 1
                        continue
                    unchanged = (
                        remote_exists is not False
                        and prior == signature
                        and (remote_size == stat.st_size
                             or (remote_size == "UNSUPPORTED" and remote_exists is True))
                    )
                    if unchanged:
                        skipped += 1
                    else:
                        sent += 1
                        self.status.set(f"Uploading {sent}/{total}: {rel}")
                        self.update_idletasks()
                        with file.open("rb") as stream:
                            ftp.storbinary(f"STOR {file.name}", stream)
                        cache[rel] = signature
                        self.save_upload_state()
            # Return to the library root only after all files for this song
            # have been uploaded into its folder.
            ftp.cwd(target)
        return sent, skipped, existing_count


if __name__ == "__main__":
    App().mainloop()
