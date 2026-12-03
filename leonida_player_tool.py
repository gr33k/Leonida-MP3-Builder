#!/usr/bin/env python3
"""Build and optionally FTP-upload Leonida Player song folders."""

import ftplib
import hashlib
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
import difflib
import json
import os
import re
import shutil
import io
import tempfile
import sys
import tkinter as tk
import urllib.parse
import urllib.request
import webbrowser

try:
    import keyring
except ImportError:
    keyring = None
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont
from PIL import Image, ImageDraw, ImageTk

MAX_SONGS = 256
MAX_MP3 = 64 * 1024 * 1024
INVALID = re.compile(r'[\\/:"*?<>|]')
KEYRING_SERVICE = "Leonida MP3 Builder FTP"

def search_tracks(term):
    query = urllib.parse.urlencode({"q": term})
    request = urllib.request.Request("https://api.deezer.com/search?" + query,
                                     headers={"User-Agent": "LeonidaPlayerBuilder/1.0"})
    with urllib.request.urlopen(request, timeout=12) as response:
        payload = json.load(response)
    if "error" in payload:
        raise ValueError(f"Deezer search failed: {payload['error'].get('message', 'unknown error')}")
    return payload["data"]


class MatchChoices(ValueError):
    def __init__(self, query, choices):
        super().__init__(f"Review possible matches for {query}")
        self.choices = choices


@lru_cache(maxsize=96)
def recording_thumbnail(url):
    with urllib.request.urlopen(url, timeout=8) as response:
        data = response.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise ValueError("Preview exceeds 10 MB.")
    with Image.open(io.BytesIO(data)) as image:
        image.thumbnail((144, 144), Image.Resampling.LANCZOS)
        return image.convert("RGB")


@lru_cache(maxsize=512)
def album_details(album_id):
    with urllib.request.urlopen(f"https://api.deezer.com/album/{int(album_id)}", timeout=8) as response:
        return json.load(response)


def find_recording(title, artist, original_query, album_hint="", review_every=False):
    def normalized(value):
        return "".join(c for c in value.casefold() if c.isalnum())

    # Album-rip names may still be in the queue in the old, unparsed format.
    segments = re.split(r"\s+[-–—]\s+", title.strip())
    if segments[0].isdigit() and len(segments) > 2:
        segments.pop(0)
    if len(segments) > 1 and re.fullmatch(r"\d{2,3}\s*kbps", segments[-1], re.I):
        segments.pop()
    album = album_hint
    if not artist and len(segments) >= 2:
        artist = segments.pop(0)
    if len(segments) >= 2 and not re.search(r"\b(remix|live|version|edit)\b", segments[-1], re.I):
        album = segments.pop()
    title = " - ".join(segments)
    clean = re.sub(r"^(?:track\s*)?\d{1,2}[\s._-]+", "", title, flags=re.I)
    clean = re.sub(r"\s*[\[( -]*(?:official (?:music )?(?:video|audio)|lyrics? video|320\s*kbps)[\]) ]*$",
                   "", clean, flags=re.I)
    parts = re.split(r"\s+[\[(]?(?:feat(?:uring)?|ft)\.?\s+", clean, maxsplit=1, flags=re.I)
    base = parts[0].strip() or title
    guests = parts[1].strip("()[] ") if len(parts) > 1 else ""
    main_artist = re.split(r"\s+[\[(]?(?:feat(?:uring)?|ft)\.?\s+", artist, maxsplit=1, flags=re.I)[0]
    attempts = [(" ".join(filter(None, (title, artist))), title)]
    if guests:
        first_guest = re.split(r"[,;&]|\s+and\s+", guests, maxsplit=1, flags=re.I)[0].split()
        for length in (2, 1):
            attempts.append((" ".join(filter(None, [base, main_artist, *first_guest[:length]])), base))
    attempts.append((" ".join(filter(None, [base, main_artist])), base))
    if main_artist:
        attempts.extend([(base, base), (main_artist, base)])
    seen = set()
    possible = {}
    for query, expected in attempts:
        if not query or query in seen:
            continue
        seen.add(query)
        for item in search_tracks(query):
            performer = item["artist"]["name"]
            if main_artist and normalized(performer) not in (normalized(artist), normalized(main_artist)):
                continue
            score = difflib.SequenceMatcher(None, normalized(expected), normalized(item["title"])).ratio()
            if score < 0.65 or not item.get("album", {}).get("cover_xl"):
                continue
            release = item["album"]
            key = normalized(performer), normalized(item["title"]), release.get("id") or release.get("title", "")
            rank = score
            if key not in possible or rank > possible[key][0]:
                possible[key] = (rank, item)
        ranked = sorted(possible.values(), key=lambda entry: entry[0], reverse=True)
        if ranked and ranked[0][0] >= 0.90:
            best_score, best = ranked[0]
            identity = (normalized(best["artist"]["name"]), normalized(best["title"]))
            if all((normalized(other["artist"]["name"]), normalized(other["title"])) == identity
                   or score < best_score - 0.03 for score, other in ranked[1:]):
                close = [item for score, item in ranked if score >= best_score - 0.03]
                def edition(option):
                    return bool(re.search(r"\b(deluxe|expanded|anniversary|remaster(?:ed)?|reissue)\b",
                                          option["album"].get("title", ""), re.I))

                # Consider standard editions first, even when the source file
                # names a deluxe release. Keep alternative releases for review.
                ordered = sorted(close, key=lambda opt: (
                    edition(opt), normalized(opt["album"].get("title", "")) != normalized(album)))
                preferred = None
                hinted = [opt for opt in ordered if album and not edition(opt)
                          and normalized(opt["album"].get("title", "")) == normalized(album)]
                if len(hinted) == 1:
                    preferred = hinted[0]
                elif len(ordered) == 1 and not album:
                    preferred = ordered[0]
                else:
                    originals = []
                    for option in (hinted or ordered)[:8]:
                        if not option["album"].get("id"):
                            continue
                        try:
                            details = album_details(option["album"]["id"])
                        except (OSError, ValueError):
                            continue
                        if (details.get("record_type") == "album"
                                and normalized(details.get("artist", {}).get("name", "")) == identity[0]
                                and details.get("release_date")):
                            originals.append((edition(option), details["release_date"], option))
                    if originals:
                        preferred = min(originals, key=lambda record: record[:2])[2]
                if preferred:
                    if review_every:
                        alternatives = [item for _, item in ranked if item is not preferred]
                        raise MatchChoices(original_query, [preferred, *alternatives[:7]])
                    return preferred
    if possible:
        raise MatchChoices(original_query, [item for _, item in ranked[:8]])
    raise ValueError(f"No confident match for “{original_query}”. Try entering the main artist.")


def safe_name(value):
    # Keep readable words, but remove punctuation that creates odd folder names.
    value = re.sub(r"[^\w\s-]", "", value, flags=re.UNICODE)
    value = re.sub(r"[_]+", " ", value)
    value = re.sub(r"\s+", " ", value).strip(" .-_")
    if not value or value in {".", ".."}:
        raise ValueError("Song folder name is empty or invalid.")
    return value


def write_cover(data, target):
    """Keep compatible images byte-for-byte; convert only when necessary."""
    output_format = "PNG" if target.suffix.lower() == ".png" else "JPEG"
    with Image.open(io.BytesIO(data), formats=("JPEG", "PNG")) as image:
        image.load()
        if (image.format != output_format or max(image.size) > 2048
                or image.info.get("progressive") or image.info.get("progression")):
            image.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            encoded = io.BytesIO()
            if output_format == "JPEG":
                image.convert("RGB").save(encoded, "JPEG", quality=92, progressive=False)
            else:
                image.save(encoded, "PNG")
            data = encoded.getvalue()
    if target.exists() and target.read_bytes() == data:
        return
    tmp = tempfile.NamedTemporaryFile(dir=target.parent, delete=False)
    temp_path = Path(tmp.name)
    try:
        with tmp:
            tmp.write(data)
        os.replace(temp_path, target)
    finally:
        temp_path.unlink(missing_ok=True)


class App(tk.Tk):
    def __init__(self):
        if sys.platform == "win32":
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Gr33k.LeonidaMP3Builder")
        super().__init__()
        if sys.platform == "win32":
            for name in ("TkDefaultFont", "TkTextFont", "TkHeadingFont"):
                tkfont.nametofont(name).configure(family="Segoe UI", size=10)
        icon = Path(__file__).resolve().parent / "assets" / "leonida.ico"
        with Image.open(icon) as artwork:
            self.brand = ImageTk.PhotoImage(artwork.resize((32, 32), Image.Resampling.LANCZOS))
            self.caption_icon = ImageTk.PhotoImage(artwork.resize((16, 16), Image.Resampling.LANCZOS))
            self.iconphoto(True, self.brand, self.caption_icon)
            self.iconphoto(False, self.brand, self.caption_icon)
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
        self.host = tk.StringVar(value=self.saved_host)
        self.port = int(self.saved_settings.get("ftp_port", 2121))
        self.remote_path = tk.StringVar(value=self.saved_settings.get("remote_path", "/data/leonida/player"))
        self.login = self.saved_login(self.saved_host, self.port) or {}
        self.only_new = tk.BooleanVar(value=self.saved_settings.get("only_new", False))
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
        self.saved_settings.update(ftp_port=self.port, remote_path=self.remote_path.get())
        self.saved_settings.update(only_new=self.only_new.get(), auto_match=self.auto_match.get())
        self.saved_settings["review_every"] = self.review_every.get()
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
        bg, panel, bar, ink, coral = "#14141e", "#201d2a", "#24202f", "#f5eff2", "#ff9b90"
        self.configure(bg=bg)
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure(".", background=bg, foreground=ink, fieldbackground=bg,
                        bordercolor="#463c50", lightcolor=bg, darkcolor=bg)
        style.configure("TButton", background="#393141", padding=(9, 5), borderwidth=0)
        style.map("TButton", background=[("active", "#52465d")])
        style.configure("Accent.TButton", background=coral, foreground="#291b22")
        style.map("Accent.TButton", background=[("active", "#ffb5ab")])
        style.configure("TEntry", fieldbackground=bg, insertcolor=ink, padding=5)
        style.configure("Treeview", background=bg, fieldbackground=bg, rowheight=26,
                        borderwidth=0, relief="flat")
        style.map("Treeview", background=[("selected", "#553549")], foreground=[("selected", "white")])
        style.configure("Treeview.Heading", background=bar, foreground="#c8bdce", padding=5, relief="flat")
        style.configure("Library.Treeview", rowheight=26, indent=0)
        style.layout("Library.Treeview.Item", [("Treeitem.image", {"side": "left", "sticky": ""})])
        style.configure("LibraryLink.TButton", background=bg, foreground="#ffafa3", padding=(2, 2),
                        relief="flat", borderwidth=0)
        style.map("LibraryLink.TButton", background=[("active", "#302333")])
        style.configure("Danger.TButton", background="#472833", foreground="#ffc5cb")
        style.map("Danger.TButton", background=[("active", "#643343")])
        style.configure("Vertical.TScrollbar", background="#504455", troughcolor=bg,
                        arrowcolor="#c8bdce", borderwidth=0)
        style.configure("TCheckbutton", background=panel)
        style.map("TCheckbutton", background=[("active", panel)])
        self.geometry("980x620")
        self.minsize(760, 540)

        def label(frame, text, **kwargs):
            return tk.Label(frame, text=text, bg=frame["bg"], fg=ink, **kwargs)

        header = tk.Frame(self, bg=bar, padx=14, pady=8)
        header.pack(fill="x")
        tk.Label(header, image=self.brand, bg=bar).pack(side="left")
        label(header, "Leonida MP3 Builder", font=("", 14, "bold")).pack(side="left", padx=8)
        ttk.Button(header, text="⚙ Settings", command=self.settings).pack(side="right")
        nav = tk.Frame(self, bg=bar, padx=14, pady=4)
        nav.pack(fill="x")
        tk.Label(nav, text="Build queue", fg=coral, bg=bar, font=("", 10, "bold")).pack(side="left", padx=(0, 12))
        for text, cmd in (("Local builds", self.show_local_library), ("PS5 library", self.show_remote_library)):
            tk.Button(nav, text=text, command=cmd, relief="flat", bg=bar, fg=ink,
                      activebackground=panel, activeforeground=ink).pack(side="left")

        self.status = tk.StringVar(value="Ready")
        ttk.Label(self, textvariable=self.status, padding=(14, 3)).pack(side="bottom", fill="x")
        footer = tk.Frame(self, bg=bar, padx=12, pady=8)
        footer.pack(side="bottom", fill="x")
        self.destination = tk.StringVar()
        self.update_destination()
        tk.Button(footer, textvariable=self.destination, command=self.settings, justify="left",
                  anchor="w", bg=bar, fg=ink, relief="flat").pack(side="left")
        upload = tk.Frame(footer, bg=coral)
        upload.pack(side="right")
        split_style = dict(bg=coral, fg="#291b22", activebackground="#ffb4ab",
                           activeforeground="#291b22", relief="flat", borderwidth=0,
                           highlightthickness=1, highlightbackground=coral,
                           highlightcolor="#713d46", takefocus=True, cursor="hand2")
        tk.Button(upload, text="Build + upload", command=self.build_upload,
                  padx=10, pady=4, **split_style).pack(side="left")
        tk.Frame(upload, width=1, bg="#b76560").pack(side="left", fill="y", pady=6)
        options = tk.Menubutton(upload, text="⌄", indicatoron=False, direction="above",
                                padx=6, pady=4, **split_style)
        menu = tk.Menu(options, tearoff=False)
        menu.add_command(label="Upload new and changed files", command=lambda: self.build_upload("changed"))
        menu.add_command(label="Re-upload all built songs…", command=lambda: self.build_upload("all"))
        options.configure(menu=menu)
        options.pack(side="left", fill="y")
        ttk.Button(footer, text="Build locally", command=self.build).pack(side="right", padx=8)

        work = tk.Frame(self, bg=bg)
        work.pack(fill="both", expand=True)
        work.columnconfigure(0, weight=14, uniform="work")
        work.columnconfigure(1, weight=10, uniform="work")
        work.rowconfigure(0, weight=1)
        queue = tk.Frame(work, bg=bg, padx=14, pady=12)
        queue.grid(row=0, column=0, sticky="nsew")
        tk.Label(queue, text="MUSIC WORKSPACE", fg=coral, bg=bg).pack(anchor="w")
        heading = tk.Frame(queue, bg=bg)
        heading.pack(fill="x")
        tk.Label(heading, text="Tracks", bg=bg, fg=ink, font=("", 17, "bold")).pack(side="left")
        self.queue_heading = tk.StringVar(value="0 tracks")
        tk.Label(heading, textvariable=self.queue_heading, bg=panel, fg="#c8bdce",
                 padx=8, pady=1).pack(side="left", padx=8)
        self.activity = tk.StringVar(value="Add MP3s or open Local builds to get started.")
        tk.Label(queue, textvariable=self.activity, bg=bg, fg="#d9c6d3", anchor="w").pack(fill="x")
        style.configure("Queue.Horizontal.TProgressbar", background=coral, troughcolor=panel,
                        borderwidth=0, thickness=4)
        self.meter = ttk.Progressbar(queue, style="Queue.Horizontal.TProgressbar")
        self.meter.pack(fill="x", pady=(3, 0))
        tools = tk.Frame(queue, bg=bg)
        tools.pack(anchor="w", pady=6)
        for text, cmd in (("＋ Add MP3s", self.add_songs), ("Match all", self.lookup_all),
                          ("Remove selected", self.remove_selected)):
            ttk.Button(tools, text=text, command=cmd).pack(side="left", padx=(0, 5))
        label(queue, "Filter by title or artist").pack(anchor="w")
        self.filter = tk.StringVar()
        ttk.Entry(queue, textvariable=self.filter).pack(fill="x", pady=(2, 5))
        self.filter.trace_add("write", lambda *_: self.refresh())
        scroll = ttk.Scrollbar(queue)
        scroll.pack(side="right", fill="y")
        self.sort_col = None
        self.sort_reverse = False
        self.table = ttk.Treeview(queue, columns=("title", "artist", "cover"), show="headings",
                                  selectmode="browse", height=5, yscrollcommand=scroll.set)
        scroll.configure(command=self.table.yview)
        for col, text, width in (("title", "Title", 190), ("artist", "Artist", 115), ("cover", "Art", 45)):
            self.table.heading(col, text=text, anchor="w", command=lambda c=col: self.sort_queue(c))
            self.table.column(col, width=width, anchor="w", stretch=col != "cover")
        self.table.pack(fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", self.select_song)

        edit = tk.Frame(work, bg=panel, padx=14, pady=12)
        edit.grid(row=0, column=1, sticky="nsew")
        tk.Label(edit, text="SELECTED TRACK", fg=coral, bg=panel).pack(anchor="w")
        hero = tk.Frame(edit, bg=panel)
        hero.pack(fill="x", pady=10)
        artbox = tk.Frame(hero, width=84, height=84, bg=panel)
        artbox.pack(side="left", padx=(0, 10))
        self.art = tk.Label(artbox, text="No cover", bg="#38303f", fg=coral)
        self.art.place(relwidth=1, relheight=1)
        self.track_name = tk.StringVar(value="Select a track")
        self.track_artist = tk.StringVar()
        tk.Label(hero, textvariable=self.track_name, wraplength=180, justify="left", bg=panel,
                 fg=ink, font=("", 12, "bold")).pack(anchor="w")
        tk.Label(hero, textvariable=self.track_artist, bg=panel, fg="#c8bdce").pack(anchor="w")
        self.title_var, self.artist_var, self.cover_var = tk.StringVar(), tk.StringVar(), tk.StringVar()
        self.auto_match = tk.BooleanVar(value=self.saved_settings.get("auto_match", True))
        for text, var in (("Search title", self.title_var), ("Search artist", self.artist_var)):
            label(edit, text).pack(anchor="w")
            entry = ttk.Entry(edit, textvariable=var)
            entry.pack(fill="x", pady=(2, 7))
            entry.bind("<FocusIn>", self.remember_edit_target)
            entry.bind("<KeyRelease>", self.capture_edit_draft)
            entry.bind("<FocusOut>", self.capture_edit_draft)
        ttk.Button(edit, text="Find metadata + cover", style="Accent.TButton",
                   command=self.fetch_cover).pack(anchor="w", pady=4)
        images = tk.Frame(edit, bg=panel)
        images.pack(anchor="w")
        ttk.Button(images, text="Choose image…", command=self.choose_cover).pack(side="left")
        ttk.Button(images, text="Remove cover", command=self.clear_cover).pack(side="left", padx=5)
        label(edit, "Edit the search fields, then find a match.\nBuild also saves your manual edits.").pack(anchor="w", pady=7)
        self.review_every = tk.BooleanVar(value=self.saved_settings.get("review_every", False))
        ttk.Checkbutton(edit, text="Review every match", variable=self.review_every).pack(anchor="w")
        self.cover_var.trace_add("write", lambda *_: self.draw_cover())

    def draw_cover(self):
        self.cover_photo = None
        if self.cover_var.get():
            try:
                with Image.open(self.cover_var.get()) as image:
                    image.thumbnail((84, 84), Image.Resampling.LANCZOS)
                    self.cover_photo = ImageTk.PhotoImage(image.copy())
            except (ValueError, OSError):
                pass
        self.art.configure(image=self.cover_photo or "", text="" if self.cover_photo else "No cover")

    def sort_queue(self, column):
        self.sort_reverse = self.sort_col == column and not self.sort_reverse
        self.sort_col = column
        self.refresh()

    def update_destination(self):
        user = self.login.get("username") or "Anonymous"
        self.destination.set(f"PS5 FTP   {self.host.get() or 'Set up connection'}:{self.port} · {user}\n{self.remote_path.get()}")

    def settings(self):
        dialog = tk.Toplevel(self)
        dialog.title("Settings · Leonida MP3 Builder")
        dialog.transient(self)
        form = ttk.Frame(dialog, padding=16)
        form.pack(fill="both", expand=True)
        form.columnconfigure(1, weight=1)
        ttk.Label(form, text="PS5 FTP", font=("", 14, "bold")).grid(row=0, column=0, sticky="w")
        def field(row, text, value, column=0, width=34, **options):
            var = tk.StringVar(dialog, value=value)
            ttk.Label(form, text=text).grid(row=row, column=column, sticky="w", padx=6)
            entry = ttk.Entry(form, textvariable=var, width=width, **options)
            entry.grid(row=row, column=column+1, sticky="ew", pady=3)
            return var, entry

        host, _ = field(1, "PS5 IP", self.host.get())
        port, _ = field(1, "Port", str(self.port), column=2, width=6)
        user, user_box = field(4, "Username", self.login.get("username", ""))
        password, _ = field(5, "Password", self.login.get("password", ""), show="•")
        anon = tk.BooleanVar(value=not user.get())
        def login_mode():
            user_box.configure(state="disabled" if anon.get() else "normal")
        ttk.Checkbutton(form, text="Use anonymous login", variable=anon, command=login_mode).grid(row=3, column=1, sticky="w")
        login_mode()
        remember = tk.BooleanVar(value=bool(self.saved_login(host.get(), self.port)))
        ttk.Checkbutton(form, text="Remember login securely", variable=remember,
                        state="normal" if keyring else "disabled").grid(row=6, column=1, sticky="w")
        # Never carry one console's password into a different endpoint.
        def endpoint_changed(*_):
            password.set("")
            remember.set(False)
        host.trace_add("write", endpoint_changed)
        port.trace_add("write", endpoint_changed)
        target, _ = field(7, "Remote music folder", self.remote_path.get())
        output, _ = field(8, "Local build folder", str(self.last_output_dir))
        def browse():
            path = filedialog.askdirectory(parent=dialog, initialdir=output.get())
            if path:
                output.set(path)
        ttk.Button(form, text="Browse…", command=browse).grid(row=8, column=2)
        auto = tk.BooleanVar(value=self.auto_match.get())
        new = tk.BooleanVar(value=self.only_new.get())
        ttk.Checkbutton(form, text="Auto-match during build", variable=auto).grid(row=9, column=1, sticky="w")
        ttk.Checkbutton(form, text="Upload missing files only", variable=new).grid(row=10, column=1, sticky="w")

        def apply(test=False):
            try:
                address = host.get().strip()
                number = int(port.get())
                folder = target.get().strip()
                if not 1 <= number <= 65535 or not folder.startswith("/") or not output.get().strip():
                    raise ValueError("Enter a valid port, absolute FTP path and local build folder.")
                name = "" if anon.get() else user.get().strip()
                if not anon.get() and not name:
                    raise ValueError("Enter a username or select anonymous login.")
                if (test or remember.get()) and not address:
                    raise ValueError("Enter the PS5 IP first.")
                if test:
                    with self.ftp_login(address, name, password.get(), number) as ftp:
                        ftp.cwd(folder)
                    messagebox.showinfo("Connection successful", f"Opened {folder} on {address}:{number}.", parent=dialog)
                    return
                login = {"username": name, "password": password.get()}
                account = self.account_key(address, number)
                if remember.get():
                    keyring.set_password(KEYRING_SERVICE, account, json.dumps(login))
                elif address and self.saved_login(address, number):
                    keyring.delete_password(KEYRING_SERVICE, account)
                self.host.set(address)
                self.port, self.login = number, login
                self.remote_path.set(folder)
                self.auto_match.set(auto.get())
                self.only_new.set(new.get())
                self.save_output_dir(output.get().strip())
                self.update_destination()
                dialog.destroy()
            except Exception as e:
                messagebox.showerror("Connection test failed" if test else "Settings not saved", str(e), parent=dialog)

        buttons = ttk.Frame(form)
        buttons.grid(row=11, column=0, columnspan=3, sticky="ew", pady=(12, 0))
        ttk.Button(buttons, text="Test connection", command=lambda: apply(True)).pack(side="left")
        ttk.Button(buttons, text="Save settings", style="Accent.TButton", command=apply).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right", padx=5)
        ttk.Separator(form).grid(row=12, column=0, columnspan=4, sticky="ew", pady=(12, 6))
        about = ttk.Frame(form)
        about.grid(row=13, column=0, columnspan=4, sticky="ew")
        ttk.Label(about, text="Made by: Gr33k").pack(side="left")
        ttk.Button(about, text="View on GitHub", style="LibraryLink.TButton", cursor="hand2",
                   command=lambda: webbrowser.open_new_tab("https://github.com/gr33k/Leonida-MP3-Builder")
                   ).pack(side="right")
        dialog.grab_set()
        self.wait_window(dialog)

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
                if artist.strip().isdigit():
                    artist, title = "", title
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
        term = self.filter.get().casefold().strip()
        rows = [(i, s) for i, s in enumerate(self.songs)
                if term in f"{s['title']} {s['artist']}".casefold()]
        if self.sort_col:
            rows.sort(key=lambda row: (bool(row[1]["cover"]) if self.sort_col == "cover"
                                       else row[1][self.sort_col].casefold()), reverse=self.sort_reverse)
        self.queue_heading.set(f"{len(rows)} of {len(self.songs)} tracks" if term else
                               f"{len(rows)} track{'s' if len(rows) != 1 else ''}")
        if self.songs and self.activity.get().startswith("Add MP3s"):
            self.activity.set("Ready to match, build or upload")
        for i, s in rows:
            self.table.insert("", "end", iid=str(i), values=(
                s["title"], s["artist"], "✓" if s["cover"] else "—"))
        if self.selected_song_path is not None:
            for i, song in enumerate(self.songs):
                if song["path"].resolve() == self.selected_song_path and self.table.exists(str(i)):
                    self.table.selection_set(str(i))
                    self.table.focus(str(i))
                    break
        self.select_song()

    def current(self):
        selected = self.table.selection()
        if selected:
            index = int(selected[0])
            if 0 <= index < len(self.songs):
                self.selected_song_path = self.songs[index]["path"].resolve()
                return index
        return None

    def select_song(self, _event=None):
        i = self.current()
        if i is not None:
            s = self.songs[i]
            self.title_var.set(s.get("_draft_title", s["title"]))
            self.artist_var.set(s.get("_draft_artist", s["artist"]))
            self.cover_var.set(s["cover"])
            self.track_name.set(s["title"])
            self.track_artist.set(s["artist"])
        else:
            self.track_name.set("Select a track")
            self.track_artist.set("")
            self.title_var.set("")
            self.artist_var.set("")
            self.cover_var.set("")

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
            self.table.set(str(i), "cover", "✓")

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

    def progress(self, text, done=0, total=1):
        self.activity.set(text)
        self.meter.configure(maximum=max(total, 1), value=done)
        self.update_idletasks()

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
            self.progress("Searching for metadata and cover…")
            self.lookup_song(query_song, self.lookup_term(query_song), review_every=self.review_every.get())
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
            self.progress("Match complete · 1 track matched", 1)
        except MatchChoices as e:
            selected = self.choose_recording(song, e.choices)
            if selected is not None:
                try:
                    self.apply_recording(song, selected)
                    self.refresh()
                    self.progress("Match complete · 1 track matched", 1)
                except Exception as error:
                    self.progress("Lookup unsuccessful")
                    messagebox.showerror("Artwork download failed", str(error))
            else:
                self.progress("Match skipped")
        except Exception as e:
            self.progress("Lookup unsuccessful")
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
    def lookup_song(song, filename, keep_covers=False, review_every=False):
        segments = re.split(r"\s+[-–—]\s+", song["path"].stem)
        if re.fullmatch(r"\d{2,3}\s*kbps", segments[-1], re.I):
            segments.pop()
        if segments and segments[0].isdigit():
            segments.pop(0)
        album_hint = segments[-1] if len(segments) >= 3 else ""
        match = find_recording(song.get("_draft_title", song["title"]),
                               song.get("_draft_artist", song["artist"]), filename, album_hint, review_every)
        App.apply_recording(song, match, keep_covers)

    @staticmethod
    def apply_recording(song, match, keep_covers=False):
        title = safe_name(match.get("title", "")) or song["title"]
        artist = match.get("artist", {}).get("name", "").strip() or song["artist"]
        if not (keep_covers and song.get("cover") and Path(song["cover"]).is_file()):
            song["cover"] = str(App.download_cover(match, title))
        song.update(title=title, artist=artist, matched=True)
        song.pop("_draft_title", None)
        song.pop("_draft_artist", None)

    @staticmethod
    def download_cover(match, title):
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
        cover_path = cache / (f"deezer-{int(match['album']['id'])}.jpg")
        write_cover(image, cover_path)
        return cover_path

    def choose_recording(self, song, choices, position="", keep_covers=False):
        dialog = tk.Toplevel(self)
        dialog.title(f"Choose a recording{position}")
        dialog.transient(self)
        body = ttk.Frame(dialog, padding=14)
        body.pack(fill="both", expand=True)
        source = song["path"]
        ttk.Label(body, text=source.parent.name if source.name == "song.mp3" else source.name,
                  wraplength=570).pack(anchor="w")
        ttk.Label(body, text=("Choose a recording. Your existing cover will be kept."
                             if keep_covers and song.get("cover") and Path(song["cover"]).is_file()
                             else "Choose a recording and album for the cover.")).pack(anchor="w", pady=6)
        table = ttk.Treeview(body, columns=("title", "artist", "album", "lyrics"), show="tree headings",
                             style="Library.Treeview", selectmode="browse", height=len(choices))
        table.column("#0", width=36, stretch=False)
        table.heading("#0", text="Art")
        for name, width in (("title", 175), ("artist", 130), ("album", 250), ("lyrics", 90)):
            table.heading(name, text=name.title(), anchor="w")
            table.column(name, width=width)
        for i, item in enumerate(choices):
            explicit = item.get("explicit_lyrics")
            lyrics = "—" if explicit is None else ("Explicit" if explicit else "Non-explicit")
            table.insert("", "end", iid=str(i), values=(item["title"], item["artist"]["name"], item["album"]["title"], lyrics))
        table.pack(fill="both", expand=True)
        table.selection_set("0")
        table.focus("0")
        panel = ttk.Frame(body, height=152)
        panel.pack(fill="x", pady=6)
        preview = ttk.Label(panel, anchor="w")
        preview.place(x=0, y=0, relheight=1, relwidth=1)
        urls = [item["album"].get("cover_medium") or item["album"]["cover_xl"] for item in choices]
        workers = ThreadPoolExecutor(max_workers=3)
        pending = {url: workers.submit(recording_thumbnail, url) for url in dict.fromkeys(urls)}
        photos = {}
        icons = {}
        def show_preview(_event=None):
            selected = table.selection()
            if selected:
                url = urls[int(selected[0])]
                photo = photos.get(url)
                text = "Loading cover…" if url in pending else "Cover unavailable"
                preview.configure(image=photo or "", text="" if photo else text)
        def collect():
            for url, future in list(pending.items()):
                if not future.done():
                    continue
                del pending[url]
                try:
                    image = future.result()
                except (OSError, ValueError, Image.DecompressionBombError):
                    continue
                photos[url] = ImageTk.PhotoImage(image, master=dialog)
                small = image.copy()
                small.thumbnail((22, 22), Image.Resampling.LANCZOS)
                icons[url] = ImageTk.PhotoImage(small, master=dialog)
                for i, row_url in enumerate(urls):
                    if row_url == url:
                        table.item(str(i), image=icons[url])
            show_preview()
            if pending:
                dialog.after(75, collect)
        table.bind("<<TreeviewSelect>>", show_preview)
        collect()
        answer = []
        def accept():
            if table.selection():
                answer.append(choices[int(table.selection()[0])])
                dialog.destroy()
        ttk.Button(body, text="Use selected recording", command=accept, style="Accent.TButton").pack(side="right", pady=8)
        ttk.Button(body, text="Skip", command=dialog.destroy).pack(side="right", padx=6)
        dialog.grab_set()
        try:
            self.wait_window(dialog)
        finally:
            workers.shutdown(wait=False, cancel_futures=True)
        return answer[0] if answer else None

    def match_pending(self, pending, keep_covers=True):
        failures = []
        review = []
        for n, song in enumerate(pending):
            self.progress(f"Matching tracks · {n} of {len(pending)} checked", n, len(pending))
            self.status.set(f"Searching: {song['path'].name}")
            try:
                self.lookup_song(song, self.lookup_term(song), keep_covers, self.review_every.get())
            except MatchChoices as e:
                review.append((song, e.choices))
            except Exception as e:
                failures.append(f"{song['path'].name}: {e}")
        for n, (song, choices) in enumerate(review, 1):
            self.progress(f"Reviewing matches · {n} of {len(review)}", n - 1, len(review))
            selected = self.choose_recording(song, choices, f" · {n} of {len(review)}", keep_covers)
            if selected is None:
                failures.append(f"{song['path'].name}: skipped")
                continue
            try:
                self.apply_recording(song, selected, keep_covers)
            except Exception as e:
                failures.append(f"{song['path'].name}: {e}")
        self.refresh()
        self.sync_selected_editor()
        return failures

    def lookup_all(self):
        if not self.songs:
            messagebox.showinfo("No songs", "Add MP3 files first.")
            return
        pending = [s for s in self.songs if not s.get("matched")]
        keep_covers = True
        if len(pending) != len(self.songs) or any(s.get("cover") for s in pending):
            dialog = tk.Toplevel(self)
            dialog.title("Match tracks")
            dialog.transient(self)
            body = ttk.Frame(dialog, padding=14)
            body.pack(fill="both", expand=True)
            ttk.Label(body, text="Which tracks should be searched?", font=("", 12, "bold")).pack(anchor="w")
            ttk.Label(body, text="A match updates the queued title and artist. Build to save the result.").pack(pady=6)
            keep = tk.BooleanVar(dialog, value=True)
            ttk.Checkbutton(body, text="Keep existing cover images (fill missing covers only)",
                            variable=keep).pack(anchor="w", pady=6)
            choice = []
            def select(mode):
                choice.append((mode, keep.get()))
                dialog.destroy()
            buttons = ttk.Frame(body)
            buttons.pack(fill="x", pady=6)
            ttk.Button(buttons, text=f"Unmatched only ({len(pending)})", command=lambda: select("new"),
                       state="normal" if pending else "disabled").pack(side="left")
            ttk.Button(buttons, text=f"Rescan all ({len(self.songs)})", command=lambda: select("all"),
                       style="Accent.TButton").pack(side="left", padx=6)
            ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right")
            dialog.grab_set()
            self.wait_window(dialog)
            if not choice:
                return
            mode, keep_covers = choice[0]
            if mode == "all":
                pending = list(self.songs)
        failures = self.match_pending(pending, keep_covers)
        self.progress(f"Search complete · {len(pending) - len(failures)} matched · {len(failures)} missed", 1)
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
            failures = self.match_pending(pending)
            if failures and not messagebox.askyesno(
                    "Some matches failed",
                    f"{len(failures)} song(s) could not be matched online. Build using their current metadata?\n\n" +
                    "\n".join(failures[:8])):
                self.status.set("Build cancelled.")
                self.progress("Build cancelled")
                return None
        dest = Path(output_dir or self.last_output_dir)
        dest = Path(dest)
        try:
            self.progress("Checking track files…")
            self.make_folders(dest)
            self.save_output_dir(dest)
        except Exception as e:
            self.progress("Build unsuccessful")
            messagebox.showerror("Could not build", str(e))
            return None
        self.status.set(f"Built {len(self.songs)} song folders in {dest}")
        self.progress(f"Build complete · {len(self.songs)} track folders ready", 1)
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
                with Image.open(cover, formats=("JPEG", "PNG")) as image:
                    image.verify()
            prepared.append((s, folder, cover))
        root.mkdir(parents=True, exist_ok=True)
        for done, (s, folder, cover) in enumerate(prepared):
            self.progress(f"Building tracks · {done} of {len(prepared)} ready", done, len(prepared))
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
                write_cover(Path(cover).read_bytes(), cover_target)
                for name in cover_names:
                    stale = out / name
                    if stale != cover_target and stale.exists():
                        stale.unlink()
            else:
                for name in cover_names:
                    stale = out / name
                    if stale.exists():
                        stale.unlink()

    def build_upload(self, mode=None):
        mode = mode or ("missing" if self.only_new.get() else "changed")
        host = self.host.get().strip()
        if not host:
            self.settings()
            host = self.host.get().strip()
        if not host:
            return
        target = self.remote_path.get().strip()
        if not target.startswith("/"):
            messagebox.showerror("Invalid FTP path", "Destination must be an absolute path beginning with /.")
            return
        if mode == "all" and not messagebox.askyesno(
                "Re-upload all built songs?",
                f"Resend every built song’s MP3, metadata and cover from:\n{self.last_output_dir}\n\n"
                f"Existing files at {host}:{self.port}{target} will be replaced, even if unchanged. "
                "This overrides missing-files-only for this upload.", parent=self):
            return
        if mode == "all" and not self.songs:
            root = self.last_output_dir
            if not root.is_dir() or not any(root.glob("*/song.mp3")):
                messagebox.showinfo("No built songs", "Add tracks or select a folder containing built songs.")
                return
        else:
            root = self.build(output_dir=self.last_output_dir)
            if root is None:
                return
        user, password = self.login.get("username", ""), self.login.get("password", "")
        try:
            self.status.set(f"Connecting to {host}:{self.port}…")
            self.progress("Connecting to PS5…")
            self.update_idletasks()
            with self.ftp_login(host, user, password, self.port) as ftp:
                remote_folders = self.remote_folders(ftp, target)
                file_count, skipped, existing_count = self.upload_tree(
                    ftp, root, target, self.account_key(host, self.port), remote_folders, mode=mode)
            self.status.set(
                f"Upload complete: {file_count} uploaded, {skipped} existing files skipped; "
                f"{existing_count} folders already existed.")
            self.progress(f"Upload complete · {file_count} files sent · {skipped} skipped", 1)
            messagebox.showinfo("Upload complete",
                                 f"Uploaded {file_count} files; skipped {skipped} existing/unchanged files. "
                                f"{existing_count} song folders already existed.\n\n"
                                f"From: {root}\nTo: {target} on {host}.")
        except Exception as e:
            self.status.set("FTP upload failed.")
            self.progress("Upload interrupted · see FTP error")
            messagebox.showerror("FTP upload failed", str(e))

    @staticmethod
    def account_key(host, port):
        return host if port == 2121 else f"{host}:{port}"

    def saved_login(self, host, port):
        if keyring and host:
            try:
                stored = keyring.get_password(KEYRING_SERVICE, self.account_key(host, port))
                return json.loads(stored) if stored else None
            except (keyring.errors.KeyringError, ValueError):
                pass
        return None

    @staticmethod
    def ftp_login(host, user, password, port=2121):
        ftp = ftplib.FTP()
        ftp.connect(host, port, timeout=15)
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
            self.settings()
            host = self.host.get().strip()
        if not host:
            return
        target = self.remote_path.get().strip()
        if not target.startswith("/"):
            messagebox.showerror("Invalid FTP path", "Destination must be an absolute path beginning with /.")
            return
        user, password = self.login.get("username", ""), self.login.get("password", "")
        ftp = None
        try:
            self.status.set(f"Reading PS5 library from {target}…")
            self.update_idletasks()
            ftp = self.ftp_login(host, user, password, self.port)
            ftp.sock.settimeout(300)
            names = sorted(self.remote_folders(ftp, target), key=str.casefold)
            action, selected_indices = self.show_checklist(
                f"PS5 library — {host}", names,
                f"{host}:{self.port}   ·   {target}",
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
        tracks = []
        for folder in folders:
            try:
                info = json.loads((folder / "info.json").read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                info = {}
            if not isinstance(info, dict):
                info = {}
            cover = next((p for p in (folder / "cover.jpg", folder / "cover.jpeg", folder / "cover.png")
                          if p.is_file()), None)
            tracks.append(dict(path=folder / "song.mp3", title=info.get("title") or folder.name,
                               artist=info.get("artist") or "", cover=str(cover) if cover else "", matched=True))
        action, selected_indices = self.show_checklist(
            "Local builds", [s["title"] for s in tracks], str(root),
            "locally", "Add to queue", tracks)
        selected = [folders[n] for n in selected_indices]
        if action == "add":
            added = 0
            for index in selected_indices:
                track = tracks[index]
                if any(song["path"].resolve() == track["path"].resolve() for song in self.songs):
                    continue
                self.songs.append(track)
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

    def show_checklist(self, title, items, description, action_label, extra_action_label=None, tracks=None):
        dialog = tk.Toplevel(self)
        dialog.title(title)
        dialog.configure(bg="#14141e")
        dialog.geometry("630x500")
        dialog.minsize(480, 310)
        dialog.transient(self)
        head = tk.Frame(dialog, bg="#24202f", padx=18, pady=12)
        head.pack(fill="x")
        tk.Label(head, text="LEONIDA   /   MUSIC LIBRARY", fg="#ffaaa1", bg="#24202f").pack(anchor="w")
        tk.Label(head, text="Local builds" if tracks is not None else "PS5 library",
                 font=("Segoe UI", 17, "bold"), fg="#f5eff2", bg="#24202f").pack(anchor="w")
        tk.Label(head, text=description, fg="#c8bdce", bg="#24202f", wraplength=460, justify="left").pack(anchor="w")
        chosen = set()
        result = {"action": "close", "indices": []}

        def finish(action):
            result["action"] = action
            result["indices"] = sorted(chosen)
            dialog.destroy()

        buttons = ttk.Frame(dialog, padding=12)
        buttons.pack(fill="x", side="bottom")
        actions = []
        if extra_action_label:
            actions.append(ttk.Button(buttons, text=extra_action_label, style="Accent.TButton", command=lambda: finish("add")))
        actions.append(ttk.Button(buttons, text=f"Delete {action_label}…", style="Danger.TButton", command=lambda: finish("delete")))
        for button in actions:
            button.pack(side="left", padx=3)
        ttk.Button(buttons, text="Close", command=dialog.destroy).pack(side="right")
        strip = ttk.Frame(dialog, padding=(16, 8))
        strip.pack(fill="x")
        count = ttk.Label(strip)
        count.pack(side="right")
        listing = ttk.Frame(dialog, padding=(12, 0))
        listing.pack(fill="both", expand=True)
        columns = ("title", "artist") if tracks is not None else ("title",)
        table = ttk.Treeview(listing, columns=columns, displaycolumns=columns, style="Library.Treeview",
                             show="tree headings", selectmode="none")
        icon_width = 56 if tracks is not None else 27
        table.column("#0", width=icon_width+10, minwidth=icon_width+10, stretch=False)
        table.heading("#0", text="")
        for col in columns:
            table.heading(col, text={"title":"Track", "artist":"Artist"}[col], anchor="w")
            table.column(col, anchor="w", width={"title":240, "artist":130}[col], minwidth=30)
        scroll = ttk.Scrollbar(listing, command=table.yview)
        scroll.pack(side="right", fill="y")
        table.configure(yscrollcommand=scroll.set)
        table.pack(fill="both", expand=True)
        row_icons = []
        table.tag_configure("stripe", background="#191822")
        table.tag_configure("checked", background="#3a2935", foreground="#fff0e9")
        for i, name in enumerate(items):
            values = [name]
            canvas = Image.new("RGBA", (icon_width, 22))
            if tracks is not None:
                values.append(tracks[i]["artist"])
                if tracks[i]["cover"]:
                    try:
                        with Image.open(tracks[i]["cover"]) as cover:
                            cover.thumbnail((22, 22), Image.Resampling.LANCZOS)
                            canvas.alpha_composite(cover.convert("RGBA"), (31, (22-cover.height)//2))
                    except (ValueError, OSError):
                        pass
            draw = ImageDraw.Draw(canvas)
            draw.rounded_rectangle((5, 5, 17, 17), radius=3, outline="#847889")
            unchecked = ImageTk.PhotoImage(canvas)
            draw.rounded_rectangle((5, 5, 17, 17), radius=3, fill="#ff9b90", outline="#ff9b90")
            draw.line([(7, 11), (10, 14), (15, 8)], fill="#291b22", width=2)
            row_icons.append((unchecked, ImageTk.PhotoImage(canvas)))
            table.insert("", "end", iid=str(i), values=values, image=unchecked, tags=("stripe",) if i%2 else ())

        def update():
            bulk.configure(text="Deselect all" if items and len(chosen) == len(items) else "Select all")
            count.configure(text=f"{len(chosen)} selected · {len(items)} tracks")
            for button in actions:
                button.state(["!disabled"] if chosen else ["disabled"])
        def mark(i, on):
            if on:
                chosen.add(i)
            else:
                chosen.discard(i)
            table.item(str(i), image=row_icons[i][on], tags=("checked",) if on else (("stripe",) if i%2 else ()))
        def toggle_all():
            on = len(chosen) < len(items)
            for i in range(len(items)):
                mark(i, on)
            update()
        def toggle(row):
            if row:
                i = int(row)
                mark(i, i not in chosen)
                table.focus(row)
                update()
        table.bind("<ButtonRelease-1>", lambda e: toggle(table.identify_row(e.y)))
        table.bind("<space>", lambda _: toggle(table.focus()))
        bulk = ttk.Button(strip, text="Select all", style="LibraryLink.TButton", command=toggle_all)
        bulk.pack(side="left")
        if not items:
            bulk.state(["disabled"])
        update()
        dialog.grab_set()
        dialog.wait_window()
        return result["action"], result["indices"]

    def upload_tree(self, ftp, root, target, host, remote_folders=None, mode="changed"):
        # Fail loudly rather than guessing relative to a server's chroot/root.
        # This avoids accidentally creating /data/data/... on chrooted FTP servers.
        ftp.cwd(target)
        cover_names = {"cover.jpg", "cover.jpeg", "cover.png"}
        names = {"song.mp3", "info.json"} | cover_names
        folders = {folder: [p for p in sorted(folder.iterdir()) if p.name in names and p.is_file()]
                   for folder in sorted(root.iterdir()) if (folder / "song.mp3").is_file()}
        remote_folders = {name.casefold() for name in (remote_folders or set())}
        existing_count = sum(folder.name.casefold() in remote_folders for folder in folders)
        total = sum(map(len, folders.values()))
        sent = 0
        skipped = 0
        self.progress(f"Checking PS5 · 0 of {total} files", 0, total)
        # v2 invalidates the old cache: earlier builds could leave files in
        # the parent folder because directory navigation happened per-file.
        cache_key = f"{host}|{target}|v2"
        cache = self.upload_state.setdefault(cache_key, {})
        for folder, files in folders.items():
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
            for file in files:
                if file.is_file():
                    rel = f"{folder.name}/{file.name}"
                    stat = file.stat()
                    signature = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
                    if file.name in cover_names:
                        signature = {"sha256": hashlib.sha256(file.read_bytes()).hexdigest()}
                    prior = cache.get(rel)
                    remote_size = None
                    try:
                        response = None if mode == "all" else ftp.size(file.name)
                        remote_size = int(response) if response is not None else None
                    except ftplib.error_perm as e:
                        if not str(e).startswith(("500", "502", "504")):
                            remote_size = None
                        else:
                            remote_size = "UNSUPPORTED"
                    remote_exists = (file.name.casefold() in remote_files
                                     if remote_files is not None else None)
                    preserve = mode == "missing" and (remote_exists is True or
                                             (remote_exists is None and isinstance(remote_size, int)))
                    unchanged = (
                        remote_exists is not False
                        and prior == signature
                        and (remote_size == stat.st_size
                             or (remote_size == "UNSUPPORTED" and remote_exists is True))
                    )
                    if mode != "all" and (unchanged or preserve):
                        skipped += 1
                    else:
                        self.status.set(f"Uploading file {sent + skipped + 1} of {total}: {rel}")
                        self.update_idletasks()
                        with file.open("rb") as stream:
                            ftp.storbinary(f"STOR {file.name}", stream)
                        sent += 1
                        cache[rel] = signature
                        self.save_upload_state()
                    self.progress(f"Syncing PS5 · {sent + skipped} of {total} files · {sent} sent",
                                  sent + skipped, total)
            if mode != "missing":
                local_covers = {file.name for file in files} & cover_names
                stale = cover_names - local_covers
                for name in stale if remote_files is None else stale & remote_files:
                    try:
                        ftp.delete(name)
                    except ftplib.error_perm:
                        if remote_files is not None:
                            raise
            # Return to the library root only after all files for this song
            # have been uploaded into its folder.
            ftp.cwd(target)
        return sent, skipped, existing_count


if __name__ == "__main__":
    App().mainloop()
