# Leonida MP3 Builder

A small Windows/macOS desktop utility for preparing music folders for the
Leonida Mod Menu and optionally sending them to a PS5 over FTP.

> **Compatibility note:** This is a community utility for files used by the
> Leonida Mod Menu. It is not affiliated with Rockstar Games or the PS5
> platform. Credit for the Leonida Menu goes to **AlexZero**.

## Features

- Add multiple MP3 files at once and edit each track's title and artist.
- Search Deezer by the MP3 filename to fill in title, artist, and album cover.
- Choose a local cover manually or clear the selected cover.
- Build the mod's folder layout locally:

  ```text
  <output>/<Song Title>/
  ├── song.mp3
  ├── cover.jpg        # or cover.png; optional
  └── info.json
  ```

- Browse existing local builds and add them back to the current song list or
  delete selected folders.
- Browse the PS5 music folders and delete selected songs.
- Upload over FTP to `/data/leonida/player` on port `2121`; the destination
  path and PS5 IP are editable. Uploads update changed files, skip unchanged
  files, or can run in add-only mode: existing files are preserved while
  missing files are uploaded, including within an existing song folder.
  (Drakmor FTP recommended.)
- Optionally remembers FTP credentials securely in Windows Credential
  Manager or macOS Keychain.
- Remembers the output folder and PS5 IP locally.

## Requirements

- Python 3.10 or newer with Tkinter available.
- Network access to Deezer for online matching and cover lookup.
- FTP access to the PS5 for remote listing, deletion, or upload.

The GUI uses Python's standard library. Secure credential saving uses the
`keyring` package; install it for source runs with:

```bash
python -m pip install -r requirements.txt
```

## Run

```bash
python leonida_player_tool.py
```

On Windows, install Python from [python.org](https://www.python.org/downloads/)
and enable **tcl/tk and IDLE** in the installer. On macOS, use a Python
installation that includes Tkinter.

### Build a Windows executable

```bash
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed --name "Leonida MP3 Builder" --collect-all keyring --copy-metadata keyring --copy-metadata jaraco.classes --copy-metadata jaraco.functools --copy-metadata jaraco.context leonida_player_tool.py
```

The executable is written to `dist/Leonida MP3 Builder.exe`. Build it on
Windows to produce a Windows executable; it is not a macOS binary.

## Use

1. Add one or more MP3 files.
2. Optionally select **Find metadata + covers for all**. Matching uses the
   source filename and Deezer's public search API; verify results before use.
3. Choose **Build folders…** to create the local files, or enter the PS5 IP
   and select **Build + Upload to FTP**.
4. Use **Settings…** to choose a different local output folder. The default is
   `Documents/LeonidaPlayer`.
5. **Local builds…** and **PS5 library…** provide selectable lists for adding
   local songs back to the main list or deleting selected local/remote songs.
   Deletions ask for confirmation.

The mod expects a song folder per track. Folder names are sanitized, MP3s are
limited to 64 MB, covers to 2048×2048 pixels, and the app supports up to 256
songs per build.

## Cover-art source

Online matching queries Deezer's public API and downloads the album cover
returned for the selected result. A filename can match the wrong recording;
review the artist and title in the app. Deezer is an independent service and
is not affiliated with this utility.

## Project files

- `leonida_player_tool.py` — GUI application
- `README.md` — setup and feature guide
