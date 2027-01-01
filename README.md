# BUNNY BLACK (v1.11) — English Translation Patch

Lightweight, 2-file drag-and-drop English translation patch for **BUNNY BLACK** (SoftHouseChara, v1.11 / `BunnyDRM.exe`).

## Drag-and-Drop Install

1. Back up your original `up110.vfs` and `BunnyDRM.exe` from the `bunny/` folder.
2. Copy `dist/up110.vfs` and `dist/BunnyDRM.exe` into your `bunny/` folder, replacing the two files.
3. Launch `BunnyDRM.exe` normally (Windows or Linux/Proton/SteamOS — no DLL overrides or locale tools required).

To uninstall, restore your backed-up `up110.vfs` and `BunnyDRM.exe`.

## How It Works

- `BunnyDRM.exe` mounts `up110.vfs` first ahead of all other `.vfs` archives (`box.vfs`, `obj.vfs`, `etc.vfs`, etc.).
- `dist/up110.vfs` (~3.6 MB) preserves all 72 stock v1.10 unit `.agf` sprites and overlays patched `.box` scripts and `.obj` RPG tables, leaving the remaining ~2.4 GB of stock archives untouched.
- `dist/BunnyDRM.exe` (~772 KB) appends a read-only `.en` PE32 section with UTF-16LE English UI strings and retargets `.text` (and safe display-table) pointers while leaving all internal engine enum lookup tables intact.

## Build From Source

```bash
python3 scripts/extract.py
python3 scripts/validate.py --strict
python3 scripts/build_patch.py --install
```

## Current Coverage (Milestone 1 — Playable Core)

- **Speakers (`glossary.json`):** 100 / 100
- **Hardcoded EXE UI strings (`BunnyDRM.exe`):** 369 / 369
- **RPG `.obj` tables (all 12 display tables):** 2,702 / 2,702 unique entries (8,280 table cells across 23 `.obj` files)
- **Prologue (`pro.box`):** 468 / 468
- **Intro & Tutorials (`ini01`–`ini18`):** 690 / 690
- **Dungeon Popups & Misc (`cmddun*`, `cmdsik`, `takara`):** 57 / 57
- **Mission Events (`mis*`):** 104 / 104
- **Remaining story/H-scene scripts:** `ev*` (3,504), `ie*` (457), `ys*` (272), `end*` (280), `hh*` (6,202), `zz*` (7,867)
