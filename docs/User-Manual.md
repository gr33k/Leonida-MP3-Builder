# Leonida Play: user manual

Use **Leonida MP3 Builder** to prepare tracks for the **Leonida Play** radio station in the Leonida Mod Menu. The builder runs on your computer; the console reads the finished song folders.

## Build a library

Choose **Add MP3s**, select your files, then click **Match all**. Select any row to inspect its artwork or edit **Search title** and **Search artist**. Typing changes the search fields, not the row immediately. **Find metadata + cover** applies a successful match; building also saves manual edits. The queue filter changes what you see, not which songs get built.

Click **Build locally**. The default output is `Documents/LeonidaPlayer`; change it in **Settings**. Each track needs a distinct folder name after punctuation is removed. The builder accepts up to **256 tracks per build**, each MP3 up to **64 MiB**. Covers are optional; oversized images are fitted within **2048 × 2048**.

```text
LeonidaPlayer/
└── Ride Wit Me/
    ├── song.mp3
    ├── info.json
    └── cover.jpg       # or a PNG
```

## Pick a recording or replace a cover

- **Automatic matching:** Leave **Review every match** off. The app processes the batch, then asks about uncertain results. Select a row to see its cover and choose **Use selected recording**, or **Skip**.
- **Prefer an original release:** Leave the album name in the original filename when available. Check the album, cover and explicit/non-explicit label in the picker if Deezer lists multiple editions.
- **Use custom artwork:** Select the track and click **Choose image…**. Under **Settings**, turn off **Auto-match during build** if you want a fully manual workflow.
- **Revisit a built track:** Open **Local builds**, select tracks, then **Add to queue → Match all → Rescan all**. Leave **Keep existing cover images** checked to protect custom art. Uncheck it to replace a wrong cover, then build again.

## TV channels

The mod menu’s **TV Menu** plays your own channels on the televisions in the game. Put an M3U playlist at `/data/leonida/tv.m3u`, pick a channel in the menu, then at a TV hold **L2** and go right past Weazel News to **“Leonida M3U”**.

Open **TV channels** in the app to edit that playlist:

- **Stream…** adds a channel by URL. The app checks it right away and reports **OK**, **Login**, **Encrypted**, **Unsupported** or **Error**. HLS and MPEG-TS with H.264 video play; DASH (`.mpd`), encrypted streams and servers that need a login do not.
- **Local video…** accepts common video files (MP4, MKV, AVI, MOV, WMV, WebM, MPEG, TS and more) and converts them to H.264 video with AAC audio in an MPEG-TS container. Video that is already H.264 at 1080p or below is copied without re-encoding; anything else is scaled to fit 1920×1080 and re-encoded.
- **＋ Folder…** adds every supported video inside a folder and its subfolders, in episode order. Use it on a season folder such as `Z:\TV_Shows\Better Call Saul\Season 1`: JPG, NFO and other sidecar files are ignored, release tags like `Bluray-1080p` are dropped from channel names, a `Season 1` folder is named after its show, and episodes already in the playlist are skipped. The confirmation says how many files need re-encoding, since those take minutes each.
- **Rename…**, **Remove**, **↑** and **↓** organize the channel list. Removing a channel never deletes its media file.
- **Check all** re-tests every entry.
- **Open…** and **Save as…** load or export an M3U file.
- **Check PS5 sync** compares the playlist with the console. The **PS5** column shows **Synced** or **Changed** for local videos, and **In playlist** or **Not in playlist** for streams.
- **PS5 TV library…** lists the media in `/data/leonida/tv` with sizes, marks the files your playlist uses, and can delete selected files or remove `tv.m3u`.
- **Download from PS5** pulls the current playlist for editing; **Upload to PS5** writes `tv.m3u` and sends any local videos that are not already on the console.

Local videos are kept in `Documents/LeonidaTV` (the folder button changes it) and uploaded to `/data/leonida/tv`. Converted episodes are large, so point the media folder at a drive with plenty of free space before adding a whole season. File names are made ASCII-safe and unique, with Windows-reserved names avoided, so the console filesystem and the game see simple paths. Subtitles, chapters and extra data streams are dropped during conversion.

Video conversion needs **ffmpeg**. The TV window shows whether it was found, and offers **Install ffmpeg** (winget) or **Locate…** if you already have `ffmpeg.exe`.

## Connect the PS5

Start the FTP service on the PS5. In **Settings**, enter the console’s IP and FTP port (default `2121`), choose anonymous login or enter the service’s credentials, and set the remote music folder (default `/data/leonida/player`). **Test connection** checks the login and opens the folder without transferring files. Choose **Save settings** when it succeeds.

## Choose an upload mode

**Build + upload** builds the queue, then syncs the built song folders in the configured output directory. That directory can include earlier builds, not just the visible queue. Use a dedicated output directory if you want a smaller library.

| Goal | Control | Result |
| --- | --- | --- |
| Send new songs or replace changed art | Upload chevron → **Upload new and changed files** | Sends changed or missing files; skips unchanged files. |
| Preserve files already on the console | **Settings → Upload missing files only**, then **Build + upload** | Fills gaps without replacing existing files. |
| Refresh the entire built library | Upload chevron → **Re-upload all built songs…** | After confirmation, resends the MP3, metadata and available cover for every built song. Works with an empty queue if the output folder already contains builds. |

**Local builds** and **PS5 library** manage different copies. Removing a row from the build queue does not delete either copy. Use the matching library window to select and confirm folder deletions.

## Troubleshooting

**The console still shows the old cover.** Check the artwork in **Local builds** first. If it is wrong there, rescan with **Keep existing cover images** unchecked or choose a local image. If it is right there, upload using **Upload new and changed files**; missing-files-only mode preserves the old image.

**No confident match.** Enter the main artist and the song title without uploader tags. For example, try `Ride Wit Me` and `Nelly`. You can also choose artwork manually and build without online matching.

**FTP test fails.** Verify the console IP and port against the running FTP service. Check the login and confirm the destination is an existing absolute path accessible to that account.

**A TV channel is marked Login, Encrypted or Unsupported.** The TV menu cannot play streams that need a login, are encrypted (DRM or HLS AES keys), use DASH, or carry non-H.264 video. Try the provider’s plain HLS or MPEG-TS URL. A **Maybe** result only means the server did not identify its content clearly; test it on the console.

## Package the Windows app

From the source checkout on Windows:

```bash
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed --name "Leonida MP3 Builder" --icon assets/leonida.ico --add-data "assets/leonida.ico:assets" --collect-all keyring --copy-metadata keyring --copy-metadata jaraco.classes --copy-metadata jaraco.functools --copy-metadata jaraco.context leonida_player_tool.py
```

The executable is written to `dist/Leonida MP3 Builder.exe`.
