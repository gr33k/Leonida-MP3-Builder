<h1 align="center">
  <img src="assets/leonida-logo.png" alt="" width="88" height="88"><br>
  Leonida MP3 Builder
</h1>

<p align="center">
  Your MP3s on <strong>Leonida Play</strong>, the radio station in the <strong>Leonida Mod Menu</strong>.<br>
  Match cover art, build your library locally, and sync it to your PS5. Custom TV channels too.
</p>

<p align="center">
  <strong><a href="https://github.com/gr33k/Leonida-MP3-Builder/releases/download/v0.2.0/Leonida.MP3.Builder.exe">Download for Windows</a></strong>
  &nbsp;·&nbsp; <a href="https://github.com/gr33k/Leonida-MP3-Builder/wiki/User-Manual">User manual</a>
  &nbsp;·&nbsp; <a href="https://github.com/gr33k/Leonida-MP3-Builder/releases/tag/v0.2.0">Release files</a>
</p>

![Leonida MP3 Builder on Windows with 15 tracks queued, 2Pac’s Hit Em Up Single Version selected, and the Build + upload split button](assets/build-queue.png)

## Your first station library

1. Open the Windows EXE and choose **Add MP3s**. On macOS, [run from source](#run-from-source).
2. Click **Match all**. Confident matches are applied automatically; uncertain ones go into a review dialog with artwork, artist, album and lyrics-edition labels.
3. Click **Build locally** to create player-ready folders in `Documents/LeonidaPlayer`. To send them to the console, open **Settings**, enter the PS5 FTP connection, **Test connection**, save, then click **Build + upload**.
4. On the PS5, select **Leonida Play** in the mod menu’s radio options.

## What you can do

- **Match a whole album without renaming the files.** The Deezer search understands common track numbers, featured artists, album names and bitrate tags. It favors the original album when the catalog identifies it. Enable **Review every match** if you want the final say.
- **Keep control of the artwork.** Compare covers side by side in the results list, supply your own JPG or PNG, or keep existing images during a rescan. The builder converts progressive JPEGs and resizes oversized art for the player.
- **Manage local and console libraries.** Filter and sort the build queue, bring previously built songs back into it, or select songs to remove from either library.
- **Send only what you need.** Upload new and changed files, fill missing files only, or force a one-time full re-upload from the chevron next to **Build + upload**. Changed covers are detected by content.
- **Remember your connection.** Set the IP, port and remote folder once; optionally store the login in Windows Credential Manager or macOS Keychain.

## TV channels

The app also feeds the mod menu’s **TV Menu**: your own channels on the televisions in the game. Edit the playlist, check stream URLs, convert local videos, and send everything to the PS5.

![Leonida MP3 Builder TV channels window: six channels with PS5 sync states, a test HLS stream, and Upload to PS5](assets/tv-channels.png)

- **Streams:** add HLS or MPEG-TS URLs; the checker reports **OK**, **Login**, **Encrypted**, **Unsupported** or **Error** before you upload.
- **Local videos:** MP4, MKV, AVI, MOV, WMV, WebM and more become H.264/AAC MPEG-TS, capped at 1080p with console-safe names. **＋ Folder** imports a whole season in episode order.
- **PS5 sync:** the **PS5** column shows what is uploaded or in the playlist, and **Check PS5 sync** compares file sizes with the console. The **PS5 TV library** window lists remote TV media so you can delete files or the playlist.

## Run from source

Use Python 3.10+ with Tkinter on Windows or macOS. From the repository folder:

```bash
python -m pip install -r requirements.txt
python leonida_player_tool.py
```

The Windows EXE needs no Python installation. For folder layout, build limits, FTP troubleshooting and packaging instructions, see the **[user manual](docs/User-Manual.md)**.

**Credits:** Mod menu by **AlexZero**. This is an independent community utility; it is not affiliated with Rockstar Games, PlayStation or Deezer.
