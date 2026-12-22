# <img src="docs/icon.png" width="40" align="top" alt=""> Drive Index

Search and browse your archive drives while they're unplugged. Index a drive
once, and Drive Index remembers every file and folder name on it, with sizes
and dates. Windows 10/11, Python + tkinter.

![Drive Index](docs/preview.png)

Drives are only read, never written to. Files are never opened.

## Download

Get `DriveIndex-vX.Y.Z.exe` from the [latest release](https://github.com/nilsfriden/drive-index/releases/latest).
It's a single file with nothing to install. The exe isn't signed, so Windows
SmartScreen may warn the first time ("More info" > "Run anyway").

## How to use it

1. Plug in a drive, select it in the list and click **Index drive**. You can
   select several at once.
2. Unplug it. Type part of a name in the search field to find out which drive
   something is on, or select a drive to browse its folders.

- Search ignores case and accents, so `bjorn` finds `Björn`. Type several words
  to narrow it down. At least one needs three characters.
- Double-click a match to see it in its folder. Right-click to copy its path,
  or to open it in Explorer when the drive is connected.
- Image sequences (EXR, DPX, TIFF and others) are listed as one item with a
  frame count. Photos stay separate.
- Index a drive again after you change what's on it. If that is stopped or
  fails, the previous index is kept.
- Drives show up by themselves when you plug them in. If one doesn't, click
  **Refresh** or press F5.
- **Eject** safely removes USB drives. **Eject when done** does it after
  indexing. If Windows refuses, Drive Index shows what is using the drive and
  can take it offline instead, which needs administrator rights.
- **Catalog…** exports everything to one file and imports it on another PC. If
  both have the same drive, the newest index wins.

Mac drives work if Windows can read them, for example with MacDrive.

The catalog is in `%LOCALAPPDATA%\DriveIndex\catalog.db`.

## Build

    python test_catalog.py
    .\build.ps1

Needs Python 3.14 with Tk 9, and PyInstaller. `build.ps1` runs the tests and builds the exe. It stops if
that version is already in `dist`.

## License

MIT, see [LICENSE](LICENSE). The bundled font, Inter, is
under the SIL Open Font License (texts in `fonts`).
