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

## Package the Windows app

From the source checkout on Windows:

```bash
python -m pip install -r requirements.txt pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed --name "Leonida MP3 Builder" --icon assets/leonida.ico --add-data "assets/leonida.ico:assets" --collect-all keyring --copy-metadata keyring --copy-metadata jaraco.classes --copy-metadata jaraco.functools --copy-metadata jaraco.context leonida_player_tool.py
```

The executable is written to `dist/Leonida MP3 Builder.exe`.
