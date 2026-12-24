# rrr - rclone snapshot browser

`rrr` is a small, keyboard-driven TUI for browsing an `rclone lsjson`
snapshot as a read-only virtual filesystem. It is inspired by `nnn`, but it
never opens the files or the remote it describes: every byte it shows comes
from the JSON file you give it. Besides an lsjson snapshot, it can also
browse the Telegram channel directory tree that
[cpjson.py](https://github.com/woncheol-kim/tgfuse-fork) — the mountless
copy script from the [tgfuse-fork](https://github.com/woncheol-kim/tgfuse-fork)
repository — created, reconstructed from the scan cache inside a cpjson
state file (`--state`, see below). Either way it is strictly read-only and never
talks to rclone or Telegram.

```
rrr listing.json
rrr --state cpjson_2018.state.json
```

The name stands for "rclone read-only ranger".

## Requirements

- Linux (or another Unix with `curses`)
- Python 3.8 or newer
- No third-party Python packages

## Installation

Run it straight from the source tree:

```sh
python3 -m rrr /path/to/listing.json
```

Try the bundled snapshot:

```sh
python3 -m rrr examples/sample.json
python3 -m rrr --state examples/sample-state.json
```

Or install the `rrr` command:

```sh
python3 -m pip install --user .
rrr /path/to/listing.json
```

The `./bin/rrr` launcher can also be used after `chmod +x bin/rrr`.

## Input format

### rclone lsjson snapshot

Generate the snapshot with rclone:

```sh
rclone lsjson remote:path -R > listing.json
```

`rrr` expects the standard JSON array of objects. The fields it uses are
`Path`, `Name`, `Size`, `MimeType`, `ModTime`, and `IsDir`. Any additional
fields are preserved and can be inspected with `Enter` on a file.

Notes:

- Directories may be represented only implicitly by the paths of their
  children; `rrr` creates those directories and marks them as implicit.
- Directories with no files still work when they appear in the snapshot.
- `Size` values of `-1` on directories are treated as zero. Missing or
  invalid values are reported, not silently ignored.
- Duplicate paths, file/directory conflicts, malformed entries, and
  unparseable timestamps are reported in the issue viewer (`i`).
- Empty files, invalid JSON, and non-array documents produce a clear error
  instead of a traceback.

### cpjson state file (`--state`)

```sh
# browse a cpjson state file's scan cache
python3 -m rrr --state cpjson_2018.state.json

# non-interactive summary (tree/issue counts + issue list)
python3 -m rrr --state cpjson_2018.state.json --check

# convert the scan cache to lsjson-style entries (rrr can read them back)
python3 -m rrr --state cpjson_2018.state.json --dump-lsjson out.json
python3 -m rrr out.json
```

`cpjson.py` is the mountless copy script from the
[tgfuse-fork](https://github.com/woncheol-kim/tgfuse-fork) repository.
This mode reads a cpjson.py state JSON whose `scan` cache looks like:

```json
{"scan": {"max_id": 30443,
          "docs": [{"id": 101, "name": "2018", "size": 1,
                    "kind": "directory", "parent_id": "root",
                    "directory_id": "<md5 of path>", "dir_name": "2018"},
                   {"id": 201, "name": "1.mp4", "size": 1722088155,
                    "kind": "file", "parent_id": "<md5 of parent path>"}]}}
```

Paths are reconstructed by walking directory-marker parent chains
(root parent id is the literal `"root"`). A state file without a scan
cache is rejected with a clear error — run cpjson.py once so it scans
the channel first. On top of the scan cache, the state's own
`directories`/`completed` records are overlaid: markers and uploads
that this state recorded but the cache has not caught up with yet
(for example from a cpjson.py run still in progress) are shown too,
marked `Source: directories`/`completed` in their metadata, and
`--check` reports how many entries came from the overlay. Reopen the
state file to pick up newer records; there is no live reload.
`Enter` on a file shows its preserved metadata:
Telegram message id(s), parent id, and for split files the full part
list.

Channel quirks are shown, not hidden:

- **Split parts** — `name.ext.part.001`… and legacy `name.ext.part001`…
  are grouped into one file entry with summed size; part names, sizes,
  and message ids are in the `Enter` metadata. A set with a gap or a
  duplicated part number is still shown (flagged `BrokenPartSet`) and
  reported in the issue viewer.
- **Duplicates** — same parent + name uploaded twice: both are kept,
  later copies shown as `name [dup <message id>]` and reported as
  issues. Duplicate directory markers for one directory id keep the
  newest message and are reported.
- **Orphans** — a file or directory whose parent id has no marker
  (lost marker, partial scan) is shown under a synthetic
  `[orphans]/<parent-id-prefix>/` directory so it stays browsable,
  and reported as an issue. Orphan directory subtrees keep their
  internal structure under that location.
- **Truncated names** — Telegram truncates long document names
  (~69 chars) and normalises punctuation. Names are shown exactly as
  stored in the channel; entries at/over the truncation length carry
  `PossiblyTruncatedName: true` in their metadata. The original
  listing name is not recoverable from the scan cache.
- **Unknown/malformed scan docs** are reported in the issue viewer,
  never fatal.

## Layout

- **Top:** full virtual path (or the active global search query).
- **Middle:** a single `ls -al`-style listing, one entry per line:

  ```
  + d -    1.4G  2024-05-01 12:30  videos/
       -    8.2M  2024-05-01 12:29  notes.txt
  ```

  The marker column shows `+` for selected entries. The type column is `d`
  for directories and `-` for files. Permissions, owner, and group are not
  provided by `rclone lsjson`, so a single `-` placeholder is shown instead
  of fabricated values. Sizes are human readable and directory sizes are
  recursive (`du -h` style).
- **Bottom:** cursor position, selection statistics, filter state, and
  shortcuts. On heights of 9+ rows an extra line describes the highlighted
  entry. Very small terminals degrade gracefully.

Column density adapts to the terminal width: owner/group placeholders are
never invented, timestamps shrink, then disappear, while the name keeps the
remaining space. Wide (CJK) characters are measured in terminal columns and
long paths are truncated from the left.

## Keyboard shortcuts

| Key | Action |
|---|---|
| `j` / `Down` | Move cursor down |
| `k` / `Up` | Move cursor up |
| `h` / `Left` / `Backspace` | Parent directory |
| `l` / `Right` / `Enter` | Enter directory (on a file: show metadata) |
| `g` / `Home` | First entry |
| `G` / `End` | Last entry |
| `Ctrl+u` / `Ctrl+d` | Half page up / down |
| `Ctrl+b` / `Ctrl+f` | One page up / down |
| `PgUp` / `PgDn` | One page up / down |
| `~` | Jump to the virtual root |
| `/` | Incremental search / filter |
| `Tab` (while searching) | Search current directory or entire snapshot |
| `Enter` (while searching) | Keep the filter |
| `Esc` | Cancel search / clear the active filter |
| `n` / `N` | Next / previous match (also after the filter is cleared) |
| `Space` | Toggle selection and advance the cursor |
| `c` | Clear all selections |
| `i` | Parse issues and snapshot statistics |
| `?` | Help |
| `q` | Quit (no confirmation) |

Search is case-insensitive substring matching. Searching inside a directory
filters that directory's immediate entries. Pressing `Tab` switches to a
whole-snapshot search (matching against full virtual paths) whose results can
be entered directly; `Enter`/`l` jumps to the containing directory with the
cursor on the hit. `Esc` always removes the filter but remembers the last
query for `n`/`N`.

Selections persist while navigating and are keyed by full virtual path, so
identically named files in different directories are independent.

## Selection statistics

The status bar shows the number of selected files, directories, total
selected entries, and their combined size. A selected directory contributes
its cached recursive size; a selected entry inside an already-selected
directory is not counted twice. The size is shown as `…` while the
background worker is still aggregating it. Navigation never waits for size
calculation.

## Performance

- JSON is decoded with the standard library's C accelerated parser; parsing
  happens once, before the UI starts.
- The tree is indexed by full path with `O(1)` duplicate detection, then
  sorted once (directories first, case-insensitive names).
- Directory sizes are computed lazily by a daemon thread for the rows that
  are actually visible (plus selected directories), and cached on the node.
  The TUI keeps responding while a large subtree is being summed; completed
  sizes arrive through a queue and trigger a redraw.
- Only visible rows are rendered, and redraws happen only after input,
  resize, or worker results.
- Issue storage and global-search results are capped so a hostile or huge
  snapshot cannot exhaust memory or freeze the UI.

## Tests

```sh
python3 -m unittest discover -v
```

The tests cover path normalization and hierarchy reconstruction, implicit
and empty directories, duplicates/conflicts, Unicode and spaces, deep trees,
recursive size caching, nested-selection accounting, navigation, cursor
restoration, filtering, and whole-snapshot search. `tests/test_state.py`
covers the cpjson state adapter: path reconstruction, empty directories,
duplicate markers, parent cycles, dotted and legacy part grouping, broken
part sets, duplicate files, orphan files/directories, truncated-name
flagging, the directories/completed overlay over a stale scan
cache, and state loading.

## Architecture

| File | Responsibility |
|---|---|
| `rrr/vfs.py` | JSON validation, path parsing, virtual tree, size aggregation, selection statistics |
| `rrr/app.py` | Cursor, navigation, filtering, global search, selection state |
| `rrr/worker.py` | Background directory-size thread |
| `rrr/ui.py` | Curses rendering, input handling, overlays |
| `rrr/format.py` | Human sizes and rclone timestamp parsing |
| `rrr/state.py` | cpjson state scan-cache adapter: marker parent chains to lsjson entries |
| `rrr/__main__.py` | CLI entry point and error reporting |

The state layer has no curses dependency, which keeps it directly testable.

## Limitations

- Strictly read-only: no rename, delete, copy, move, or creation.
- `rrr` does not open files with external programs; `Enter` on a file shows
  the metadata preserved from the snapshot.
- Permissions, ownership, links, and checksums are only shown if the JSON
  happens to contain them; standard `rclone lsjson` does not.
- Timestamps are displayed in the offset rclone recorded; they are not
  converted to the local timezone.
- In `--state` mode the tree is the scan cache (channel only up to
  `scan.max_id`, shown by `--check`) plus this state's own
  `directories`/`completed` overlay. Files uploaded after the last
  scan by cpjson.py with a *different* state file, a FUSE uploader, or
  by hand do not appear until a cpjson run refreshes the cache. For a
  current view, re-run cpjson.py (its incremental scan updates the
  cache) or `--rescan` for a full one.
- Each state file covers one channel/tree; there is no merging of several
  state files.
- The scan cache stores no message dates, so the date column is empty in
  `--state` mode.
- `--state` mode shows what the markers say, including duplicates and
  orphans; there is no download, delete, or repair — fixing them is
  still cpjson.py / manual work.
