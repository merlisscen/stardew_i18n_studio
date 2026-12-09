# AGENTS.md

## What this is

Single-file Python 3 / tkinter desktop app (Russian UI) for diffing, merging, and QA-checking Stardew Valley SMAPI i18n JSON (`default.json` / `ru.json`). Runtime uses only the Python stdlib + tkinter; tests use stdlib `unittest`. No network access.

## Commands

- Run app: `python stardew_i18n_tool.py`
- Run all tests: `python -m unittest discover -s tests -v`
- Run one test: `python tests/test_stardew_i18n.py TestStardewI18nStudio.test_3way_merge_patch_and_qa -v`
- Build Windows EXE: `build_exe.bat` (auto-installs PyInstaller if missing; overwrites root `Stardew_i18n_Studio.exe`; deletes `build/`, `dist/`, `*.spec`)
- Regenerate icon: `pip install pillow` then `python make_icon.py` (writes `app.ico` in repo root)

## Architecture

- `stardew_i18n_tool.py` is both the library and the GUI. Pure/tested core: `read_text_smart`, `parse_i18n_text`, `analyze_i18n`, `check_stardew_tokens`, `format_dict_output`. GUI starts at `class StardewI18nApp`; `main()` is at the bottom.
- Do not create a Tk root at import time: tests import the module on headless machines (they still need a Python build with tkinter).
- Parsing is intentionally tolerant: strict JSON → JSONC comment/trailing-comma cleanup → "Bulldozer v2" regex fallback for broken snippets. Do not replace it with plain `json.loads`; string-aware comment removal is required (`//` inside URLs/values is tested).
- Input encoding auto-detection order: UTF-16 BOM → UTF-8-SIG → UTF-8 → CP1251. Output files must be UTF-8 without BOM, `\n` newlines (SMAPI).
- Token QA regexes intentionally avoid false positives: `$500` is money, not a `$h` portrait command; pure `{{tokens}}` are not "untranslated". Changing these regexes breaks tests.
- Merge output follows the new `default.json` key order; removed keys go to the end only when `keep_removed_in_merge` is enabled.
- Version is duplicated: `APP_VERSION` and the module docstring in `stardew_i18n_tool.py`, plus the `v2.3` banner in `build_exe.bat`; bump all together.
- UI text is Russian. Keep user-facing strings Russian.
- `app.ico` must stay in the repo root: `build_exe.bat` passes `--add-data=app.ico;.` and the app loads it through `resource_path`.

## Testing gotchas

- `test_sve_25k_performance` asserts <3.0 s for a 25k-key merge; it can be flaky on slow/loaded CI. Re-run before suspecting a regression.
- Tests exercise CP1251/UTF-16 reading and the 3-way merge + patch flow. Keep them passing without adding pytest or other dev dependencies.
- `Stardew_i18n_Studio.exe` is a generated PyInstaller artifact (ignored by git). Never edit or commit it; publish it via GitHub Releases if needed.

## Repo hygiene

- Public-bound repository: do not add credentials, `.env` files, private keys, or personal absolute paths.
- `.gitignore` covers Python/PyInstaller artifacts, local env files, and certificates; `.gitattributes` keeps `.bat` as CRLF and source/docs as LF.
