# AGENTS.md

## What this is

Single-file Python 3 / tkinter desktop app (Russian UI) for diffing, merging, and QA-checking Stardew Valley SMAPI i18n JSON (`default.json` / `ru.json`). Runtime uses only the Python stdlib + tkinter; tests use stdlib `unittest`. The app makes no network calls. MIT-licensed (`LICENSE`).

## Commands

- Run app: `python stardew_i18n_tool.py`
- Run all tests: `python -m unittest discover -s tests -v`
- Run one test: `python tests/test_stardew_i18n.py TestStardewI18nStudio.test_3way_merge_patch_and_qa -v`
- Build Windows EXE: `build_exe.bat` (auto-installs PyInstaller if missing; overwrites root `Stardew_i18n_Studio.exe`; deletes `build/`, `dist/`, `*.spec`)
- Regenerate icon: `pip install pillow` then `python make_icon.py` (writes `app.ico` in repo root)
- CI: `.github/workflows/tests.yml` runs the full suite on `windows-latest` with Python 3.9 and 3.12 (README says 3.8+). There is no lint/format/typecheck task; don't assume pytest or ruff is installed.

## Architecture

- `stardew_i18n_tool.py` is both the library and the GUI. Pure core: `read_text_smart`, `parse_i18n_text`, `analyze_i18n`, `check_stardew_tokens`, `format_dict_output`. GUI starts at `class StardewI18nApp`; `main()` is at the bottom.
- Do not create a Tk root at import time: tests import the module on headless machines (they still need a Python build with tkinter).
- Parsing is intentionally tolerant: strict JSON → JSONC comment/trailing-comma cleanup → "Bulldozer v2" regex fallback for broken snippets. Do not replace it with plain `json.loads`; string-aware comment removal is required (`//` inside URLs/values is tested).
- SMAPI i18n is flat: valid JSON keeps only top-level string entries; non-string values are skipped and counted in `ParseResult.non_string_skipped`.
- Input encoding auto-detection order: UTF-16 BOM → UTF-8-SIG → UTF-8 → CP1251. Output files must be UTF-8 without BOM, `\n` newlines (SMAPI).
- Token QA regexes intentionally avoid false positives: `$500` is money, not a `$h` portrait command; pure `{{tokens}}` are not "untranslated". Changing these regexes breaks tests.
- Merge output follows the new `default.json` key order; removed keys go to the end only when `keep_removed_in_merge` is enabled.
- Logging: `LOG_LEVEL` env var wins over a local `.env` next to the script/EXE; default is `WARNING`. Setup is in `read_log_level()` / `configure_logging()`.
- Version appears in `APP_VERSION`, the module docstring, and the `build_exe.bat` banner; bump all three together.
- UI text is Russian. Keep user-facing strings Russian.
- `app.ico` must stay in the repo root: `build_exe.bat` passes `--add-data=app.ico;.` and the app loads it through `resource_path`.

## Testing gotchas

- `test_sve_25k_performance` has a hard <3.0 s budget for a 25k-key merge; run it on an idle machine before treating a failure as a regression.
- Tests cover JSONC/Bulldozer parsing, CP1251/UTF-16 reading, empty-file errors, token QA, and the 3-way merge + patch flow. Keep the suite stdlib-only; don't add pytest or new test dependencies.

## Repo hygiene

- Public-bound repository: do not add credentials, `.env` files, private keys, or personal absolute paths.
- `.gitignore` covers Python/PyInstaller artifacts, local env files, and certificates; `.gitattributes` keeps `.bat` as CRLF and source/docs as LF.
- `Stardew_i18n_Studio.exe` is a generated PyInstaller artifact (ignored by git). Never edit or commit it; publish it via GitHub Releases if needed.
- `README.md` is public-facing: keep it free of authoring notes/TODOs and keep its `## Лицензия` section consistent with `LICENSE` (MIT).
