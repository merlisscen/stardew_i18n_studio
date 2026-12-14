#!/usr/bin/env python3
"""Stardew Valley i18n Studio (v2.3) — Extractor · Merger · QA.

Zero-dependency Windows/cross-platform desktop utility (Python stdlib + tkinter/ttk)
for translating and updating SMAPI mod i18n files (default.json / ru.json):
- Safe JSONC/JSON5 parser (ignores // and /* */ ONLY outside string literals,
  handles trailing commas, BOM, UTF-16, CP1251, and empty "" values).
- Bulldozer v2 fallback lexer for broken/partial JSON snippets.
- Finds new keys, removed keys, untranslated keys (ignoring pure tokens),
  and 3-way changed originals.
- One-click Auto-Merge into a clean, valid ru.json (preserving new default.json
  key order and optionally merging translated new lines back in).
- Built-in Stardew Valley / SMAPI token QA checker ({{tokens}}, {0}, $h/$b/$q
  without false positives on $500, # splits, ^ breaks, %commands, duplicates).
- Windows-ready: High-DPI sharp fonts, Ctrl+C/V/X/A/Z/S work on Russian layout,
  right-click context menus, filter-aware Save guard, PyInstaller --onefile icon.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
import tkinter as tk
from collections import Counter
from dataclasses import dataclass, field
from tkinter import filedialog, messagebox, scrolledtext, ttk

APP_VERSION = "2.3"
APP_TITLE = f"Stardew i18n Studio v{APP_VERSION} — Extractor · Merger · QA"

logger = logging.getLogger(__name__)

# --- Single-pass JSONC / JSON5 lexer regexes ---
_JSONC_TOKEN_RE = re.compile(
    r'("(?:\\.|[^"\\])*")'
    r"|//[^\r\n]*"
    r"|/\*.*?\*/",
    re.DOTALL,
)

_TRAILING_COMMA_RE = re.compile(
    r'("(?:\\.|[^"\\])*")'
    r"|,\s*(?=[}\]])",
    re.DOTALL,
)

# Bulldozer v2 pair extractor: supports EMPTY "" values and escaped quotes
_PAIR_RE = re.compile(
    r'("(?:\\.|[^"\\])*")\s*:\s*("(?:\\.|[^"\\])*")',
    re.DOTALL,
)

# Stardew Valley / SMAPI token patterns for QA validation
_TOKEN_MUSTACHE_RE = re.compile(r"\{\{[^{}]+\}\}")
_TOKEN_GENDER_BLOCK_RE = re.compile(r"\$\{[^{}]*\}\$")
_TOKEN_BRACE_FMT_RE = re.compile(r"\{[0-9a-zA-Z_.:-]+\}")
# Match portrait/dialogue commands ($h, $b, $q, $r, $1..$9, $neutral), NOT money like $500 or $1000
_TOKEN_PORTRAIT_RE = re.compile(r"\$(?:[a-zA-Z][a-zA-Z0-9_]*|[0-9](?!\d))")
_TOKEN_MAIL_ITEM_RE = re.compile(r"%\s*item\b[^%]*%%", re.IGNORECASE)
_TOKEN_PERCENT_RE = re.compile(r"%[a-zA-Z][a-zA-Z0-9_]*")
_TOKEN_MAIL_TAG_RE = re.compile(
    r"\[(?:#|letterbg\s+[^\]]+|textcolor\s+[^\]]+)\]", re.IGNORECASE
)
_TOKEN_STARDEW_16_RE = re.compile(
    r"\[(?:LocalizedText|ItemName|FarmName|GenderedText|NumberWithSeparators|"
    r"EscapedText|ArticleFor|AchievementName|BuildingName|CharacterName|"
    r"LocationName|MovieName|QuestName|SkillName|ToolName|WeatherName|"
    r"PositiveAdjective|NegativeAdjective|CapitalizeFirstLetter|"
    r"LowercaseFirstLetter|UppercaseFirstLetter)(?:\s[^\]]*)?\]"
)
_TOKEN_AT_RE = re.compile(r"@(?![A-Za-z0-9-]+\.[A-Za-z]{2,})")
_HAS_LATIN_RE = re.compile(r"[A-Za-z]{2,}")


def resource_path(rel_name: str) -> str:
    """Resolve bundled asset path both from source and from PyInstaller --onefile."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel_name)


def enable_windows_dpi_awareness() -> None:
    """Make Tk text sharp on Windows 10/11 High-DPI displays (125%/150%/200%)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            ctypes.windll.user32.SetProcessDPIAware()
    except (AttributeError, ImportError, OSError) as exc:
        logger.debug("DPI awareness is unavailable: %s", exc)


class EmptyFileError(ValueError):
    """Raised when a selected i18n file exists but contains zero bytes."""


@dataclass
class ParseResult:
    data: dict[str, str] = field(default_factory=dict)
    mode: str = "empty"  # "empty" | "json" | "bulldozer"
    duplicates: list[str] = field(default_factory=list)
    non_string_skipped: int = 0
    error_note: str = ""


@dataclass
class QAIssue:
    key: str
    kind: str  # "error" | "warn"
    message: str


@dataclass
class AnalysisResult:
    old_tr: ParseResult
    new_orig: ParseResult
    old_orig: ParseResult | None
    new_keys: dict[str, str]
    changed_orig: dict[str, tuple[str, str, str]]  # key -> (old_orig, new_orig, cur_tr)
    removed_keys: dict[str, str]
    untranslated: dict[str, str]
    merged: dict[str, str]
    qa_issues: list[QAIssue]


# ============================================================================
# Core Parsing Engine (JSONC + Bulldozer v2)
# ============================================================================

def read_text_smart(file_path: str) -> tuple[str, str]:
    """Read text trying common encodings; raise EmptyFileError for a zero-byte file."""
    with open(file_path, "rb") as f:
        raw = f.read()
    if not raw:
        raise EmptyFileError(
            f"Файл «{os.path.basename(file_path)}» пуст (0 байт). "
            "Похоже, он не сохранился или скачался неправильно. "
            "Выберите корректный JSON-файл SMAPI (default.json или ru.json)."
        )
    # Check UTF-16 BOM explicitly before UTF-8
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), "utf-16"
    for enc in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8 (replace)"


def strip_jsonc_comments(text: str) -> str:
    """Remove // and /* */ comments WITHOUT touching anything inside string literals."""
    return _JSONC_TOKEN_RE.sub(lambda m: m.group(1) if m.group(1) is not None else "", text)


def remove_trailing_commas(text: str) -> str:
    """Remove trailing commas before } or ] WITHOUT touching string literals."""
    return _TRAILING_COMMA_RE.sub(lambda m: m.group(1) if m.group(1) is not None else "", text)


def _decode_json_string(literal: str) -> str:
    """Safely unescape a JSON double-quoted string literal, tolerating raw newlines."""
    try:
        return json.loads(literal)
    except json.JSONDecodeError:
        inner = literal[1:-1]
        patched = (
            inner.replace("\r\n", "\\n")
            .replace("\r", "\\n")
            .replace("\n", "\\n")
            .replace("\t", "\\t")
        )
        try:
            return json.loads(f'"{patched}"')
        except json.JSONDecodeError:
            return inner


def parse_i18n_text(raw_text: str) -> ParseResult:
    """Parse SMAPI i18n JSON/JSONC text with strict JSON first, Bulldozer v2 fallback."""
    cleaned_raw = raw_text.lstrip("\ufeff").strip()
    if not cleaned_raw:
        return ParseResult(mode="empty")

    no_comments = strip_jsonc_comments(cleaned_raw)
    json_ready = remove_trailing_commas(no_comments)

    dup_keys: list[str] = []
    non_str_count = 0

    def _pairs_hook(pairs: list[tuple[str, object]]) -> dict[str, object]:
        seen = set()
        out: dict[str, object] = {}
        for k, v in pairs:
            if k in seen:
                dup_keys.append(k)
            seen.add(k)
            out[k] = v
        return out

    try:
        obj = json.loads(json_ready, object_pairs_hook=_pairs_hook)
        if isinstance(obj, dict):
            flat: dict[str, str] = {}
            for k, v in obj.items():
                if isinstance(v, str):
                    flat[str(k)] = v
                else:
                    non_str_count += 1
            return ParseResult(
                data=flat,
                mode="json",
                duplicates=list(dict.fromkeys(dup_keys)),
                non_string_skipped=non_str_count,
            )
    except json.JSONDecodeError as exc:
        parse_err = f"{exc.msg} (строка {exc.lineno}, поз. {exc.colno})"
    else:
        parse_err = "Корень JSON не является объектом { ... }"

    # Fallback: Bulldozer v2 (handles snippets, missing braces/commas, broken syntax)
    data: dict[str, str] = {}
    b_dups: list[str] = []
    for m in _PAIR_RE.finditer(no_comments):
        k = _decode_json_string(m.group(1))
        v = _decode_json_string(m.group(2))
        if k in data:
            b_dups.append(k)
        data[k] = v

    return ParseResult(
        data=data,
        mode="bulldozer",
        duplicates=list(dict.fromkeys(b_dups)),
        error_note=parse_err,
    )


# ============================================================================
# Diff, Merge & Stardew Valley Token QA Engine
# ============================================================================

def _extract_mustache_tokens(text: str) -> tuple[list[str], str]:
    """Extract top-level {{...}} tokens (supporting nested {{...}}) and return stripped text."""
    if "{{" not in text:
        return [], text
    tokens: list[str] = []
    stripped_parts: list[str] = []
    depth = 0
    start = -1
    last_end = 0
    i = 0
    n = len(text)
    while i < n:
        if i + 1 < n and text[i] == "{" and text[i + 1] == "{":
            if depth == 0:
                stripped_parts.append(text[last_end:i])
                start = i
            depth += 1
            i += 2
            continue
        if i + 1 < n and text[i] == "}" and text[i + 1] == "}" and depth > 0:
            depth -= 1
            if depth == 0 and start != -1:
                tokens.append(text[start : i + 2])
                last_end = i + 2
                start = -1
            i += 2
            continue
        i += 1
    stripped_parts.append(text[last_end:])
    return tokens, "".join(stripped_parts)


def _strip_all_tokens(text: str) -> str:
    """Remove SMAPI/Stardew control tokens before checking if translatable Latin text remains."""
    _, s = _extract_mustache_tokens(text)
    if "[" in s:
        s = _TOKEN_MAIL_TAG_RE.sub("", s)
        s = _TOKEN_STARDEW_16_RE.sub("", s)
    if "$" in s:
        s = _TOKEN_GENDER_BLOCK_RE.sub("", s)
        s = _TOKEN_PORTRAIT_RE.sub("", s)
    if "{" in s:
        s = _TOKEN_BRACE_FMT_RE.sub("", s)
    if "%" in s:
        s = _TOKEN_MAIL_ITEM_RE.sub("", s)
        s = _TOKEN_PERCENT_RE.sub("", s)
    return s


def _extract_tokens(text: str) -> dict[str, Counter]:
    mustache_list, no_mustache = _extract_mustache_tokens(text)
    clean_for_braces = _TOKEN_GENDER_BLOCK_RE.sub("", no_mustache) if "${" in no_mustache else no_mustache

    sys_tags: list[str] = []
    if "[" in text:
        sys_tags.extend(_TOKEN_MAIL_TAG_RE.findall(text))
        sys_tags.extend(_TOKEN_STARDEW_16_RE.findall(text))

    mail_items: list[str] = []
    pct_source = text
    if "%" in text:
        mail_items = _TOKEN_MAIL_ITEM_RE.findall(text)
        if mail_items:
            pct_source = _TOKEN_MAIL_ITEM_RE.sub("", text)

    return {
        "mustache": Counter(mustache_list),
        "braces": Counter(_TOKEN_BRACE_FMT_RE.findall(clean_for_braces)) if "{" in clean_for_braces else Counter(),
        "portrait": Counter(_TOKEN_PORTRAIT_RE.findall(clean_for_braces)) if "$" in clean_for_braces else Counter(),
        "percent": Counter(_TOKEN_PERCENT_RE.findall(pct_source)) if "%" in pct_source else Counter(),
        "mail_item": Counter(mail_items),
        "sys_tag": Counter(sys_tags),
    }


def check_stardew_tokens(key: str, orig: str, trans: str) -> list[QAIssue]:
    """Validate that Stardew Valley / SMAPI control tokens survived translation intact."""
    issues: list[QAIssue] = []
    if not orig and not trans:
        return issues

    o_tok = _extract_tokens(orig)
    t_tok = _extract_tokens(trans)

    labels = {
        "mustache": "SMAPI токен {{...}}",
        "braces": "Плейсхолдер {...}",
        "portrait": "Команда диалога $...",
        "percent": "Подстановка %...",
        "mail_item": "Тег вложения письма % item ... %%",
        "sys_tag": "Системный тег [...]",
    }
    for cat, label in labels.items():
        missing = o_tok[cat] - t_tok[cat]
        extra = t_tok[cat] - o_tok[cat]
        if missing:
            items = ", ".join(sorted(missing.keys()))
            issues.append(QAIssue(key, "error", f"Потерян {label}: {items}"))
        if extra:
            items = ", ".join(sorted(extra.keys()))
            issues.append(QAIssue(key, "error", f"Лишний/изменённый {label}: {items}"))

    # Check '#%' narrative action command in dialogues
    if "#%" in orig or "#%" in trans:
        o_hp = orig.count("#%")
        t_hp = trans.count("#%")
        if o_hp != t_hp:
            issues.append(
                QAIssue(key, "error", f"Не совпадает число команд '#%': в оригинале {o_hp}, в переводе {t_hp}")
            )

    # Check '#' dialogue split count
    if "#" in orig or "#" in trans:
        o_hash = orig.count("#")
        t_hash = trans.count("#")
        if o_hash != t_hash:
            issues.append(
                QAIssue(key, "warn", f"Не совпадает число разделителей '#': в оригинале {o_hash}, в переводе {t_hash}")
            )

    # Check '^': gender switch in dialogue or line break in mail (translator may add extra in RU)
    if "^" in orig:
        o_caret = orig.count("^")
        t_caret = trans.count("^")
        if t_caret < o_caret:
            issues.append(
                QAIssue(
                    key,
                    "warn",
                    f"В переводе меньше символов '^' (пол в диалоге / перенос в письме): "
                    f"в оригинале {o_caret}, в переводе {t_caret}",
                )
            )

    # Check '@' player-name token
    if "@" in orig:
        o_at = len(_TOKEN_AT_RE.findall(orig))
        t_at = len(_TOKEN_AT_RE.findall(trans))
        if t_at < o_at:
            issues.append(
                QAIssue(key, "warn", "Потерян символ '@' (подстановка имени игрока)")
            )

    # Check '¦' mail gender separator
    if "¦" in orig or "¦" in trans:
        o_bar = orig.count("¦")
        t_bar = trans.count("¦")
        if o_bar != t_bar:
            issues.append(
                QAIssue(
                    key,
                    "warn",
                    f"Не совпадает число разделителей пола в письмах '¦': в оригинале {o_bar}, в переводе {t_bar}",
                )
            )

    # Unbalanced {{ / }} or ${ / }$ (strip {{...}} first so "}}$h" isn't misread as "}$")
    if "{{" in trans or "}}" in trans:
        if trans.count("{{") != trans.count("}}"):
            issues.append(QAIssue(key, "error", "Непарные скобки {{ / }} в переводе"))
    if "${" in trans or "}$" in trans:
        _, no_mustache_trans = _extract_mustache_tokens(trans)
        if ("${" in no_mustache_trans or "}$" in no_mustache_trans) and (
            no_mustache_trans.count("${") != no_mustache_trans.count("}$")
        ):
            issues.append(QAIssue(key, "error", "Непарный гендерный блок ${ / }$ в переводе"))

    return issues


def analyze_i18n(
    raw_old_tr: str,
    raw_new_orig: str,
    raw_old_orig: str = "",
    raw_new_tr_patch: str = "",
    keep_removed_in_merge: bool = False,
) -> AnalysisResult:
    old_tr = parse_i18n_text(raw_old_tr)
    new_orig = parse_i18n_text(raw_new_orig)
    old_orig = parse_i18n_text(raw_old_orig) if raw_old_orig.strip() else None
    patch_tr = parse_i18n_text(raw_new_tr_patch) if raw_new_tr_patch.strip() else None

    new_keys: dict[str, str] = {}
    changed_orig: dict[str, tuple[str, str, str]] = {}
    untranslated: dict[str, str] = {}
    merged: dict[str, str] = {}
    qa_issues: list[QAIssue] = []

    for d in old_tr.duplicates:
        qa_issues.append(QAIssue(d, "warn", "Дубликат ключа в старом переводе (использовано последнее значение)"))
    for d in new_orig.duplicates:
        qa_issues.append(QAIssue(d, "warn", "Дубликат ключа в новом default.json"))

    patch_map = patch_tr.data if patch_tr else {}

    for k, orig_val in new_orig.data.items():
        if k not in old_tr.data:
            new_keys[k] = orig_val
            if k in patch_map:
                merged[k] = patch_map[k]
                qa_issues.extend(check_stardew_tokens(k, orig_val, patch_map[k]))
            else:
                merged[k] = orig_val
        else:
            cur_tr = patch_map.get(k, old_tr.data[k])
            merged[k] = cur_tr

            # 3-way check: original English text changed between old_orig and new_orig
            if old_orig and k in old_orig.data and old_orig.data[k] != orig_val:
                changed_orig[k] = (old_orig.data[k], orig_val, cur_tr)

            # Untranslated heuristic: identical to new_orig AND has real Latin words outside tokens
            if cur_tr == orig_val and _HAS_LATIN_RE.search(_strip_all_tokens(orig_val)):
                untranslated[k] = orig_val

            qa_issues.extend(check_stardew_tokens(k, orig_val, cur_tr))

    removed_keys: dict[str, str] = {
        k: v for k, v in old_tr.data.items() if k not in new_orig.data
    }

    if keep_removed_in_merge:
        for k, v in removed_keys.items():
            if k not in merged:
                merged[k] = v

    return AnalysisResult(
        old_tr=old_tr,
        new_orig=new_orig,
        old_orig=old_orig,
        new_keys=new_keys,
        changed_orig=changed_orig,
        removed_keys=removed_keys,
        untranslated=untranslated,
        merged=merged,
        qa_issues=qa_issues,
    )


def format_dict_output(data: dict[str, str], full_json: bool = True) -> str:
    """Format dict either as valid indented JSON or as bare \"key\": \"val\", lines."""
    if not data:
        return "{}" if full_json else ""
    if full_json:
        return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    lines = [
        f"  {json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)},"
        for k, v in data.items()
    ]
    return "\n".join(lines) + "\n"


_STARDEW_TOKEN_RULES = """Справочник синтаксиса и токенов Stardew Valley / SMAPI (1.6+):
1. Токены подстановки (НЕ переводить и НЕ удалять):
   - {{ключ}}, {{i18n: ключ}} и аргументы через | внутри {{...}} (напр. {{i18n: today |day={{DayOfWeek}}}}).
   - {0}, {1}, {2} — числовые плейсхолдеры C#.
   - %noun, %adj, %farm, %pet, %spouse, %fork и др. подстановки %.
   - Встроенные токены 1.6 в квадратных скобках: [LocalizedText ...], [ItemName ...], [FarmName], [GenderedText ...], [NumberWithSeparators ...] (переводить содержимое внутри них нельзя; обычные переводимые надписи в скобках вроде [Press E] можно переводить).
   - Теги писем: [#] (разделитель текста и заголовка письма), [letterbg номер], [textcolor цвет], % item ... %% (вложение предмета/денег — всегда с пробелом после % и %% в конце).
2. Команды диалогов (структуру и коды #...# сохранять; в вопросах/ответах переводится ТОЛЬКО текст после последнего #):
   - #$b# (разрыв окна диалога), #$e# (конец реплики), #$c Шанс# (случайный выбор), #$d условие# (ветвление), #% (повествование без портрета).
   - #$q ID# (вопрос) и #$r ID очки#Текст ответа (например, в «#$r 101 20#Yes!» переводится только «Yes!»).
3. Коды портретов NPC (ставятся в конце фразы перед #$b#, #$e# или концом строки):
   - $0 (нейтральный), $1 или $h (счастливый), $2 или $s (грустный), $3 или $u (уникальный), $4 или $l (влюблённый), $5 или $a (злой), а также $6, $7... (доп. портреты).
   - ВАЖНО: суммы денег в оригинале вроде $500 или $1000 — это НЕ портреты (переводятся как 500з / 1000з).
4. Пол, имя игрока и переносы:
   - @ — автоматическая подстановка имени фермера (сохранять!).
   - ^ в ДИАЛОГАХ делит реплику по полу целиком (мужской^женский); в ПИСЬМАХ одиночный ^ — перенос строки, ^^ — пустая строка.
   - ${мужской^женский}$ или ${мужской^женский^нейтральный}$ — выбор слова/окончания по полу внутри фразы.
   - ¦ — разделитель мужского и женского вариантов текста в письмах (слева мужской, справа женский).
   - \\n — перенос строки; символы <, >, =, +, *, ` в игровом шрифте отображаются как иконки (сердце, стрелка, звезда, монета, кнопка, нота) — не удалять их, если они использованы как значки."""


def build_translate_prompt_bundle(strings: dict[str, str]) -> str:
    """Build a ready-to-paste LLM prompt + valid JSON with new/untranslated strings."""
    if not strings:
        return ""
    json_block = json.dumps(strings, ensure_ascii=False, indent=2)
    return (
        "Переведи значения в этом JSON с английского на русский для мода Stardew Valley (SMAPI).\n"
        "Верни ТОЛЬКО один валидный JSON-объект (без комментариев и лишних пояснений) с точно такими же "
        "ключами и в том же порядке, чтобы ответ можно было сразу вставить в поле «Патч» и влить в ru.json.\n\n"
        f"{_STARDEW_TOKEN_RULES}\n\n"
        "Правила оформления ответа:\n"
        "- Внутренние двойные кавычки внутри перевода экранируй как \\\".\n"
        "- Для согласования по роду в русском диалоге можно аккуратно использовать ${мужской^женский}$.\n"
        "- Переводи живым, естественным русским языком в стиле Stardew Valley.\n\n"
        f"```json\n{json_block}\n```\n"
    )


def build_qa_audit_prompt_bundle(res: AnalysisResult, max_keys: int = 80) -> str:
    """Build an LLM audit prompt with original EN, current RU, QA warnings, and full Stardew rules."""
    if not res.qa_issues:
        return ""

    grouped: dict[str, list[QAIssue]] = {}
    for iss in res.qa_issues:
        grouped.setdefault(iss.key, []).append(iss)

    entries: list[str] = []
    keys_list = list(grouped.keys())
    for k in keys_list[:max_keys]:
        orig_val = res.new_orig.data.get(k)
        cur_tr = res.merged.get(k)
        lines = [f"Ключ: {json.dumps(k, ensure_ascii=False)}"]
        if orig_val is not None:
            lines.append(f"  [EN оригинал]: {json.dumps(orig_val, ensure_ascii=False)}")
        if cur_tr is not None:
            lines.append(f"  [RU перевод] : {json.dumps(cur_tr, ensure_ascii=False)}")
        for iss in grouped[k]:
            tag = "ОШИБКА" if iss.kind == "error" else "ПРЕДУПР"
            lines.append(f"  [QA {tag}]: {iss.message}")
        entries.append("\n".join(lines))

    truncated_note = ""
    if len(keys_list) > max_keys:
        truncated_note = (
            f"\n(Показаны первые {max_keys} из {len(keys_list)} проблемных ключей.)\n"
        )

    return (
        "Проверь замечания QA для перевода мода Stardew Valley (SMAPI).\n"
        "Ниже даны ТОЛЬКО проблемные ключи: Ключ, Оригинал (EN), Текущий перевод (RU) и список замечаний.\n\n"
        f"{_STARDEW_TOKEN_RULES}\n\n"
        "ВАЖНО при аудите:\n"
        "- Некоторые отличия переводчик мог сделать ЦЕЛЕНАПРАВЛЕННО под русский язык (например, "
        "добавил ${мужской^женский}$ / ^ в диалоге там, где в английском нет рода, или осознанно "
        "поправил переносы ^ / \\n в письме). НЕ ломай осознанные решения переводчика!\n"
        "- Реальные поломки — это переведённые или потерянные {{...}}, {0}, #$b#/#$e#/#$q/#$r/#%, "
        "пропавшие портреты ($h/$s/$u/$l/$a/$0..$5), сломанные %... / % item ... %%, [letterbg ...], "
        "[LocalizedText ...], [#], непарные {{ / }} или ${ / }$.\n\n"
        "Задача:\n"
        "1. Кратко раздели ключи на «Реально сломано (нужно починить)» и «Ложная тревога (оставить как есть)».\n"
        "2. В конце выведи ОДИН валидный JSON-объект ТОЛЬКО с теми ключами, которые реально нужно исправить "
        "(с готовым исправленным русским текстом), чтобы я сразу вставил его в поле «Патч» и влил в ru.json.\n"
        f"{truncated_note}\n"
        + "\n\n".join(entries)
        + "\n"
    )


# ============================================================================
# GUI Application (tkinter + ttk, Dark / Light theme, Windows RU shortcuts)
# ============================================================================

THEMES = {
    "dark": {
        "bg": "#1e1f22",
        "panel": "#2b2d30",
        "editor_bg": "#16171a",
        "editor_fg": "#e6e8ec",
        "muted": "#9aa0a6",
        "accent": "#4caf50",
        "accent_hover": "#43a047",
        "btn_bg": "#383a40",
        "btn_fg": "#f1f3f4",
        "border": "#3f4147",
        "select_bg": "#2b4f7c",
    },
    "light": {
        "bg": "#f3f4f6",
        "panel": "#ffffff",
        "editor_bg": "#ffffff",
        "editor_fg": "#1f2937",
        "muted": "#6b7280",
        "accent": "#2e7d32",
        "accent_hover": "#1b5e20",
        "btn_bg": "#e5e7eb",
        "btn_fg": "#111827",
        "border": "#d1d5db",
        "select_bg": "#bfdbfe",
    },
}


class Tooltip:
    """Lightweight hover tooltip for buttons and checkboxes."""

    def __init__(self, widget: tk.Widget, text: str, delay_ms: int = 350) -> None:
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self._after_id: str | None = None
        self._tip: tk.Toplevel | None = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _e: tk.Event) -> None:
        self._hide()
        self._after_id = self.widget.after(self.delay_ms, self._show)

    def _show(self) -> None:
        if self._tip is not None:
            return
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        lbl = tk.Label(
            tip,
            text=self.text,
            justify=tk.LEFT,
            wraplength=360,
            bg="#202225",
            fg="#f1f3f4",
            relief=tk.SOLID,
            bd=1,
            padx=8,
            pady=5,
            font=("Segoe UI", 9),
        )
        lbl.pack()
        self._tip = tip

    def _hide(self, _e: tk.Event | None = None) -> None:
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except tk.TclError:
                logger.debug("Tooltip timer was already cancelled")
            self._after_id = None
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                logger.debug("Tooltip window was already destroyed")
            self._tip = None


class StardewI18nApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("1240x850")
        self.root.minsize(920, 620)
        self._set_window_icon()

        self.theme_name = "dark"
        self.last_result: AnalysisResult | None = None
        self.show_3way_var = tk.BooleanVar(value=False)
        self.full_json_var = tk.BooleanVar(value=True)
        self.keep_removed_var = tk.BooleanVar(value=False)
        self.search_var = tk.StringVar(value="")

        self.style = ttk.Style(self.root)
        try:
            self.style.theme_use("clam")
        except tk.TclError:
            logger.debug("ttk theme 'clam' is unavailable; using the platform default")

        self._build_ui()
        self._apply_theme()
        self._bind_shortcuts()

    def _set_window_icon(self) -> None:
        ico = resource_path("app.ico")
        if os.path.exists(ico):
            try:
                self.root.iconbitmap(ico)
            except (OSError, tk.TclError) as exc:
                logger.debug("Window icon could not be applied: %s", exc)

    # --- UI construction ---

    def _build_ui(self) -> None:
        self.header_frame = tk.Frame(self.root)
        self.header_frame.pack(fill=tk.X, padx=12, pady=(10, 6))

        self.title_lbl = tk.Label(
            self.header_frame,
            text=f"Stardew i18n Studio v{APP_VERSION}",
            font=("Segoe UI", 13, "bold"),
        )
        self.title_lbl.pack(side=tk.LEFT)

        self.chk_3way = tk.Checkbutton(
            self.header_frame,
            text="3-way diff (старый default.json)",
            variable=self.show_3way_var,
            command=self._toggle_3way_pane,
            font=("Segoe UI", 9),
        )
        self.chk_3way.pack(side=tk.LEFT, padx=(18, 8))

        self.chk_full_json = tk.Checkbutton(
            self.header_frame,
            text="Валидный JSON { ... }",
            variable=self.full_json_var,
            command=self._render_current_results,
            font=("Segoe UI", 9),
        )
        self.chk_full_json.pack(side=tk.LEFT, padx=6)

        self.chk_keep_removed = tk.Checkbutton(
            self.header_frame,
            text="Оставлять устаревшие при Merge",
            variable=self.keep_removed_var,
            command=lambda: self.run_analysis() if self.last_result is not None else None,
            font=("Segoe UI", 9),
        )
        self.chk_keep_removed.pack(side=tk.LEFT, padx=6)

        self.btn_theme = tk.Button(
            self.header_frame,
            text="☀ Светлая",
            command=self._toggle_theme,
            font=("Segoe UI", 9),
            relief=tk.FLAT,
            padx=10,
            pady=3,
        )
        self.btn_theme.pack(side=tk.RIGHT)

        self.btn_swap = tk.Button(
            self.header_frame,
            text="⇄ Поменять местами",
            command=self._swap_inputs,
            font=("Segoe UI", 9),
            relief=tk.FLAT,
            padx=10,
            pady=3,
        )
        self.btn_swap.pack(side=tk.RIGHT, padx=(0, 8))

        # Main vertical PanedWindow
        self.main_pane = tk.PanedWindow(
            self.root, orient=tk.VERTICAL, sashwidth=6, sashrelief=tk.FLAT, bd=0
        )
        self.main_pane.pack(fill=tk.BOTH, expand=True, padx=12, pady=(0, 6))

        self.input_pane = tk.PanedWindow(
            self.main_pane, orient=tk.HORIZONTAL, sashwidth=6, sashrelief=tk.FLAT, bd=0
        )
        self.main_pane.add(self.input_pane, minsize=220)

        self.pane_old_tr, self.text_old_tr, self.lbl_old_tr = self._make_input_panel(
            self.input_pane, "1. Старый перевод (ru.json)"
        )
        self.pane_new_orig, self.text_new_orig, self.lbl_new_orig = self._make_input_panel(
            self.input_pane, "2. Новый оригинал (default.json)"
        )
        self.pane_old_orig, self.text_old_orig, self.lbl_old_orig = self._make_input_panel(
            self.input_pane, "3. Старый оригинал (опц., 3-way)"
        )

        self.input_pane.add(self.pane_old_tr, minsize=240)
        self.input_pane.add(self.pane_new_orig, minsize=240)

        self.bottom_container = tk.Frame(self.main_pane)
        self.main_pane.add(self.bottom_container, minsize=260)

        # Action bar
        self.action_bar = tk.Frame(self.bottom_container)
        self.action_bar.pack(fill=tk.X, pady=(6, 6))

        self.btn_analyze = tk.Button(
            self.action_bar,
            text="▶  Анализировать  (Ctrl+Enter)",
            font=("Segoe UI", 10, "bold"),
            relief=tk.FLAT,
            padx=14,
            pady=7,
            cursor="hand2",
            command=self.run_analysis,
        )
        self.btn_analyze.pack(side=tk.LEFT)

        self.btn_copy = tk.Button(
            self.action_bar,
            text="📋 Копировать",
            font=("Segoe UI", 9),
            relief=tk.FLAT,
            padx=10,
            pady=6,
            command=self.copy_active_tab,
        )
        self.btn_copy.pack(side=tk.LEFT, padx=(8, 0))

        self.btn_save = tk.Button(
            self.action_bar,
            text="💾 В .json",
            font=("Segoe UI", 9),
            relief=tk.FLAT,
            padx=10,
            pady=6,
            command=self.save_active_tab,
        )
        self.btn_save.pack(side=tk.LEFT, padx=(5, 0))

        self.btn_copy_prompt_new = tk.Button(
            self.action_bar,
            text="✨ Новые + Промпт ИИ",
            font=("Segoe UI", 9),
            relief=tk.FLAT,
            padx=10,
            pady=6,
            command=self.copy_new_with_prompt,
        )
        self.btn_copy_prompt_new.pack(side=tk.LEFT, padx=(8, 0))

        self.btn_copy_prompt_qa = tk.Button(
            self.action_bar,
            text="🔧 QA + Промпт ИИ",
            font=("Segoe UI", 9),
            relief=tk.FLAT,
            padx=10,
            pady=6,
            command=self.copy_qa_with_prompt,
        )
        self.btn_copy_prompt_qa.pack(side=tk.LEFT, padx=(5, 0))

        # Search box + clear button
        self.search_frame = tk.Frame(self.action_bar)
        self.search_frame.pack(side=tk.RIGHT)
        self.lbl_search = tk.Label(self.search_frame, text="Фильтр:", font=("Segoe UI", 9))
        self.lbl_search.pack(side=tk.LEFT, padx=(0, 4))
        self.entry_search = tk.Entry(
            self.search_frame, textvariable=self.search_var, width=24, font=("Segoe UI", 9), relief=tk.FLAT
        )
        self.entry_search.pack(side=tk.LEFT, ipady=3)
        self.btn_clear_search = tk.Button(
            self.search_frame,
            text="✕",
            font=("Segoe UI", 8),
            relief=tk.FLAT,
            padx=6,
            pady=2,
            command=lambda: self.search_var.set(""),
        )
        self.btn_clear_search.pack(side=tk.LEFT, padx=(3, 0))
        self.search_var.trace_add("write", lambda *_: self._render_current_results())

        # Notebook tabs
        self.notebook = ttk.Notebook(self.bottom_container)
        self.notebook.pack(fill=tk.BOTH, expand=True)

        self.tab_new = tk.Frame(self.notebook)
        self.tab_changed = tk.Frame(self.notebook)
        self.tab_removed = tk.Frame(self.notebook)
        self.tab_merge = tk.Frame(self.notebook)
        self.tab_qa = tk.Frame(self.notebook)

        self.notebook.add(self.tab_new, text="Новые строки (0)")
        self.notebook.add(self.tab_changed, text="Изменённые / Непереведённые (0)")
        self.notebook.add(self.tab_removed, text="Удалённые (0)")
        self.notebook.add(self.tab_merge, text="Собранный ru.json (Merge)")
        self.notebook.add(self.tab_qa, text="Проверка токенов QA (0)")

        self.out_new = self._make_output_editor(self.tab_new)
        self.out_changed = self._make_output_editor(self.tab_changed)
        self.out_removed = self._make_output_editor(self.tab_removed)
        self.out_qa = self._make_output_editor(self.tab_qa)

        # Merge tab
        self.merge_pane = tk.PanedWindow(
            self.tab_merge, orient=tk.HORIZONTAL, sashwidth=6, sashrelief=tk.FLAT, bd=0
        )
        self.merge_pane.pack(fill=tk.BOTH, expand=True)

        self.merge_left = tk.Frame(self.merge_pane)
        self.merge_right = tk.Frame(self.merge_pane)
        self.merge_pane.add(self.merge_left, minsize=220)
        self.merge_pane.add(self.merge_right, minsize=340)

        ml_bar = tk.Frame(self.merge_left)
        ml_bar.pack(fill=tk.X, padx=4, pady=4)
        self.lbl_patch = tk.Label(
            ml_bar, text="Патч: переведённые новые строки (опц.)", font=("Segoe UI", 9, "bold")
        )
        self.lbl_patch.pack(side=tk.LEFT)
        self.btn_load_patch = tk.Button(
            ml_bar,
            text="Загрузить",
            font=("Segoe UI", 8),
            relief=tk.FLAT,
            padx=8,
            command=lambda: self._load_into(self.text_patch, self.lbl_patch, "Патч"),
        )
        self.btn_load_patch.pack(side=tk.RIGHT)
        self.btn_apply_patch = tk.Button(
            ml_bar,
            text="Влить ➔",
            font=("Segoe UI", 8, "bold"),
            relief=tk.FLAT,
            padx=8,
            command=self.run_analysis,
        )
        self.btn_apply_patch.pack(side=tk.RIGHT, padx=(0, 4))

        self.text_patch = scrolledtext.ScrolledText(
            self.merge_left, font=("Consolas", 10), wrap=tk.NONE, undo=True, relief=tk.FLAT, bd=1
        )
        self.text_patch.pack(fill=tk.BOTH, expand=True, padx=4, pady=(0, 4))

        mr_bar = tk.Frame(self.merge_right)
        mr_bar.pack(fill=tk.X, padx=4, pady=4)
        self.lbl_merged = tk.Label(
            mr_bar, text="Итоговый ru.json (порядок из нового default.json)", font=("Segoe UI", 9, "bold")
        )
        self.lbl_merged.pack(side=tk.LEFT)
        self.out_merge = scrolledtext.ScrolledText(
            self.merge_right, font=("Consolas", 10), wrap=tk.NONE, relief=tk.FLAT, bd=1
        )
        self.out_merge.pack(fill=tk.BOTH, expand=True, padx=4, pady=(0, 4))

        # Status bar
        self.status_bar = tk.Frame(self.root)
        self.status_bar.pack(fill=tk.X, padx=12, pady=(0, 8))
        self.status_lbl = tk.Label(
            self.status_bar,
            text="Готов. Загрузите старый ru.json и новый default.json (или вставьте текст) и нажмите «Анализировать».",
            font=("Segoe UI", 9),
            anchor=tk.W,
        )
        self.status_lbl.pack(fill=tk.X)

        self._all_editors = [
            self.text_old_tr,
            self.text_new_orig,
            self.text_old_orig,
            self.text_patch,
            self.out_new,
            self.out_changed,
            self.out_removed,
            self.out_merge,
            self.out_qa,
        ]
        self._secondary_buttons = [
            self.btn_theme,
            self.btn_swap,
            self.btn_copy,
            self.btn_save,
            self.btn_copy_prompt_new,
            self.btn_copy_prompt_qa,
            self.btn_clear_search,
            self.btn_load_patch,
            self.btn_apply_patch,
        ]
        self._attach_context_menus()
        self._attach_tooltips()

    def _attach_tooltips(self) -> None:
        Tooltip(
            self.chk_3way,
            "3-way diff: открывает 3-е поле для СТАРОГО default.json (от прошлой версии мода).\n"
            "Помогает найти ключи, где автор мода переписал английский текст, не меняя название ключа.",
        )
        Tooltip(
            self.chk_full_json,
            "Если включено — результат сразу оформляется как валидный JSON { ... }.\n"
            "Если выключено — только строки \"ключ\": \"значение\", для ручной вставки внутрь файла.",
        )
        Tooltip(
            self.chk_keep_removed,
            "Во вкладке «Собранный ru.json (Merge)»: сохранять в конце файла старые ключи,\n"
            "которых уже нет в новом default.json (обычно лучше оставить выключенным).",
        )
        Tooltip(
            self.btn_swap,
            "Поменять местами содержимое 1-го и 2-го поля (если случайно загрузил файлы не туда).",
        )
        Tooltip(
            self.btn_apply_patch,
            "Влить переведённые новые строки из поля «Патч» прямо в итоговый ru.json справа\n"
            "и сразу проверить их токены во вкладке QA.",
        )
        Tooltip(
            self.btn_copy_prompt_new,
            "Копирует в буфер обмена все новые строки (валидный JSON) + промпт для ИИ\n"
            "с точными правилами токенов Stardew Valley. Ответ ИИ можно сразу вставить в «Патч».",
        )
        Tooltip(
            self.btn_copy_prompt_qa,
            "Копирует найденные QA-проблемы (оригинал + перевод + ошибка) + промпт для ИИ,\n"
            "чтобы ИИ проверил, где реальный баг, а где осознанное решение переводчика, и дал патч.",
        )

    def _make_input_panel(
        self, parent: tk.Widget, title: str
    ) -> tuple[tk.Frame, scrolledtext.ScrolledText, tk.Label]:
        frame = tk.Frame(parent)
        bar = tk.Frame(frame)
        bar.pack(fill=tk.X, padx=4, pady=(2, 4))

        lbl = tk.Label(bar, text=title, font=("Segoe UI", 9, "bold"), anchor=tk.W)
        lbl.pack(side=tk.LEFT, fill=tk.X, expand=True)

        editor = scrolledtext.ScrolledText(
            frame, height=12, font=("Consolas", 10), wrap=tk.NONE, undo=True, relief=tk.FLAT, bd=1
        )
        editor.pack(fill=tk.BOTH, expand=True, padx=4, pady=(0, 4))

        btn_clr = tk.Button(
            bar,
            text="✕",
            font=("Segoe UI", 8),
            relief=tk.FLAT,
            padx=6,
            command=lambda e=editor, l=lbl, t=title: (e.delete("1.0", tk.END), l.config(text=t)),
        )
        btn_clr.pack(side=tk.RIGHT)

        btn_load = tk.Button(
            bar,
            text="📂 Загрузить",
            font=("Segoe UI", 8),
            relief=tk.FLAT,
            padx=8,
            command=lambda e=editor, l=lbl, t=title: self._load_into(e, l, t),
        )
        btn_load.pack(side=tk.RIGHT, padx=(0, 4))

        if not hasattr(self, "_panel_buttons"):
            self._panel_buttons: list[tk.Button] = []
        self._panel_buttons.extend([btn_load, btn_clr])
        return frame, editor, lbl

    def _make_output_editor(self, parent: tk.Widget) -> scrolledtext.ScrolledText:
        editor = scrolledtext.ScrolledText(
            parent, font=("Consolas", 10), wrap=tk.NONE, relief=tk.FLAT, bd=1
        )
        editor.pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        return editor

    # --- Context menu & Russian layout hotkeys ---

    def _attach_context_menus(self) -> None:
        menu = tk.Menu(self.root, tearoff=0)
        menu.add_command(label="Вырезать", command=lambda: self._emit_to_focused("<<Cut>>"))
        menu.add_command(label="Копировать", command=lambda: self._emit_to_focused("<<Copy>>"))
        menu.add_command(label="Вставить", command=lambda: self._emit_to_focused("<<Paste>>"))
        menu.add_separator()
        menu.add_command(label="Выделить всё", command=self._select_all_focused)
        self._ctx_menu = menu

        def _popup(event: tk.Event) -> None:
            event.widget.focus_set()
            try:
                self._ctx_menu.tk_popup(event.x_root, event.y_root)
            finally:
                self._ctx_menu.grab_release()

        for w in self._all_editors + [self.entry_search]:
            w.bind("<Button-3>", _popup)

    def _emit_to_focused(self, virtual_event: str) -> None:
        w = self.root.focus_get()
        if w is not None:
            w.event_generate(virtual_event)

    def _select_all_focused(self) -> None:
        w = self.root.focus_get()
        if isinstance(w, tk.Text):
            w.tag_add(tk.SEL, "1.0", "end-1c")
            w.mark_set(tk.INSERT, "1.0")
        elif isinstance(w, tk.Entry):
            w.select_range(0, tk.END)

    def _on_ctrl_keypress(self, event: tk.Event) -> str | None:
        """Ensure Ctrl+C/V/X/A/Z/S work identically on Russian and English layouts on Windows."""
        if not (event.state & 0x4):  # Control modifier
            return None
        # Only intercept when keysym is non-ASCII (e.g. Cyrillic) so English doesn't double-fire
        if event.keysym.isascii() and len(event.keysym) == 1:
            return None
        kc = event.keycode
        if kc == 67:  # C
            self._emit_to_focused("<<Copy>>")
            return "break"
        if kc == 86:  # V
            self._emit_to_focused("<<Paste>>")
            return "break"
        if kc == 88:  # X
            self._emit_to_focused("<<Cut>>")
            return "break"
        if kc == 65:  # A
            self._select_all_focused()
            return "break"
        if kc == 90:  # Z
            self._emit_to_focused("<<Undo>>")
            return "break"
        if kc == 83:  # S
            self.save_active_tab()
            return "break"
        return None

    # --- Theme & shortcuts ---

    def _apply_theme(self) -> None:
        t = THEMES[self.theme_name]
        self.root.configure(bg=t["bg"])

        self.style.configure("TNotebook", background=t["bg"], borderwidth=0)
        self.style.configure(
            "TNotebook.Tab",
            background=t["panel"],
            foreground=t["muted"],
            padding=(12, 6),
            font=("Segoe UI", 9, "bold"),
        )
        self.style.map(
            "TNotebook.Tab",
            background=[("selected", t["btn_bg"])],
            foreground=[("selected", t["btn_fg"])],
        )

        def _walk(widget: tk.Widget) -> None:
            cls = widget.winfo_class()
            if cls in ("Frame", "Panedwindow"):
                widget.configure(bg=t["bg"])
            elif cls == "Label":
                widget.configure(bg=t["bg"], fg=t["editor_fg"])
            elif cls == "Checkbutton":
                widget.configure(
                    bg=t["bg"],
                    fg=t["editor_fg"],
                    activebackground=t["bg"],
                    activeforeground=t["editor_fg"],
                    selectcolor=t["panel"],
                )
            for child in widget.winfo_children():
                _walk(child)

        _walk(self.root)

        self.status_lbl.configure(fg=t["muted"])
        self.entry_search.configure(
            bg=t["editor_bg"],
            fg=t["editor_fg"],
            insertbackground=t["editor_fg"],
            highlightthickness=1,
            highlightbackground=t["border"],
            highlightcolor=t["accent"],
        )

        for ed in self._all_editors:
            ed.configure(
                bg=t["editor_bg"],
                fg=t["editor_fg"],
                insertbackground=t["editor_fg"],
                selectbackground=t["select_bg"],
                highlightthickness=1,
                highlightbackground=t["border"],
                highlightcolor=t["accent"],
            )

        self.btn_analyze.configure(
            bg=t["accent"],
            fg="#ffffff",
            activebackground=t["accent_hover"],
            activeforeground="#ffffff",
        )
        for btn in self._secondary_buttons + getattr(self, "_panel_buttons", []):
            btn.configure(
                bg=t["btn_bg"],
                fg=t["btn_fg"],
                activebackground=t["border"],
                activeforeground=t["btn_fg"],
            )

        self.btn_theme.configure(text="☀ Светлая" if self.theme_name == "dark" else "🌙 Тёмная")

    def _toggle_theme(self) -> None:
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self._apply_theme()

    def _bind_shortcuts(self) -> None:
        self.root.bind("<Control-Return>", lambda _e: self.run_analysis())
        self.root.bind("<Control-s>", lambda _e: self.save_active_tab())
        self.root.bind_all("<Control-KeyPress>", self._on_ctrl_keypress)

    def _toggle_3way_pane(self) -> None:
        # PanedWindow.panes() returns Tcl_Obj items, so compare via str()!
        pane_ids = {str(p) for p in self.input_pane.panes()}
        target = str(self.pane_old_orig)
        if self.show_3way_var.get():
            if target not in pane_ids:
                self.input_pane.add(self.pane_old_orig, minsize=220)
        else:
            if target in pane_ids:
                self.input_pane.forget(self.pane_old_orig)
            # Clear 3rd pane effect if user had already run analysis
            if self.last_result is not None:
                self.run_analysis()

    def _swap_inputs(self) -> None:
        a = self.text_old_tr.get("1.0", "end-1c")
        b = self.text_new_orig.get("1.0", "end-1c")
        if not a.strip() and not b.strip():
            self.status_lbl.config(text="Нечего менять местами — оба верхних поля пустые.")
            return
        self.text_old_tr.delete("1.0", tk.END)
        self.text_old_tr.insert("1.0", b)
        self.text_new_orig.delete("1.0", tk.END)
        self.text_new_orig.insert("1.0", a)

        # Also swap loaded file suffixes in the two headers so filenames match their new panels
        def _split_suffix(lbl_text: str) -> tuple[str, str]:
            if " — " in lbl_text:
                head, tail = lbl_text.split(" — ", 1)
                return head, " — " + tail
            return lbl_text, ""

        h1, s1 = _split_suffix(self.lbl_old_tr.cget("text"))
        h2, s2 = _split_suffix(self.lbl_new_orig.cget("text"))
        self.lbl_old_tr.config(text=h1 + s2)
        self.lbl_new_orig.config(text=h2 + s1)

        self.status_lbl.config(text="Поля 1 и 2 поменяны местами.")
        if self.last_result is not None and b.strip() and a.strip():
            self.run_analysis()

    # --- File I/O ---

    def _load_into(self, widget: scrolledtext.ScrolledText, label: tk.Label, base_title: str) -> None:
        path = filedialog.askopenfilename(
            filetypes=[("SMAPI i18n JSON", "*.json *.jsonc *.txt"), ("Все файлы", "*.*")]
        )
        if not path:
            return
        try:
            content, enc = read_text_smart(path)
            widget.delete("1.0", tk.END)
            widget.insert("1.0", content)
            fname = os.path.basename(path)
            label.config(text=f"{base_title} — {fname} [{enc}]")
            self.status_lbl.config(text=f"Загружен {fname} ({len(content):,} симв., {enc}).")
        except EmptyFileError as exc:
            self.status_lbl.config(text=f"Файл пуст (0 байт): {os.path.basename(path)}")
            messagebox.showwarning("Пустой файл", str(exc))
        except (OSError, ValueError, tk.TclError) as exc:
            messagebox.showerror("Ошибка чтения", f"Не удалось открыть файл:\n{exc}")

    def _active_tab_info(self) -> tuple[int, scrolledtext.ScrolledText, str]:
        idx = self.notebook.index(self.notebook.select())
        mapping = [
            (0, self.out_new, "new_strings.json"),
            (1, self.out_changed, "changed_strings.json"),
            (2, self.out_removed, "removed_strings.json"),
            (3, self.out_merge, "ru.json"),
            (4, self.out_qa, "qa_report.txt"),
        ]
        return mapping[idx]

    def _get_unfiltered_tab_content(self, idx: int) -> str | None:
        if self.last_result is None:
            return None
        full_json = self.full_json_var.get()
        if idx == 0:
            return format_dict_output(self.last_result.new_keys, full_json=full_json)
        if idx == 2:
            return format_dict_output(self.last_result.removed_keys, full_json=full_json)
        if idx == 3:
            return format_dict_output(self.last_result.merged, full_json=full_json)
        return None

    def copy_active_tab(self) -> None:
        _, widget, _ = self._active_tab_info()
        content = widget.get("1.0", "end-1c")
        if not content.strip():
            self.status_lbl.config(text="Нечего копировать — текущая вкладка пуста.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(content)
        self.status_lbl.config(text=f"Скопировано в буфер обмена ({len(content):,} симв.).")

    def copy_new_with_prompt(self) -> None:
        if self.last_result is None:
            messagebox.showinfo("Нет анализа", "Сначала нажмите «Анализировать».")
            return

        target_dict = self.last_result.new_keys
        kind_label = "новых строк"
        if not target_dict and self.last_result.untranslated:
            if messagebox.askyesno(
                "Новых строк нет",
                f"Новых ключей нет, но найдено {len(self.last_result.untranslated)} "
                "непереведённых строк (совпадающих с оригиналом).\n\n"
                "Скопировать их с промптом для ИИ?",
            ):
                target_dict = self.last_result.untranslated
                kind_label = "непереведённых строк"

        if not target_dict:
            messagebox.showinfo("Пусто", "Новых строк для перевода не найдено.")
            return

        bundle = build_translate_prompt_bundle(target_dict)
        self.root.clipboard_clear()
        self.root.clipboard_append(bundle)
        self.status_lbl.config(
            text=f"Скопировано {len(target_dict)} {kind_label} + промпт Stardew Valley ({len(bundle):,} симв.)."
        )
        messagebox.showinfo(
            "Скопировано в буфер",
            f"Скопировано {len(target_dict)} {kind_label} + готовый промпт для ИИ!\n\n"
            "1. Вставьте в чат с ИИ (Ctrl+V).\n"
            "2. Ответный JSON вставьте во вкладку «Собранный ru.json (Merge)» → поле «Патч» → «Влить ➔».",
        )

    def copy_qa_with_prompt(self) -> None:
        if self.last_result is None:
            messagebox.showinfo("Нет анализа", "Сначала нажмите «Анализировать».")
            return
        if not self.last_result.qa_issues:
            messagebox.showinfo("QA чист", "Замечаний QA не найдено — проверять через ИИ нечего!")
            return

        bundle = build_qa_audit_prompt_bundle(self.last_result)
        self.root.clipboard_clear()
        self.root.clipboard_append(bundle)
        self.status_lbl.config(
            text=f"Скопирован аудит QA ({len(self.last_result.qa_issues)} замеч.) + промпт ({len(bundle):,} симв.)."
        )
        messagebox.showinfo(
            "QA + Промпт скопированы",
            f"Замечаний QA: {len(self.last_result.qa_issues)} шт.\n"
            "Оригиналы, переводы, ошибки и промпт скопированы в буфер!\n\n"
            "ИИ покажет, где реальный баг, а где осознанная правка, и выдаст JSON-патч.",
        )

    def save_active_tab(self) -> None:
        idx, widget, default_name = self._active_tab_info()
        content = widget.get("1.0", "end-1c")

        # Guard against accidentally saving a filtered subset of Merge / New / Removed
        active_filter = self.search_var.get().strip()
        if active_filter and idx in (0, 2, 3) and self.last_result is not None:
            choice = messagebox.askyesnocancel(
                "Активен фильтр поиска",
                f"Сейчас включён фильтр «{active_filter}».\n\n"
                "Сохранить ВСЕ строки целиком (рекомендуется)?\n"
                "• Да — сохранить все строки (без фильтра)\n"
                "• Нет — сохранить только отфильтрованные строки\n"
                "• Отмена — не сохранять",
            )
            if choice is None:
                return
            if choice is True:
                full_content = self._get_unfiltered_tab_content(idx)
                if full_content is not None:
                    content = full_content

        if not content.strip():
            messagebox.showinfo("Пусто", "В текущей вкладке нечего сохранять.")
            return
        ext = ".txt" if default_name.endswith(".txt") else ".json"
        path = filedialog.asksaveasfilename(
            defaultextension=ext,
            initialfile=default_name,
            filetypes=[("JSON (UTF-8)", "*.json"), ("Текст", "*.txt"), ("Все файлы", "*.*")],
        )
        if not path:
            return
        try:
            # SMAPI prefers UTF-8 without BOM
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(content)
                if not content.endswith("\n"):
                    f.write("\n")
            self.status_lbl.config(text=f"Сохранено: {path}")
        except (OSError, ValueError, tk.TclError) as exc:
            messagebox.showerror("Ошибка сохранения", f"Не удалось сохранить файл:\n{exc}")

    # --- Analysis & rendering ---

    def run_analysis(self) -> None:
        raw_old_tr = self.text_old_tr.get("1.0", "end-1c")
        raw_new_orig = self.text_new_orig.get("1.0", "end-1c")
        raw_old_orig = self.text_old_orig.get("1.0", "end-1c") if self.show_3way_var.get() else ""
        raw_patch = self.text_patch.get("1.0", "end-1c")

        if not raw_new_orig.strip():
            messagebox.showwarning("Нет данных", "Загрузите или вставьте НОВЫЙ файл (default.json).")
            return

        res = analyze_i18n(
            raw_old_tr=raw_old_tr,
            raw_new_orig=raw_new_orig,
            raw_old_orig=raw_old_orig,
            raw_new_tr_patch=raw_patch,
            keep_removed_in_merge=self.keep_removed_var.get(),
        )
        self.last_result = res

        if not res.new_orig.data:
            messagebox.showwarning(
                "Ключи не найдены",
                "В поле «Новый оригинал» не найдено ни одной пары \"ключ\": \"значение\".",
            )
            return

        self._render_current_results()

        modes = f"старый: {res.old_tr.mode}, новый: {res.new_orig.mode}"
        err_cnt = sum(1 for i in res.qa_issues if i.kind == "error")
        warn_cnt = sum(1 for i in res.qa_issues if i.kind == "warn")
        self.status_lbl.config(
            text=(
                f"Готово ({modes}) · Старых: {len(res.old_tr.data)} · Новых всего: {len(res.new_orig.data)} "
                f"· Добавить: {len(res.new_keys)} · Изменено (3-way): {len(res.changed_orig)} "
                f"· Не переведено: {len(res.untranslated)} · Удалено: {len(res.removed_keys)} "
                f"· QA: {err_cnt} ош., {warn_cnt} пред."
            )
        )

    def _filter_dict(self, data: dict[str, str], query: str) -> dict[str, str]:
        if not query:
            return data
        q = query.lower()
        return {k: v for k, v in data.items() if q in k.lower() or q in v.lower()}

    def _set_editor_text(self, ed: scrolledtext.ScrolledText, text: str) -> None:
        ed.delete("1.0", tk.END)
        ed.insert("1.0", text)

    def _render_current_results(self) -> None:
        res = self.last_result
        if res is None:
            return

        q = self.search_var.get().strip()
        full_json = self.full_json_var.get()

        # 1. New keys
        f_new = self._filter_dict(res.new_keys, q)
        self._set_editor_text(self.out_new, format_dict_output(f_new, full_json=full_json))
        self.notebook.tab(self.tab_new, text=f"Новые строки ({len(res.new_keys)})")

        # 2. Changed (3-way) + Untranslated
        changed_count = len(res.changed_orig) + len(res.untranslated)
        self.notebook.tab(self.tab_changed, text=f"Изменённые / Непереведённые ({changed_count})")
        changed_lines: list[str] = []
        if res.changed_orig:
            changed_lines.append("=== ИЗМЕНЕНЫ В ОРИГИНАЛЕ (3-way diff) ===")
            for k, (old_o, new_o, cur_t) in res.changed_orig.items():
                if q and q.lower() not in f"{k} {old_o} {new_o} {cur_t}".lower():
                    continue
                changed_lines.append(f'"{k}":')
                changed_lines.append(f"  [БЫЛО EN]: {old_o}")
                changed_lines.append(f"  [СТАЛО EN]: {new_o}")
                changed_lines.append(f"  [ТЕКУЩ RU]: {cur_t}\n")
        f_untr = self._filter_dict(res.untranslated, q)
        if f_untr:
            if changed_lines:
                changed_lines.append("")
            changed_lines.append("=== СОВПАДАЮТ С ОРИГИНАЛОМ (вероятно, не переведены) ===")
            changed_lines.append(format_dict_output(f_untr, full_json=full_json))
        if not changed_lines:
            changed_lines.append("Изменённых или непереведённых строк не найдено.")
        self._set_editor_text(self.out_changed, "\n".join(changed_lines))

        # 3. Removed keys
        f_rem = self._filter_dict(res.removed_keys, q)
        self._set_editor_text(self.out_removed, format_dict_output(f_rem, full_json=full_json))
        self.notebook.tab(self.tab_removed, text=f"Удалённые ({len(res.removed_keys)})")

        # 4. Merged ru.json
        f_merged = self._filter_dict(res.merged, q)
        self._set_editor_text(self.out_merge, format_dict_output(f_merged, full_json=full_json))

        # 5. QA Report
        self.notebook.tab(self.tab_qa, text=f"Проверка токенов QA ({len(res.qa_issues)})")
        qa_lines: list[str] = []
        if res.old_tr.mode == "bulldozer":
            qa_lines.append(f"[INFO] Старый перевод разобран в режиме Bulldozer v2: {res.old_tr.error_note}")
        if res.new_orig.mode == "bulldozer":
            qa_lines.append(f"[INFO] Новый default.json разобран в режиме Bulldozer v2: {res.new_orig.error_note}")
        if qa_lines:
            qa_lines.append("")

        if not res.qa_issues:
            qa_lines.append("Отлично! Проблем с токенами Stardew Valley / SMAPI ({{...}}, $h, #, %, дубликаты) не найдено.")
        else:
            for issue in res.qa_issues:
                if q and q.lower() not in f"{issue.key} {issue.message}".lower():
                    continue
                tag = "ОШИБКА" if issue.kind == "error" else "ПРЕДУПР"
                qa_lines.append(f"[{tag}] {issue.key}: {issue.message}")
        self._set_editor_text(self.out_qa, "\n".join(qa_lines))


def _application_dir() -> str:
    """Directory next to the script (or the EXE) where a local .env is looked up."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def read_log_level() -> int:
    """Resolve LOG_LEVEL from the environment or a local .env, falling back to WARNING."""
    raw_value = os.environ.get("LOG_LEVEL", "")
    if not raw_value:
        env_path = os.path.join(_application_dir(), ".env")
        try:
            with open(env_path, "r", encoding="utf-8-sig") as env_file:
                for line in env_file:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    if key.strip() == "LOG_LEVEL":
                        raw_value = value.strip().strip("'\"")
                        break
        except (OSError, UnicodeError) as exc:
            logger.debug("Could not read .env: %s", exc)

    level_name = (raw_value or "WARNING").strip().upper()
    level = getattr(logging, level_name, None)
    if not isinstance(level, int):
        logger.warning("Unknown LOG_LEVEL=%r, falling back to WARNING", raw_value)
        return logging.WARNING
    return level


def configure_logging() -> None:
    """Initialize stdlib logging according to LOG_LEVEL (environment or .env)."""
    level = read_log_level()
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logger.debug("Logging configured, level=%s", logging.getLevelName(level))


def main() -> None:
    configure_logging()
    enable_windows_dpi_awareness()
    root = tk.Tk()
    StardewI18nApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
