#!/usr/bin/env python3
"""Extract all translatable Bunny Black v1.11 text into translations/:
  - translations/scripts/<boxname>.json  (all 81 .box files: 0x02 textboxes, 0x3c popups, 0x3d prompts, 0x07 choices)
  - translations/tables/<name>.json      (all safe display RPG .obj tables, deduplicated by (col, jp))
  - translations/exe_strings.json        (player-visible UTF-16LE strings in BunnyDRM.exe)
  - translations/glossary.json           (skeleton of speakers, dungeons, & RPG terms — preserves existing translations)

Re-running extract.py preserves any existing `en` translations already present in translations/.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aoi_codec as ac

REPO_ROOT = Path(__file__).resolve().parent.parent
ORIG_BACKUP_DIR = REPO_ROOT / "work" / "orig_backup"
TRANSLATIONS_DIR = REPO_ROOT / "translations"

JP_RE = re.compile(r"[\u3040-\u30ff\u3000-\u303f\u4e00-\u9fff\uff01-\uff5e]")

# Safe display-only RPG .obj table columns (never internal engine enum/lookup IDs!)
# Note: dungeon.obj col[1] is auto-synced into mission/misOld col[9], cmdgate col[14], and .box op=0x98.
#       item.obj col[1] is auto-synced into .box op=0x85.
TABLE_SPECS: dict[str, dict] = {
    "ExHint": {"files": ["ExHint.obj"], "cols": {1: "hint"}},
    "dungeon": {"files": ["dungeon.obj"], "cols": {1: "name", 5: "desc", 6: "note"}},
    "tactics": {"files": ["tactics.obj"], "cols": {1: "name"}},
    "treasure": {"files": ["treasure.obj"], "cols": {2: "chest_name"}},
    "commands": {
        "files": [
            "cmdbtl.obj", "cmddun.obj", "cmdgate.obj", "cmdhome.obj", "cmdshop.obj",
            "dun002a.obj", "dun008a.obj", "dun009a.obj", "mis000.obj", "mis030.obj", "mis040.obj",
        ],
        "cols": {0: "label"},
    },
    "ExEvntA": {"files": ["ExEvntA.obj"], "cols": {0: "title", 5: "note"}},
    "ExEvntB": {"files": ["ExEvntB.obj"], "cols": {0: "title", 5: "note"}},
    "tone": {"files": ["tone.obj"], "cols": {c: f"tone_{c}" for c in range(1, 11)}},
    "mission": {"files": ["mission.obj", "misOld.obj"], "cols": {1: "title", 43: "desc", 44: "comment"}},
    "unit": {"files": ["unit.obj"], "cols": {2: "name", 134: "bio", 135: "trait_desc"}},
    "item": {"files": ["item.obj"], "cols": {1: "name", 102: "unidentified", 105: "broken", 113: "desc", 114: "effect"}},
    "skill": {"files": ["skill.obj"], "cols": {107: "tier1", 114: "tier2", 121: "tier3", 128: "tier4", 163: "usage", 164: "flavor"}},
}

# Debug/internal EXE string patterns to exclude from player-visible exe_strings.json
EXE_DEBUG_RE = re.compile(
    r"^(○|★|▽|△|\u3000|→|idx|不正な|未登録|戦闘中で|逃走率|追加回復|追加ダメージ|複数追加|全体追加|全追加|"
    r"毒ダメージ|呪いダメージ|技リスト|\[%s\]|アイテム入手|敵パーティ|プレイヤー全滅|敵全滅|"
    r"Skill最大数|btlCmd最大数|mission最大数|tactics最大数|マップ作成中|手に入るアイテムが無いジャンル|"
    r"箱%d:|ア%d:| %d\)%s|\[k1s4\]エフェクトテスト|\[k1s4\]サウンドテスト|\[k1s4\]マップテスト|"
    r"\[k1s4\]ＡＧＦテスト|\[k1s4\]イベント単体テスト|\[k1s4\]デバッグ用|\[k1s4\]オートセーブロード|"
    r"#＃|䅟|潁)"
)

# Whitelisted pointer-table UI ranges in BunnyDRM.exe (pure display strings, NOT .obj parser enum tables)
# 0x475d3c..0x475e58 = trap labels '[b+]転移[b-]'..'[b+]爆破[b-]' + intuition phrases 'の[e0c8]思い込み'..'の[c3]能力'
# 0x476d98           = fullscreen driver warning dialog
# 0x4792f8..0x479364 = 12 player rank display titles ('王'..'兵', .rdata table 0x472ed4..0x472f00)
# 0x47b614..0x47b630 = message/backlog auto & skip hover tooltips
# 0x47c2e8..0x47c410 = message window button hover tooltips
EXE_WHITELIST_PTR_TABLES = (
    (0x475D3C, 0x475E58),
    (0x476D98, 0x476D9C),
    (0x4792F8, 0x479364),
    (0x47B614, 0x47B630),
    (0x47C2E8, 0x47C410),
)


def load_existing_map(path: Path, key_field: str = "id") -> dict[str, str]:
    if not path.exists():
        return {}
    doc = json.loads(path.read_text(encoding="utf-8"))
    out: dict[str, str] = {}
    for e in doc.get("entries", []):
        en = e.get("en", "")
        if en:
            out[str(e[key_field])] = en
    return out


def extract_scripts(game_dir: Path, exe_path: Path) -> Counter:
    arg_counts = ac.load_arg_counts(exe_path)
    box_entries = ac.read_vfs(game_dir / "box.vfs")
    out_dir = TRANSLATIONS_DIR / "scripts"
    out_dir.mkdir(parents=True, exist_ok=True)

    speakers = Counter()
    total_entries = 0

    for be in sorted(box_entries, key=lambda e: e.name.lower()):
        stem = Path(be.name).stem
        out_path = out_dir / f"{stem}.json"
        existing = load_existing_map(out_path, "id")

        _, subs = ac.read_aoimy(be.data)
        entries: list[dict] = []

        for sub in subs:
            insns = ac.disassemble_script(sub.data, arg_counts)
            # Collect all 0x92 jump targets in this sub-script
            jump_targets: set[int] = set()
            for insn in insns:
                for a in insn.args:
                    if a.kind == "jump":
                        jump_targets.add(int(a.value))

            cur_speaker = ""
            i = 0
            n = len(insns)
            while i < n:
                insn = insns[i]
                if insn.op == 0x03 and insn.args and insn.args[0].kind == "str":
                    cur_speaker = str(insn.args[0].value)
                    if JP_RE.search(cur_speaker):
                        speakers[cur_speaker] += 1
                    i += 1
                    continue

                if insn.op == 0x02 and insn.args and insn.args[0].kind == "str":
                    # Group strictly consecutive op=0x02 instructions, NEVER crossing a 0x92 jump target
                    start_i = i
                    lines = [str(insn.args[0].value)]
                    i += 1
                    while i < n and insns[i].op == 0x02 and insns[i].orig_addr not in jump_targets:
                        if insns[i].args and insns[i].args[0].kind == "str":
                            lines.append(str(insns[i].args[0].value))
                            i += 1
                        else:
                            break
                    jp_joined = "\n".join(lines)
                    if JP_RE.search(jp_joined):
                        eid = f"{sub.name}:0x{insns[start_i].orig_addr:05x}"
                        entries.append({
                            "id": eid,
                            "sub": sub.name,
                            "addr": insns[start_i].orig_addr,
                            "op": "0x02",
                            "line_count": len(lines),
                            "speaker_jp": cur_speaker,
                            "jp": jp_joined,
                            "en": existing.get(eid, ""),
                        })
                    continue

                if insn.op == 0x3C and insn.args and insn.args[0].kind == "str":
                    val = str(insn.args[0].value)
                    if JP_RE.search(val):
                        eid = f"{sub.name}:0x{insn.orig_addr:05x}"
                        entries.append({
                            "id": eid,
                            "sub": sub.name,
                            "addr": insn.orig_addr,
                            "op": "0x3c",
                            "speaker_jp": "",
                            "jp": val,
                            "en": existing.get(eid, ""),
                        })
                elif insn.op == 0x3D and len(insn.args) >= 2 and insn.args[1].kind == "str":
                    val = str(insn.args[1].value)
                    if JP_RE.search(val):
                        eid = f"{sub.name}:0x{insn.orig_addr:05x}"
                        entries.append({
                            "id": eid,
                            "sub": sub.name,
                            "addr": insn.orig_addr,
                            "op": "0x3d",
                            "speaker_jp": "",
                            "jp": val,
                            "en": existing.get(eid, ""),
                        })
                elif insn.op == 0x07 and len(insn.args) >= 2 and insn.args[1].kind == "str":
                    val = str(insn.args[1].value)
                    if JP_RE.search(val):
                        eid = f"{sub.name}:0x{insn.orig_addr:05x}"
                        entries.append({
                            "id": eid,
                            "sub": sub.name,
                            "addr": insn.orig_addr,
                            "op": "0x07",
                            "speaker_jp": "",
                            "jp": val,
                            "en": existing.get(eid, ""),
                        })
                i += 1

        if entries:
            doc = {
                "box_file": be.name,
                "count": len(entries),
                "entries": entries,
            }
            out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            total_entries += len(entries)

    print(f"Extracted {total_entries} script entries across {len(list(out_dir.glob('*.json')))} .box files ({len(speakers)} unique speakers)")
    return speakers


def extract_tables(game_dir: Path, up110_path: Path) -> list[str]:
    objs = {e.name: ac.read_obj(e.data) for e in ac.read_vfs(game_dir / "obj.vfs")}
    up110 = {e.name: e for e in ac.read_vfs(up110_path)}
    if "misOld.obj" in up110:
        objs["misOld.obj"] = ac.read_obj(up110["misOld.obj"].data)

    out_dir = TRANSLATIONS_DIR / "tables"
    out_dir.mkdir(parents=True, exist_ok=True)

    dungeons: list[str] = []
    total_unique = 0

    for tbl_name, spec in TABLE_SPECS.items():
        out_path = out_dir / f"{tbl_name}.json"
        existing_by_key: dict[tuple[str, str], str] = {}
        if out_path.exists():
            old_doc = json.loads(out_path.read_text(encoding="utf-8"))
            for e in old_doc.get("entries", []):
                if e.get("en"):
                    existing_by_key[(e["field"], e["jp"])] = e["en"]

        seen: dict[tuple[str, str], dict] = {}
        ordered_keys: list[tuple[str, str]] = []

        for fn in spec["files"]:
            tbl = objs[fn]
            for r_idx, row in enumerate(tbl.grid):
                for col_idx, field_name in spec["cols"].items():
                    if col_idx >= tbl.cols:
                        continue
                    val = row[col_idx]
                    if not val or not JP_RE.search(str(val)):
                        continue
                    sval = str(val)
                    if tbl_name == "dungeon" and col_idx == 1 and sval not in dungeons:
                        dungeons.append(sval)
                    # Deduplicate tone across all 10 tone columns by exact JP string
                    dedup_field = "tone" if tbl_name == "tone" else field_name
                    key = (dedup_field, sval)
                    if key not in seen:
                        rec = {
                            "id": f"{tbl_name}:{dedup_field}:{len(ordered_keys):04d}",
                            "field": dedup_field,
                            "cols": sorted({col_idx}),
                            "files": [fn],
                            "count": 1,
                            "jp": sval,
                            "en": existing_by_key.get(key, ""),
                        }
                        # Helpful context (e.g. unit/item/skill internal name or row sample)
                        if tbl_name in ("unit", "item", "skill", "mission") and col_idx != 1 and row[1]:
                            rec["context"] = str(row[1])
                        seen[key] = rec
                        ordered_keys.append(key)
                    else:
                        rec = seen[key]
                        rec["count"] += 1
                        if col_idx not in rec["cols"]:
                            rec["cols"].append(col_idx)
                            rec["cols"].sort()
                        if fn not in rec["files"]:
                            rec["files"].append(fn)

        entries = [seen[k] for k in ordered_keys]
        doc = {
            "table": tbl_name,
            "source_files": spec["files"],
            "cols": {str(k): v for k, v in spec["cols"].items()},
            "count": len(entries),
            "entries": entries,
        }
        out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        total_unique += len(entries)

    print(f"Extracted {total_unique} unique RPG table entries across {len(TABLE_SPECS)} table files")
    return dungeons


def extract_exe_strings(game_dir: Path, exe_path: Path, up110_path: Path) -> None:
    exe = exe_path.read_bytes()
    rro, rrsz, rva = 0x6E200, 0x13C00, 0x46F000
    tro, trsz = 0x400, 0x6DE00
    dro, drsz = 0x81E00, 0x7400
    text_b = exe[tro : tro + trsz]
    rdata_b = exe[rro : rro + rrsz]
    data_b = exe[dro : dro + drsz]
    rdata_ptrs = set(struct.unpack(f"<{len(rdata_b)//4}I", rdata_b[: (len(rdata_b) // 4) * 4]))
    data_ptrs = set(struct.unpack(f"<{len(data_b)//4}I", data_b[: (len(data_b) // 4) * 4]))

    # Build internal .obj values set to ensure we NEVER touch an internal parser enum string
    objs = {e.name: ac.read_obj(e.data) for e in ac.read_vfs(game_dir / "obj.vfs")}
    up110 = {e.name: e for e in ac.read_vfs(up110_path)}
    if "misOld.obj" in up110:
        objs["misOld.obj"] = ac.read_obj(up110["misOld.obj"].data)
    display_cols_by_file: dict[str, set[int]] = {}
    for spec in TABLE_SPECS.values():
        for fn in spec["files"]:
            display_cols_by_file.setdefault(fn, set()).update(spec["cols"].keys())
    display_cols_by_file.setdefault("mission.obj", set()).add(9)
    display_cols_by_file.setdefault("misOld.obj", set()).add(9)
    display_cols_by_file.setdefault("cmdgate.obj", set()).add(14)

    internal_vals: set[str] = set()
    for fn, tbl in objs.items():
        disp = display_cols_by_file.get(fn, set())
        for c in range(tbl.cols):
            if tbl.schema[c] == 0xFF and c not in disp:
                for row in tbl.grid:
                    if row[c]:
                        for part in str(row[c]).split("|"):
                            internal_vals.add(part)

    out_path = TRANSLATIONS_DIR / "exe_strings.json"
    existing = load_existing_map(out_path, "va")

    entries: list[dict] = []
    pos = 0x473700 - rva
    end_lim = 0x47EF50 - rva
    while pos + 2 <= end_lim:
        va = rva + pos
        pat = struct.pack("<I", va)
        in_t = text_b.count(pat)
        in_r = 1 if va in rdata_ptrs else 0
        in_d = 1 if va in data_ptrs else 0
        whitelisted_tbl = any(lo <= va < hi for lo, hi in EXE_WHITELIST_PTR_TABLES)

        if (in_t > 0 and not in_r and not in_d) or (whitelisted_tbl and (in_t or in_r or in_d)):
            end = pos
            ok = True
            while end + 2 <= len(rdata_b):
                ch = struct.unpack_from("<H", rdata_b, end)[0]
                if ch == 0:
                    break
                if ch < 0x20 and ch not in (0x09, 0x0A, 0x0D):
                    ok = False
                    break
                end += 2
            if ok and end > pos:
                s = rdata_b[pos:end].decode("utf-16le", "ignore")
                if JP_RE.search(s) and (whitelisted_tbl or s not in internal_vals) and not EXE_DEBUG_RE.search(s):
                    va_hex = f"0x{va:06x}"
                    entries.append({
                        "va": va_hex,
                        "refs_text": in_t,
                        "ptr_table": bool(whitelisted_tbl and (in_r or in_d)),
                        "jp": s,
                        "en": existing.get(va_hex, ""),
                    })
        pos += 2

    doc = {
        "source": "BunnyDRM.exe",
        "count": len(entries),
        "entries": entries,
    }
    out_path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Extracted {len(entries)} player-visible BunnyDRM.exe strings")


def update_glossary(speakers: Counter, dungeons: list[str]) -> None:
    path = TRANSLATIONS_DIR / "glossary.json"
    if path.exists():
        gloss = json.loads(path.read_text(encoding="utf-8"))
    else:
        gloss = {
            "project": "BUNNY BLACK (v1.11)",
            "style_notes": [
                "Natural, punchy dark-fantasy RPG prose with roguish humor for Darkus.",
                "Uncensored, vivid, natural adult/H-scene translations.",
                "Textbox width: ~46 ASCII chars per line, max 4 lines per textbox (0x02).",
                "Preserve '|' explicit line breaks in 0x3c popups and .obj descriptions where layout expects them.",
                "Preserve '#' placeholder in tone.obj templates and %d/%s/[tags] in exe_strings.json."
            ],
            "speakers": {},
            "dungeons": {},
            "terms": {},
        }
    spk_map = gloss.setdefault("speakers", {})
    for spk, _ in speakers.most_common():
        spk_map.setdefault(spk, "")
    dun_map = gloss.setdefault("dungeons", {})
    for d in dungeons:
        dun_map.setdefault(d, "")
    path.write_text(json.dumps(gloss, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Updated glossary.json ({len(spk_map)} speakers, {len(dun_map)} dungeons)")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--game-dir", type=Path, default=ac.DEFAULT_GAME_DIR)
    parser.add_argument("--backup-dir", type=Path, default=ORIG_BACKUP_DIR)
    args = parser.parse_args()

    exe_path = args.backup_dir / "BunnyDRM.exe"
    up110_path = args.backup_dir / "up110.vfs"
    if not exe_path.exists():
        exe_path = args.game_dir / "BunnyDRM.exe"
    if not up110_path.exists():
        up110_path = args.game_dir / "up110.vfs"

    speakers = extract_scripts(args.game_dir, exe_path)
    dungeons = extract_tables(args.game_dir, up110_path)
    extract_exe_strings(args.game_dir, exe_path, up110_path)
    update_glossary(speakers, dungeons)


if __name__ == "__main__":
    main()
