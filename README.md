# DMD · Disk Memory Detector

[中文使用说明](README.cn.md) · [Windows change notifications and USN Journal notes (Chinese)](docs/incremental.md)

DMD tracks which directories and files grew between scans. It stores gzip-compressed JSON snapshots locally. They contain full paths, so keep the history directory private.

## Windows desktop

Download the Windows x64 `.exe` under **Assets** on the [latest release](https://github.com/banfeb/disk-memory-detect/releases/latest). Save it in a writable folder and double-click it. No Python installation is required. The matching `.sha256` file lets you verify the download.

Drop a folder onto the executable to preselect it. A scan only starts on request. The app stores history next to the executable, even when launched from a shortcut. Keep the adjacent `history` folder when upgrading or moving the app. The console entry point remains `.venv\Scripts\dmd.exe`.

## Get started from source

Use Python 3.10 or newer. The Windows desktop interface requires Tk. Skip virtual environment creation if you already have one.

```powershell
git clone https://github.com/banfeb/disk-memory-detect.git
cd disk-memory-detect
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
$dmd = ".\.venv\Scripts\dmd.exe"
& $dmd --help
& $dmd gui
```

The desktop interface opens without scanning. Select a directory and start a scan to save a baseline. Expand the growth ranking to see files, explore the directory tree and treemap, or select two snapshots on the history tab. The interface and CLI messages are in Chinese.

![DMD](./assets/dmd.png)

## Command line

Start with a small directory. The following examples use this repository's Python package.

```powershell
& $dmd run .\dmd --topn 5 --minsize 0 --lookback_days 7
& $dmd run .\dmd --files 5 --summary
& $dmd history .\dmd
& $dmd compare .\dmd
& $dmd compare .\dmd --days 7
& $dmd compare .\dmd --from 2026-12-01 --to 2026-12-27
& $dmd watch .\dmd --identify-moves --interval 5 --reconcile 3600
```

- `run` saves a new snapshot and compares it with the latest valid baseline. On the first run it estimates the current size of surviving files created within the last seven days. Use `--lookback_days` or `--lookback-days` to adjust this estimate.
- `history` lists snapshots in chronological order. `compare` reads saved snapshots without scanning. By default it compares the last two. Use snapshot filenames or inclusive ISO dates for `--from` and `--to`. With a start bound or `--days`, it compares the earliest and latest entries within the range. Days count back from the last selected snapshot.
- `watch` starts with a full scan of the requested directory. Windows notifications allow updates to changed paths. An overflow or periodic reconciliation triggers a full scan. Other systems and notification failures fall back to polling. Stop with Ctrl+C. Each changed batch saves a complete snapshot. History is never automatically pruned.
- `--history-dir PATH` sets the snapshot location for all commands. It defaults to `./history` relative to the current working directory. Use the same location across runs. Existing 0.1.x trees are readable.
- `--identify-moves` records file identities at additional metadata cost on Windows. Enable it on both scans to recognize unique same-volume moves. Ambiguous hard links and absent IDs fall back to path matching.

## Reading the numbers

Each file contributes once to its direct parent. The default ranking lists positive direct net growth, even if an ancestor shrank. `--topn` defaults to 3. `--minsize` is an inclusive threshold in bytes. `--files` defaults to 3 and accepts 0 to hide details. `--summary` separately groups gross increases by first-level branch and collapses single paths to the deepest common directory. Do not sum the summary and ranking.

Logical file sizes can differ from physical usage due to hard links, sparse files, compression and filesystem metadata. Whole-volume statistics include paths outside the scan. DMD skips symlinks, junctions and the active history folder. Unreadable entries are marked and excluded from the comparison. Older scans may have followed links.

## Build DMD.exe on Windows

The executable is a local build artifact. After installing the project, close any running copy and run these commands in the repository root. Rebuild after source changes to refresh the desktop binary.

```powershell
.\.venv\Scripts\python.exe -m pip install "pyinstaller>=6.14,<7" Pillow
.\.venv\Scripts\python.exe tools\build_windows.py
```

## Publish a Windows release

Tag the commit you want to ship. It must contain the [release workflow](.github/workflows/release.yml). For example, to publish version `v0.5.1` from the current commit, run the following commands.

```powershell
git tag -a v0.5.1 -m "DMD v0.5.1"
git push origin v0.5.1
```

Pushing a `vMAJOR.MINOR.PATCH` tag with three numeric components runs the tests and builds the Windows x64 app. After verifying the SHA-256 checksum, GitHub Actions creates a release for that tag with the EXE and checksum file attached. Branch pushes do not publish releases. For a preview build, select **Run workflow** on `main` in [Windows release](https://github.com/banfeb/disk-memory-detect/actions/workflows/release.yml) and download the artifact from the run.

## Tests and bounded benchmark

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -v
.\.venv\Scripts\python.exe -m benchmarks.benchmark
```

Tests use small temporary directories and synthetic snapshots. The benchmark creates 256 tiny files and compares in-memory directories with 1,000 and 4,000 entries.
