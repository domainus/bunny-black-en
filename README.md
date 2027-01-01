# BUNNY BLACK (v1.11) — Complete English Translation Patch

Lightweight, holistic **3-file drag-and-drop** English translation patch for **BUNNY BLACK** (SoftHouseChara, v1.11 / `BunnyDRM.exe`).

## Drag-and-Drop Install

1. Back up your original `up110.vfs`, `BunnyDRM.exe`, and `Ags4.dll` from the `bunny/` folder.
2. Copy `up110.vfs`, `BunnyDRM.exe`, and `Ags4.dll` from the patch into your `bunny/` folder, replacing the three files.
3. Launch `BunnyDRM.exe` normally on Windows or Linux/Proton/SteamOS (no DLL overrides or locale tools required).

To uninstall, restore your backed-up `up110.vfs`, `BunnyDRM.exe`, and `Ags4.dll`.

## How It Works

- `BunnyDRM.exe` mounts `up110.vfs` first ahead of all other `.vfs` archives (`box.vfs`, `obj.vfs`, `chip.vfs`, `etc.vfs`, etc.).
- `dist/up110.vfs` preserves all 72 stock v1.10 unit `.agf` sprites and overlays 100% translated `.box` scripts, `.obj` RPG tables, and non-overlapping LZ77-compressed localized UI `.agf` graphics — leaving the remaining ~2.4 GB of stock archives untouched.
- `dist/BunnyDRM.exe` (~772 KB) appends a read-only `.en` PE32 section with UTF-16LE English UI strings, disables `PgsvTd.dll`'s `[u]` fullwidth-conversion flag so English dialogue/backlog/popups render in crisp halfwidth characters, fixes the 32-bit `_AoiDiskFreeSpace` >2 TB/Wine false disk-space popup, and leaves all internal engine enum lookup tables intact.
- `dist/Ags4.dll` (~336 KB) translates the SystemAoi window-close exit confirmation dialog (`Exit Game` / `Exit the game?`), restart dialogs, window system menu (`F9` / `F10`), and F10 System Settings dialog.

## Coverage (100% Complete)

- **Speakers (`glossary.json`):** 100 / 100
- **Hardcoded EXE UI strings (`BunnyDRM.exe`):** 388 / 388 (battle, loot, inventory, traps, HUD, saves, all 12 rank titles, all 7 message/backlog hover tooltips)
- **SystemAoi runtime dialogs (`Ags4.dll`):** 44 / 44 (exit/restart dialogs, F9/F10 system menu, F10 System Settings dialog)
- **RPG `.obj` tables (all 12 display tables):** 2,702 / 2,702 unique entries (8,280 table cells across 23 `.obj` files)
- **Story, Tutorials, Missions, Endings, & H-Scenes (all 56 `.box` script files):** 19,901 / 19,901 entries (`pro`, `ini*`, `ev*`, `ie*`, `ys*`, `mis*`, `end*`, `hh*`, `zz*`, dungeon popups)
- **Localized UI `.agf` graphics (`chip.vfs` + `etc.vfs`):** 354 / 354 buttons, headers, banners, options, key config, shop/storage/skills/party screens, status icons, trap disarm UI, and Extra/BGM gallery labels

## Build From Source

```bash
python3 scripts/extract.py
python3 scripts/validate.py --strict
python3 scripts/build_patch.py --install
```

Pass `--no-ui-graphics` to `build_patch.py` to produce an ultra-compact text-only `up110.vfs` (~4.4 MB).
