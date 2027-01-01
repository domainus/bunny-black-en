#!/usr/bin/env python3
"""Validate all Bunny Black translation JSON files and report coverage."""

from __future__ import annotations

import argparse
import json
import re
import sys
import textwrap
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
TRANSLATIONS_DIR = REPO_ROOT / "translations"

JP_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff\uff01-\uff5e]")
FMT_RE = re.compile(r"%[-+0 #]*\d*(?:\.\d+)?[diuxXfsSc]")
TAG_RE = re.compile(r"\[[a-zA-Z0-9_+-]+\]")

MAX_LINE_CHARS = 46
MAX_BOX_LINES = 4


def wrap_textbox(text: str, width: int = MAX_LINE_CHARS) -> list[str]:
    """Word-wrap an English textbox into lines (respecting explicit \\n breaks)."""
    lines: list[str] = []
    for para in text.replace("\r\n", "\n").split("\n"):
        para = para.strip()
        if not para:
            lines.append("")
            continue
        wrapped = textwrap.wrap(para, width=width, break_long_words=False, break_on_hyphens=False)
        lines.extend(wrapped or [""])
    return lines


def validate_all(strict: bool = False, max_line_chars: int = MAX_LINE_CHARS) -> int:
    errors: list[str] = []
    warnings: list[str] = []

    # 1. Glossary
    gloss_path = TRANSLATIONS_DIR / "glossary.json"
    if not gloss_path.exists():
        print("ERROR: translations/glossary.json missing. Run scripts/extract.py first.")
        return 1
    gloss = json.loads(gloss_path.read_text(encoding="utf-8"))
    spk_total = len(gloss.get("speakers", {}))
    spk_done = sum(1 for v in gloss.get("speakers", {}).values() if v.strip())
    for k, v in gloss.get("speakers", {}).items():
        if v.strip():
            if JP_RE.search(v):
                errors.append(f"glossary.speakers[{k!r}] has JP: {v!r}")
            if len(v) > 255:
                errors.append(f"glossary.speakers[{k!r}] exceeds 255 chars")

    # 2. EXE strings
    exe_path = TRANSLATIONS_DIR / "exe_strings.json"
    exe_total = exe_done = 0
    if exe_path.exists():
        doc = json.loads(exe_path.read_text(encoding="utf-8"))
        for e in doc.get("entries", []):
            exe_total += 1
            en = (e.get("en") or "").strip()
            if not en:
                continue
            exe_done += 1
            jp = e["jp"]
            va = e["va"]
            if JP_RE.search(en):
                errors.append(f"exe_strings {va}: leftover JP in {en!r}")
            jp_fmts = FMT_RE.findall(jp)
            en_fmts = FMT_RE.findall(en)
            if jp_fmts != en_fmts:
                errors.append(f"exe_strings {va}: format mismatch jp={jp_fmts} en={en_fmts} ({en!r})")
            jp_tags = [t for t in TAG_RE.findall(jp) if t != "[u]"]
            en_tags = [t for t in TAG_RE.findall(en) if t != "[u]"]
            if jp_tags != en_tags:
                errors.append(f"exe_strings {va}: tag mismatch jp={jp_tags} en={en_tags} ({en!r})")

    # 2b. Ags4.dll strings
    ags_path = TRANSLATIONS_DIR / "ags_strings.json"
    ags_total = ags_done = 0
    if ags_path.exists():
        doc = json.loads(ags_path.read_text(encoding="utf-8"))
        for e in doc.get("rdata_entries", []):
            ags_total += 1
            en = (e.get("en") or "").strip()
            if not en:
                continue
            ags_done += 1
            if JP_RE.search(en):
                errors.append(f"ags_strings {e['va']}: leftover JP in {en!r}")
            jp_fmts = FMT_RE.findall(e["jp"])
            en_fmts = FMT_RE.findall(en)
            if jp_fmts != en_fmts:
                errors.append(f"ags_strings {e['va']}: format mismatch jp={jp_fmts} en={en_fmts}")
        dlg = doc.get("dialog_103", {})
        for k, v in dlg.get("controls", {}).items():
            ags_total += 1
            if v.strip():
                ags_done += 1
                if JP_RE.search(v):
                    errors.append(f"ags_strings dialog_103[{k!r}]: leftover JP in {v!r}")

    # 3. RPG Tables
    tbl_stats: list[tuple[str, int, int]] = []
    tbl_dir = TRANSLATIONS_DIR / "tables"
    for p in sorted(tbl_dir.glob("*.json")):
        doc = json.loads(p.read_text(encoding="utf-8"))
        tot = done = 0
        tname = doc["table"]
        for e in doc.get("entries", []):
            tot += 1
            en = (e.get("en") or "").strip()
            if not en:
                continue
            done += 1
            eid = e["id"]
            jp = e["jp"]
            if JP_RE.search(en):
                errors.append(f"table {tname} {eid}: leftover JP in {en!r}")
            if tname == "tone":
                if jp.count("#") != en.count("#"):
                    errors.append(f"table tone {eid}: '#' mismatch jp={jp!r} en={en!r}")
        tbl_stats.append((tname, done, tot))

    # 4. Scripts
    sc_dir = TRANSLATIONS_DIR / "scripts"
    group_stats: dict[str, list[int]] = {}
    sc_total = sc_done = 0
    for p in sorted(sc_dir.glob("*.json")):
        doc = json.loads(p.read_text(encoding="utf-8"))
        stem = p.stem
        if stem == "pro":
            grp = "pro (Prologue)"
        elif stem.startswith("ini") or stem == "init":
            grp = "ini* (Intro/Tutorial)"
        elif stem.startswith("ev"):
            grp = "ev* (Main Events)"
        elif stem.startswith("ie"):
            grp = "ie* (Item/Dungeon Events)"
        elif stem.startswith("ys"):
            grp = "ys* (Side Events)"
        elif stem.startswith("mis"):
            grp = "mis* (Mission Events)"
        elif stem in ("end", "mgfend") or stem.startswith("end"):
            grp = "end* (Endings)"
        elif stem.startswith("hh"):
            grp = "hh* (H-Scenes Main)"
        elif stem.startswith("zz"):
            grp = "zz* (H-Scenes Generic)"
        else:
            grp = "other (Popups/Misc)"
        st = group_stats.setdefault(grp, [0, 0])

        for e in doc.get("entries", []):
            sc_total += 1
            st[1] += 1
            en = (e.get("en") or "").strip()
            if not en:
                continue
            sc_done += 1
            st[0] += 1
            eid = e["id"]
            if JP_RE.search(en):
                errors.append(f"script {stem} {eid}: leftover JP in {en!r}")
            if e["op"] == "0x02":
                lines = wrap_textbox(en, width=max_line_chars)
                if len(lines) > MAX_BOX_LINES:
                    warnings.append(f"script {stem} {eid}: wraps to {len(lines)} lines (>{MAX_BOX_LINES}): {en[:70]!r}")
                for l in lines:
                    if len(l) > 255:
                        errors.append(f"script {stem} {eid}: line >255 chars")
            else:
                if len(en) > 255:
                    errors.append(f"script {stem} {eid} ({e['op']}): exceeds 255 chars ({len(en)})")

    print("=== Bunny Black Translation Status ===")
    print(f"  Glossary speakers: {spk_done:5d} / {spk_total:5d}")
    print(f"  EXE UI strings:    {exe_done:5d} / {exe_total:5d}")
    print(f"  Ags4.dll dialogs:  {ags_done:5d} / {ags_total:5d}")
    tbl_done_sum = sum(d for _, d, _ in tbl_stats)
    tbl_tot_sum = sum(t for _, _, t in tbl_stats)
    print(f"  RPG tables total:  {tbl_done_sum:5d} / {tbl_tot_sum:5d}")
    for tname, d, t in tbl_stats:
        print(f"    - {tname:12s}   {d:5d} / {t:5d}")
    print(f"  Scripts total:     {sc_done:5d} / {sc_total:5d}")
    for grp, (d, t) in sorted(group_stats.items()):
        print(f"    - {grp:24s} {d:5d} / {t:5d}")

    print(f"\nErrors: {len(errors)}  Warnings: {len(warnings)}")
    for msg in errors[:30]:
        print(f"  [ERR]  {msg}")
    for msg in warnings[:20]:
        print(f"  [WARN] {msg}")

    if errors or (strict and warnings):
        return 1
    return 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--max-line-chars", type=int, default=MAX_LINE_CHARS)
    args = parser.parse_args()
    sys.exit(validate_all(strict=args.strict, max_line_chars=args.max_line_chars))


if __name__ == "__main__":
    main()
