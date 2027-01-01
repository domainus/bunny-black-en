#!/usr/bin/env python3
"""Build a lightweight 3-file drag-and-drop English patch for Bunny Black v1.11:
  - dist/up110.vfs    (preserves all 72 stock v1.10 unit .agf sprites + patched .box, .obj, & UI .agf overrides)
  - dist/BunnyDRM.exe (appends a read-only .en PE32 section with translated UI strings + fixes >2TB HDD check)
  - dist/Ags4.dll     (translates SystemAoi exit/restart confirmation dialogs, system menu, and F10 Settings)

Usage:
  python3 scripts/build_patch.py [--install] [--max-line-chars 46]
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aoi_codec as ac

REPO_ROOT = Path(__file__).resolve().parent.parent
ORIG_BACKUP_DIR = REPO_ROOT / "work" / "orig_backup"
TRANSLATIONS_DIR = REPO_ROOT / "translations"
DIST_DIR = REPO_ROOT / "dist"

DEFAULT_MAX_LINE_CHARS = 46


def wrap_textbox(text: str, width: int = DEFAULT_MAX_LINE_CHARS) -> list[str]:
    lines: list[str] = []
    for para in text.replace("\r\n", "\n").split("\n"):
        para = para.strip()
        if not para:
            lines.append("")
            continue
        wrapped = textwrap.wrap(para, width=width, break_long_words=False, break_on_hyphens=False)
        lines.extend(wrapped or [""])
    # Preserve clean single-space indent matching JP fullwidth indent feel, or bare ASCII
    return lines or [""]


def build_patched_tables(game_dir: Path, up110_entries: dict[str, ac.VfsEntry]) -> tuple[dict[str, bytes], dict[str, str], dict[str, str]]:
    """Apply translations/tables/*.json to .obj files.
    Returns (patched_obj_bytes_map, dungeon_name_map, item_name_map) for syncing into .box files.
    """
    orig_objs = {e.name: e for e in ac.read_vfs(game_dir / "obj.vfs")}
    if "misOld.obj" in up110_entries:
        orig_objs["misOld.obj"] = up110_entries["misOld.obj"]

    # Load all table translation maps: file -> {(col, jp): en}
    file_col_maps: dict[str, dict[tuple[int, str], str]] = {}
    dungeon_name_map: dict[str, str] = {}
    item_name_map: dict[str, str] = {}

    tbl_dir = TRANSLATIONS_DIR / "tables"
    for p in sorted(tbl_dir.glob("*.json")):
        doc = json.loads(p.read_text(encoding="utf-8"))
        tname = doc["table"]
        for e in doc.get("entries", []):
            en = (e.get("en") or "").strip()
            if not en:
                continue
            jp = e["jp"]
            if tname == "dungeon" and 1 in e["cols"]:
                dungeon_name_map[jp] = en
            if tname == "item" and 1 in e["cols"]:
                item_name_map[jp] = en
            for fn in e["files"]:
                cmap = file_col_maps.setdefault(fn, {})
                for col in e["cols"]:
                    cmap[(int(col), jp)] = en

    # Auto-sync dungeon display names into mission.obj col[9], misOld.obj col[9], cmdgate.obj col[14]
    if dungeon_name_map:
        for fn, sync_col in (("mission.obj", 9), ("misOld.obj", 9), ("cmdgate.obj", 14)):
            cmap = file_col_maps.setdefault(fn, {})
            for jp, en in dungeon_name_map.items():
                cmap[(sync_col, jp)] = en

    patched: dict[str, bytes] = {}
    total_cells_changed = 0
    for fn, cmap in sorted(file_col_maps.items()):
        if not cmap or fn not in orig_objs:
            continue
        tbl = ac.read_obj(orig_objs[fn].data)
        changed = 0
        for row in tbl.grid:
            for c in range(tbl.cols):
                if tbl.schema[c] == 0xFF and row[c] is not None:
                    key = (c, str(row[c]))
                    if key in cmap:
                        row[c] = cmap[key]
                        changed += 1
        if changed > 0:
            rebuilt = ac.write_obj(tbl)
            # Round-trip sanity check
            chk = ac.read_obj(rebuilt)
            assert chk.rows == tbl.rows and chk.cols == tbl.cols
            patched[fn] = rebuilt
            total_cells_changed += changed

    print(f"Patched {len(patched)} .obj tables ({total_cells_changed} cells translated)")
    return patched, dungeon_name_map, item_name_map


def build_patched_boxes(
    game_dir: Path,
    arg_counts: list[int],
    glossary: dict,
    dungeon_name_map: dict[str, str],
    item_name_map: dict[str, str],
    max_line_chars: int,
) -> dict[str, bytes]:
    speaker_map = {k: v.strip() for k, v in glossary.get("speakers", {}).items() if v.strip()}
    orig_boxes = {e.name: e for e in ac.read_vfs(game_dir / "box.vfs")}

    # Load script translations per box file: box_name -> {(sub_name, addr): entry}
    sc_dir = TRANSLATIONS_DIR / "scripts"
    tr_by_box: dict[str, dict[tuple[str, int], dict]] = {}
    for p in sorted(sc_dir.glob("*.json")):
        doc = json.loads(p.read_text(encoding="utf-8"))
        bmap: dict[tuple[str, int], dict] = {}
        for e in doc.get("entries", []):
            if (e.get("en") or "").strip():
                bmap[(e["sub"], int(e["addr"]))] = e
        if bmap:
            tr_by_box[doc["box_file"]] = bmap

    patched: dict[str, bytes] = {}
    total_boxes_tr = 0
    total_speakers_tr = 0

    for box_name, be in sorted(orig_boxes.items()):
        bmap = tr_by_box.get(box_name, {})
        unk, subs = ac.read_aoimy(be.data)
        box_changed = False
        new_subs: list[ac.AoiMySubScript] = []

        for sub in subs:
            insns = ac.disassemble_script(sub.data, arg_counts)
            jump_targets: set[int] = set()
            for insn in insns:
                for a in insn.args:
                    if a.kind == "jump":
                        jump_targets.add(int(a.value))

            out_insns: list[ac.Insn] = []
            sub_changed = False
            i = 0
            n = len(insns)
            while i < n:
                insn = insns[i]

                # Speaker tag (op=0x03 arg[0])
                if insn.op == 0x03 and insn.args and insn.args[0].kind == "str":
                    spk = str(insn.args[0].value)
                    if spk in speaker_map:
                        insn.args[0].value = speaker_map[spk]
                        sub_changed = True
                        total_speakers_tr += 1
                    out_insns.append(insn)
                    i += 1
                    continue

                # Synced item lookup key (op=0x85 arg[2])
                if insn.op == 0x85 and len(insn.args) >= 3 and insn.args[2].kind == "str":
                    iv = str(insn.args[2].value)
                    if iv in item_name_map:
                        insn.args[2].value = item_name_map[iv]
                        sub_changed = True
                    out_insns.append(insn)
                    i += 1
                    continue

                # Synced dungeon lookup key (op=0x98 arg[0])
                if insn.op == 0x98 and insn.args and insn.args[0].kind == "str":
                    dv = str(insn.args[0].value)
                    if dv in dungeon_name_map:
                        insn.args[0].value = dungeon_name_map[dv]
                        sub_changed = True
                    out_insns.append(insn)
                    i += 1
                    continue

                # Textbox (consecutive op=0x02 run without crossing 0x92 jump targets)
                if insn.op == 0x02 and insn.args and insn.args[0].kind == "str":
                    start_i = i
                    i += 1
                    while i < n and insns[i].op == 0x02 and insns[i].orig_addr not in jump_targets:
                        if insns[i].args and insns[i].args[0].kind == "str":
                            i += 1
                        else:
                            break
                    key = (sub.name, insns[start_i].orig_addr)
                    if key in bmap:
                        en = bmap[key]["en"].strip()
                        wrapped = wrap_textbox(en, width=max_line_chars)
                        tag = insns[start_i].args[0].tag
                        for li, line in enumerate(wrapped):
                            orig_a = insns[start_i].orig_addr if li == 0 else -1
                            out_insns.append(
                                ac.Insn(orig_addr=orig_a, op=0x02, args=[ac.Operand(kind="str", tag=tag, value=line)])
                            )
                        sub_changed = True
                        total_boxes_tr += 1
                    else:
                        out_insns.extend(insns[start_i:i])
                    continue

                # Dungeon popup (op=0x3c arg[0]), Yes/No prompt (op=0x3d arg[1]), Choice (op=0x07 arg[1])
                key = (sub.name, insn.orig_addr)
                if key in bmap:
                    en = bmap[key]["en"].strip()
                    if insn.op == 0x3C and insn.args and insn.args[0].kind == "str":
                        insn.args[0].value = en
                        sub_changed = True
                        total_boxes_tr += 1
                    elif insn.op in (0x3D, 0x07) and len(insn.args) >= 2 and insn.args[1].kind == "str":
                        insn.args[1].value = en
                        sub_changed = True
                        total_boxes_tr += 1
                out_insns.append(insn)
                i += 1

            if sub_changed:
                new_data = ac.assemble_script(out_insns, len(sub.data))
                # Round-trip disassemble sanity check
                ac.disassemble_script(new_data, arg_counts)
                new_subs.append(ac.AoiMySubScript(name=sub.name, raw_name=sub.raw_name, data=new_data))
                box_changed = True
            else:
                new_subs.append(sub)

        if box_changed:
            rebuilt_box = ac.write_aoimy(unk, new_subs)
            patched[box_name] = rebuilt_box

    print(f"Patched {len(patched)} .box files ({total_boxes_tr} script entries, {total_speakers_tr} speaker tags)")
    return patched


def build_patched_exe(orig_exe_path: Path, out_exe_path: Path) -> None:
    exe_json = TRANSLATIONS_DIR / "exe_strings.json"
    orig_bytes = bytearray(orig_exe_path.read_bytes())

    # Fix 32-bit _AoiDiskFreeSpace overflow warning on >2TB drives / Wine / SteamOS:
    # 0x4152a7: cmp eax, 2; 0x4152aa: jae 0x4152b9 (73 0d) -> jmp 0x4152b9 (eb 0d)
    hdd_chk_off = 0x400 + (0x4152AA - 0x401000)
    if orig_bytes[hdd_chk_off : hdd_chk_off + 2] == b"\x73\x0d":
        orig_bytes[hdd_chk_off] = 0xEB

    replacements: dict[int, str] = {
        # Disable PgsvTd [u] auto-fullwidth conversion so English dialogue/backlog/popups
        # render in crisp halfwidth characters instead of double-wide fullwidth spacing.
        0x47B604: "[s6e0]",  # was "[s6e0u]" (dialogue box, backlog, message tooltips)
        0x47BCC0: "",        # was "[u]"     (dungeon popups & notifications)
    }
    ptr_table_vas: set[int] = {0x47B604}
    if exe_json.exists():
        doc = json.loads(exe_json.read_text(encoding="utf-8"))
        for e in doc.get("entries", []):
            raw_en = e.get("en") or ""
            if raw_en.strip():
                va = int(e["va"], 16)
                replacements[va] = raw_en
                if e.get("ptr_table"):
                    ptr_table_vas.add(va)
    patched_bytes, reloc_count = ac.patch_exe_strings(bytes(orig_bytes), replacements, ptr_table_vas)
    out_exe_path.parent.mkdir(parents=True, exist_ok=True)
    out_exe_path.write_bytes(patched_bytes)
    print(f"Built {out_exe_path} ({len(replacements)} EXE strings patched, {reloc_count} pointer refs retargeted)")


def build_patched_ags(orig_ags_path: Path, out_ags_path: Path) -> None:
    """Patch SystemAoi Ags4.dll exit/restart confirmation dialogs, window system menu,
    and F10 System Settings dialog (Dialog ID 103).
    """
    ags_json = TRANSLATIONS_DIR / "ags_strings.json"
    orig_bytes = orig_ags_path.read_bytes()
    if not ags_json.exists():
        return

    doc = json.loads(ags_json.read_text(encoding="utf-8"))
    replacements: dict[int, str] = {}
    for e in doc.get("rdata_entries", []):
        raw_en = e.get("en") or ""
        if raw_en.strip():
            replacements[int(e["va"], 16)] = raw_en

    # 1. Patch .rdata strings via .en section (all .text refs have HIGHLOW .reloc entries, so ASLR-safe)
    patched_bytes, reloc_count = ac.patch_exe_strings(orig_bytes, replacements)

    # 2. Patch Dialog ID 103 (SystemAoi F10 Settings) in .rsrc in place
    dlg = doc.get("dialog_103")
    if dlg:
        patched_bytes = ac.patch_dlgtemplateex(
            patched_bytes,
            dlg_raw_off=0x4C870,
            dlg_orig_size=2196,
            rsrc_entry_off=0x4B3F0,
            title=dlg.get("title"),
            font=dlg.get("font"),
            control_map=dlg.get("controls", {}),
        )

    out_ags_path.parent.mkdir(parents=True, exist_ok=True)
    out_ags_path.write_bytes(patched_bytes)
    print(f"Built {out_ags_path} ({len(replacements)} DLL strings patched, {reloc_count} pointer refs retargeted + Dialog 103)")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--game-dir", type=Path, default=ac.DEFAULT_GAME_DIR)
    parser.add_argument("--backup-dir", type=Path, default=ORIG_BACKUP_DIR)
    parser.add_argument("--max-line-chars", type=int, default=DEFAULT_MAX_LINE_CHARS)
    parser.add_argument("--no-ui-graphics", action="store_true", help="Skip localized UI .agf graphics (smaller text-only build)")
    parser.add_argument("--install", action="store_true", help="Copy dist/up110.vfs, dist/BunnyDRM.exe, and dist/Ags4.dll into game-dir")
    args = parser.parse_args()

    orig_up110 = args.backup_dir / "up110.vfs"
    orig_exe = args.backup_dir / "BunnyDRM.exe"
    orig_ags = args.backup_dir / "Ags4.dll"
    if not orig_up110.exists() or not orig_exe.exists() or not orig_ags.exists():
        print(f"ERROR: Original backups missing in {args.backup_dir}. Back up stock up110.vfs, BunnyDRM.exe, and Ags4.dll first.")
        sys.exit(1)

    glossary = json.loads((TRANSLATIONS_DIR / "glossary.json").read_text(encoding="utf-8"))
    arg_counts = ac.load_arg_counts(orig_exe)

    # Start from all stock up110.vfs entries (preserving order and all 72 stock unit .agf sprites!)
    base_entries = ac.read_vfs(orig_up110)
    up110_map = {e.name: e for e in base_entries}

    patched_objs, dungeon_name_map, item_name_map = build_patched_tables(args.game_dir, up110_map)
    patched_boxes = build_patched_boxes(
        args.game_dir, arg_counts, glossary, dungeon_name_map, item_name_map, args.max_line_chars
    )

    patched_agfs: dict[str, bytes] = {}
    if not args.no_ui_graphics:
        import localize_ui_agf
        ui_out = REPO_ROOT / "work" / "ui_agf_out"
        patched_agfs = localize_ui_agf.generate_localized_agfs(args.game_dir, out_dir=ui_out)
        # Strict PgsvTd.dll memmove-safety verification across all localized AGFs
        for agf_name, agf_bytes in patched_agfs.items():
            ac.decode_agf(agf_bytes)
        print(f"Localized {len(patched_agfs)} UI .agf graphics ({sum(len(v) for v in patched_agfs.values()):,} bytes, 0 op=4 overlap errors)")

    # Merge overlays into up110.vfs (update existing entries in place, append new overrides)
    overlays: dict[str, bytes] = {}
    overlays.update(patched_objs)
    overlays.update(patched_boxes)
    overlays.update(patched_agfs)

    out_entries: list[ac.VfsEntry] = []
    seen_names: set[str] = set()
    for e in base_entries:
        if e.name in overlays:
            d = overlays[e.name]
            out_entries.append(ac.VfsEntry(name=e.name, attr=e.attr, dtime=e.dtime, uncomp_size=len(d), data=d, flags=0))
        else:
            out_entries.append(e)
        seen_names.add(e.name)

    # Borrow template attr/dtime from stock misOld.obj or first entry
    tpl = up110_map.get("misOld.obj", base_entries[0])
    for name, d in sorted(overlays.items()):
        if name not in seen_names:
            out_entries.append(ac.VfsEntry(name=name, attr=tpl.attr, dtime=tpl.dtime, uncomp_size=len(d), data=d, flags=0))

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    out_vfs = DIST_DIR / "up110.vfs"
    ac.write_vfs(out_entries, out_vfs)
    # Round-trip VFS read verification
    chk_entries = ac.read_vfs(out_vfs)
    assert len(chk_entries) == len(out_entries)
    print(f"Packed {out_vfs} ({len(out_entries)} files, {out_vfs.stat().st_size:,} bytes)")

    out_exe = DIST_DIR / "BunnyDRM.exe"
    build_patched_exe(orig_exe, out_exe)

    out_ags = DIST_DIR / "Ags4.dll"
    build_patched_ags(orig_ags, out_ags)

    if args.install:
        shutil.copy2(out_vfs, args.game_dir / "up110.vfs")
        shutil.copy2(out_exe, args.game_dir / "BunnyDRM.exe")
        shutil.copy2(out_ags, args.game_dir / "Ags4.dll")
        print(f"Installed patch -> {args.game_dir / 'up110.vfs'}, {args.game_dir / 'BunnyDRM.exe'}, and {args.game_dir / 'Ags4.dll'}")


if __name__ == "__main__":
    main()
