<p align="center">
  <a href="README.md">简体中文</a> · <b>English</b>
</p>

<p align="center">
  <img src="docs/icon.png" width="112" alt="JsonPro">
</p>

<h1 align="center">JsonPro</h1>

<p align="center">
  A JSON toolbox for Windows: <b>format · repair · JSONPath query · structural diff · format conversion · data processing · CLI</b><br>
  Fluent Design interface, fully offline — nothing is uploaded anywhere.
</p>

<p align="center">
  <img alt="platform" src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D4">
  <img alt="python" src="https://img.shields.io/badge/python-3.9%2B-3776AB">
  <img alt="license" src="https://img.shields.io/badge/license-GPL--3.0-2f6f4e">
  <img alt="version" src="https://img.shields.io/badge/version-5.1-4f8ef7">
  <a href="https://github.com/893081640/JsonPro/actions/workflows/release.yml"><img alt="build" src="https://github.com/893081640/JsonPro/actions/workflows/release.yml/badge.svg"></a>
</p>

![Main window](docs/screenshot.png)

## Why this exists

JSON you get in the real world is rarely broken in just one way — comments, trailing commas, single quotes, a missing brace. Most online formatters upload the whole payload to a server and answer with a single "parse error" when it fails.

JsonPro finishes the job: **diagnose first, then repair, and say exactly what changed on which line**. Anything it cannot fix is marked in red with a row and column, instead of pretending to succeed. Everything runs on your machine.

## What it does

| Area | Capability |
| --- | --- |
| Format | Indent 2 / 4 / 8 spaces or tabs, keeps Chinese characters unescaped, preserves key order |
| Repair | Comments, single quotes, trailing commas, bare keys, missing/extra/mismatched brackets, BOM, zero-width chars, double-encoded strings, NDJSON |
| Parse | Auto-closes missing brackets, unwraps layered string encoding; opens `.jsonl` / `.ndjson` and merges lines into an array |
| Query | JSONPath: values, indexes, slices, recursion, filters, `&&` / `\|\|`; write hits back with "keep only matches" |
| Browse | Collapsible tree, lazily rendered — 500k records stay responsive; copy path / value / subtree from the context menu |
| Diff | Structural diff (reports paths like `$.data[2].name`) plus a plain line-by-line mode, exportable as a report |
| Convert | JSON → YAML, JSON → XML, YAML / XML → JSON, CSV → JSON, plus CSV export (UTF-8-SIG, opens straight in Excel) and XLSX export (zero-dependency, keeps leading zeros like `007`) |
| Process | Flatten / unflatten (nested ↔ dot paths), masking (phone / ID card / bank card / email plus sensitive field names), mock data from JSON Schema or an example (reproducible with a fixed seed), JWT / Base64 / URL decoding, JSON Patch (RFC 6902) export and apply |
| Validate | JSON Schema validation with every violation path and reason; infer a schema from data; duplicate-key detection |
| Tidy | Deduplicate by key (keep first/last), field filtering, hide null and empty values, saved JSONPath bookmarks; batch-process many files at once |
| Generate | TypeScript / Java / C# / Python models from data; "Copy as" Python literal / SQL INSERT / escaped string |
| Edit | Key-name and `true` / `false` / `null` autocomplete, Settings Center (appearance / editor / shortcuts / system integration), dark/light themes with 5 editor color schemes, Chinese/English UI, find history and `$1` capture-group replace |
| CLI | `jbcli.exe` handles pipes, wildcards, batch output, queries, diffs and stats |

## How it behaves

**Repairs are explained one by one.** The report reads like "line 12: removed trailing comma" — click an entry and the source jumps to that line, highlighted. Problems it cannot fix, such as a missing colon, are flagged in red with an exact row and column instead of being silently mangled. Stray surrogates like `\ud800` — a legal escape that cannot be encoded as UTF-8 — become `�` with a note, rather than blowing up at save time.

**No fake progress on large files.** Above 1.5M characters, or 4,000 characters on a single line, syntax highlighting switches itself off (per-character colouring is what freezes the UI); indenting, searching and copying keep working. Nesting deeper than 900 levels stops with a clear message instead of overflowing the stack.

**Encoding detection that actually works.** UTF-8 (with or without BOM), UTF-16 LE/BE, UTF-32 and GB18030 are all recognised — including the BOM-less "Unicode" files Notepad produces, detected from the 0x00 byte pattern. Saving offers UTF-8, UTF-8 with BOM, or GBK.

**Nothing is lost when you close the window.** Up to 12 tabs, each with independent input, output and query state. Contents are written to `session.json` and restored on the next launch. Closing the last tab clears it; it does not quit the app.

**Single instance and a crash log.** Launching again brings the existing window forward instead of opening a second one. Uncaught exceptions are appended to `%APPDATA%\JsonBeautifier\crash.log`.

## Keyboard shortcuts

| Shortcut | Action | Shortcut | Action |
| --- | --- | --- | --- |
| `Ctrl+Enter` | Format | `Ctrl+F` | Find |
| `Ctrl+R` | Diagnose & repair | `Ctrl+T` | New tab |
| `Ctrl+O` | Open file | `Ctrl+W` | Close tab |
| `Ctrl+S` | Save as JSON | `Ctrl+Z` | Undo (including write-back and keep-only-matches) |
| `Ctrl+,` | Settings Center (shortcuts editable there) | `Ctrl+Wheel` | Zoom font |

## Command line

The GUI is a Windows-subsystem binary with no console, so there is a separate `jbcli.exe` sharing the same engine.

```bash
jbcli input.json -o output.json --indent 4
jbcli *.jsonl -o output_dir --dedup --dedup-key id --hide-empty --csv
jbcli input.json --check                # validate and print stats only
type a.json | jbcli --minify            # read from stdin, collapse to one line
type a.json | jbcli --query "$.data[*].id"
jbcli --diff old.json new.json          # structural diff
jbcli --version
```

With multiple input files, `-o` must be a directory (created if missing). Passing a single filename is rejected outright rather than overwriting the same file again and again.

## Download

Grab `JsonPro-v5.1-win64.zip` (~34 MB) from [Releases](../../releases). Unzip and run — Python is not required.

> `JsonPro.exe`, `jbcli.exe` and `_internal\` must stay in the same folder. `_internal` holds the Qt runtime and cannot be deleted separately.

The bundled manual (`使用说明.txt`) is in Chinese. `packaging/` also ships winget and Scoop manifests (`packaging/make_manifests.py` regenerates them for a release with the new version and SHA256); see [packaging/README.md](packaging/README.md).

## Run from source

```bash
pip install -r requirements.txt
python json_beautifier_fluent.py              # open the window
python json_beautifier_fluent.py --selftest   # self-test (really creates a window, runs queries and diffs)
python json_beautifier.py --smoke             # smoke test: create a window and close it, never shown on screen
```

Development and testing (`requirements-dev.txt` pins pytest / ruff / mypy / coverage):

```bash
pip install -r requirements-dev.txt
python tests/run_all.py          # every suite: lib / fuzz / feature / release / cli / gui-1..5 / frozen
ruff check .                     # lint (configured in ruff.toml)
mypy                             # type check (configured in mypy.ini, covers pure-logic modules)
python -m coverage run tests/run_feature_tests.py && python -m coverage report --fail-under=80
```

CI runs ruff, mypy, the full test suite, `--selftest` and the coverage gate on pushes to `main` and on every pull request — see [.github/workflows/ci.yml](.github/workflows/ci.yml).

## Build

```bash
python build.py             # clean → build → self-test → portable zip (recommended)
python build.py --onefile   # single-file exe
python build.py --no-trim   # re-run this if the packaged app complains about missing Qt plugins
python build.py --dry-run   # show the commands without running them
```

Output lands in `dist\`: the onedir build in `dist\JsonPro\`, the portable archive as `dist\JsonPro-v5.1-win64.zip`. `build.py` also stamps the version into the exe's version resource.

There are two ways to release; either way the version history lives in [CHANGELOG.md](CHANGELOG.md):

```bash
python release.py 5.1        # build locally: bump versions → build & verify → commit, tag → publish release
python release.py 5.1 --ci   # push the tag only: let GitHub Actions do the build and publish
```

Pushing a `v*` tag triggers [.github/workflows/release.yml](.github/workflows/release.yml): install deps → `build.py` (with its self-test) → check the tag matches `APP_VERSION` → generate notes via `release.py --notes` → create the release and upload the zip. If the release already carries an asset with the same name (you just published locally), the workflow skips; re-run it from the Actions tab with `force` checked to rebuild.

## Project layout

```
json_beautifier_fluent.py   main window (Fluent window, tabs, query bar, view dispatch)
json_ui_common.py           shared UI definitions (light/dark colors, editor schemes, shortcut table, config paths)
json_editor.py              editor and widgets (syntax highlighting, gutter, folding, autocomplete, metric cards)
json_dialogs.py             all dialogs (settings center, diff, mask, mock, decode, patch, about, ...)
json_beautifier.py          parsing engine + transforms + CLI
json_repair.py              diagnostics and repair
json_path.py                JSONPath engine
json_diff.py                structural diff + text diff
json_flatten.py             flatten / unflatten (nested ↔ dot paths)
json_patch.py               JSON Patch (RFC 6902) generation and apply
json_mask.py                data masking (text patterns + sensitive field names)
json_mock.py                mock data from JSON Schema or an example
json_decode.py              JWT / Base64 / URL decoding
json_xlsx.py                zero-dependency XLSX writer
json_convert.py             YAML / XML / CSV conversion
json_views.py               collapsible tree model/view
json_table.py               table view (sort / filter / pagination / in-place editing)
json_codegen.py             TypeScript / Java / C# / Python model generation + "Copy as"
json_schema_gen.py          infer JSON Schema from data
json_schema_check.py        schema validation (jsonschema, loaded lazily)
json_batch.py               batch processing (format / repair / dedupe many files)
json_i18n.py                Chinese/English strings and widget translation
json_assoc.py               .json file association and context-menu entry
json_update.py              check the latest GitHub release
cli_entry.py                CLI entry point (packaged as jbcli.exe)
build.py                    one-command build
release.py                  release helper: bump versions, tag, publish (--ci hands the build to Actions)
packaging/                  winget / Scoop manifests and make_manifests.py
tests/                      all test suites (tests/run_all.py runs everything)
CHANGELOG.md                version history
.github/workflows/ci.yml        lint, full tests and coverage gate on push / PR
.github/workflows/release.yml   build and publish from CI on tag push
ruff.toml / mypy.ini / .coveragerc   lint, type-check and coverage configuration
json_beautifier.spec        PyInstaller spec
make_icon.py / make_icon_pro.py   icon generation (Qt drawing, no Pillow)
app.ico                     application icon
使用说明.txt                 full manual (Chinese, shipped with releases)
```

## Configuration

```
%APPDATA%\JsonBeautifier\fluent.ini    window geometry, theme, color scheme, shortcuts, language, options, recent files
%APPDATA%\JsonBeautifier\session.json  unsaved tab contents
%APPDATA%\JsonBeautifier\crash.log     crash log, only created when something goes wrong
```

Delete that folder to reset everything. Drop an empty `portable.flag` next to the executable to enable portable mode: settings go to `JsonPro.ini` beside the program, and session/crash data also stay in the program folder instead of AppData.

## Known limits

- Windows only. The Mica / acrylic effect requires Windows 11 with transparency enabled; otherwise the app falls back to a solid background.
- Nesting is capped at 900 levels. Numbers outside the double range (e.g. `1e400`) are written as `null` with a note — JSON has no `Infinity` literal, and emitting one would break other tools.
- Above 50,000 records the duplicate count is skipped and the card shows "—", so large files do not appear to hang.
- At most 12 tabs. Opening another file when full shows a message and cancels instead of discarding data you were looking at.

## License

[GPL-3.0](LICENSE).

GPLv3 is not a choice here: the UI is built on [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PySide6-Fluent-Widgets), which is distributed under GPLv3, so the program as a whole must also be released under GPLv3. When binaries are distributed, this repository is the corresponding source.

Third-party components:

| Component | License |
| --- | --- |
| [PySide6](https://www.qt.io/qt-for-python) (Qt for Python) | LGPLv3 / commercial |
| [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PySide6-Fluent-Widgets) | GPLv3 |
| [jsonschema](https://github.com/python-jsonschema/jsonschema) | MIT |
| [PyYAML](https://pyyaml.org/) | MIT |
| [PyInstaller](https://pyinstaller.org/) (build only) | GPLv2 with exception |

## Credits

Built with Qt / PySide6 and PySide6-Fluent-Widgets. The Fluent visual language comes from Microsoft Design.
