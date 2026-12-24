# tgbrowse — browse a cpjson.py marker tree with rrr

`tgbrowse` is this fork of [rrr](https://github.com/woncheol-kim/rrr)
(master `13fad3a`) with one addition: instead of an `rclone lsjson`
snapshot, it can browse the Telegram channel directory tree that
cpjson.py created, reconstructed from the scan cache inside a cpjson
state file. The curses UI, navigation, search (`/`), selection, and
issue viewer (`i`) are rrr's, unchanged. It is strictly read-only and
never talks to Telegram.

## Usage

```bash
# browse a cpjson state file's scan cache
python3 -m rrr --state cpjson_2018.state.json

# try the bundled synthetic sample
python3 -m rrr --state examples/sample-state.json

# non-interactive summary (tree/issue counts + issue list)
python3 -m rrr --state cpjson_2018.state.json --check

# convert the scan cache to lsjson-style entries (rrr can read them back)
python3 -m rrr --state cpjson_2018.state.json --dump-lsjson out.json
python3 -m rrr out.json

# original rrr mode still works
python3 -m rrr listing.json
```

Keyboard shortcuts are rrr's; see the main `README.md`. `Enter` on a
file shows its preserved metadata: Telegram message id(s), parent id,
and for split files the full part list.

## Input format

A cpjson.py state JSON whose `scan` cache looks like:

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
the channel first.

## How channel quirks are shown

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

## Limitations

- The tree is a snapshot of the scan cache: it reflects the channel
  only up to `scan.max_id` (shown by `--check`) and only as of the
  last cpjson.py run that updated that state file. Files uploaded
  afterwards — by cpjson.py with a different state file, a FUSE
  uploader, or by hand — do not appear until a cpjson run refreshes
  the cache. For a current view, re-run cpjson.py (its incremental
  scan updates the cache) or `--rescan` for a full one.
- Each state file covers one channel/tree; there is no merging of
  several state files.
- No timestamps: the scan cache stores no message dates, so the
  date column is empty in `--state` mode.
- Read-only: no download, delete, rename, or repair. It shows what
  the markers say, including duplicates and orphans; fixing them is
  still cpjson.py / manual work.

## Tests

```bash
python3 -m unittest discover -v
```

`tests/test_state.py` covers path reconstruction, empty directories,
duplicate markers, parent cycles, dotted and legacy part grouping,
broken part sets, duplicate files, orphan files/directories,
truncated-name flagging, and state loading.
