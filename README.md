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

The Tkinter GUI uses Pillow for the selected track's artwork and `keyring`
for secure credential storage. For source runs, install the dependencies:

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
python -m PyInstaller --noconfirm --clean --onefile --windowed --name "Leonida MP3 Builder" --icon assets/leonida.ico --add-data "assets/leonida.ico:assets" --collect-all keyring --copy-metadata keyring --copy-metadata jaraco.classes --copy-metadata jaraco.functools --copy-metadata jaraco.context leonida_player_tool.py
```

The executable is written to `dist/Leonida MP3 Builder.exe`. Build it on
Windows to produce a Windows executable; it is not a macOS binary.

## Use

1. Select **Add MP3s**. Filter the compact queue by title or artist, or
   click a column heading to sort. Filtering changes the view, not the build.
2. Select a track to see its artwork and edit the search title and artist.
   Choose **Find metadata + cover** for that track or **Match all** for the queue.
3. Open **Settings** (or click the FTP destination in the footer) to set
   the PS5 IP, port, login and remote folder. **Test connection** checks that
   the folder opens without uploading. Use **Save settings** to apply.
4. Choose **Build locally** or **Build + upload**. The local output folder
   defaults to `Documents/LeonidaPlayer` and can be changed in Settings.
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
