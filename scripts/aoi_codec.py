#!/usr/bin/env python3
"""Zero-loss binary codecs for SoftHouseChara Aoi4 / Bunny Black (v1.11):
  - VFS v2.00 archive reader & writer (up110.vfs override packer)
  - AOIMY01 (.box) reader, full bytecode AST parser, jump-relocating reassembler, & writer
  - Generic self-describing .obj RPG table reader & writer
  - PE32 .en section string-pointer patcher for BunnyDRM.exe hardcoded UTF-16LE UI strings
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_GAME_DIR = Path("/home/ryan/Games/BUNNYBLACK (dlsoft_ahsarch_0022)/BUNNYBLACK/16bunnyDRM_V111/bunny")

# Static opcode argument-count table from BunnyDRM.exe VA 0x471f58 (256 bytes)
# Loaded dynamically from BunnyDRM.exe when available, or cached here for offline tools.
AOIMY_MAGIC = b"A\x00O\x00I\x00M\x00Y\x000\x001\x00\x00\x00"


def load_arg_counts(exe_path: Path = DEFAULT_GAME_DIR / "BunnyDRM.exe") -> list[int]:
    exe = exe_path.read_bytes()
    off = 0x6E200 + (0x471F58 - 0x46F000)
    return list(exe[off : off + 256])


# ---------------------------------------------------------------------------
# 1. VFS v2.00 Archive Codec
# ---------------------------------------------------------------------------

@dataclass
class VfsEntry:
    name: str
    attr: int
    dtime: int
    uncomp_size: int
    data: bytes
    flags: int = 0


def read_vfs(path: Path) -> list[VfsEntry]:
    d = path.read_bytes()
    magic, ver, count, rec_size, table_size, file_size = struct.unpack_from("<2sHHHII", d, 0)
    if magic != b"VF" or ver != 0x0200 or rec_size != 23:
        raise ValueError(f"Unsupported VFS header in {path}: magic={magic!r} ver={ver:#x} rec={rec_size}")
    names_hdr = 16 + count * rec_size
    names_base = names_hdr + 8
    entries: list[VfsEntry] = []
    for i in range(count):
        off = 16 + i * rec_size
        name_ch, attr, dtime, data_off, sz1, sz2, flags = struct.unpack_from("<IHIIIIB", d, off)
        s_off = names_base + name_ch * 2
        pos = s_off
        while pos + 2 <= len(d) and d[pos : pos + 2] != b"\x00\x00":
            pos += 2
        name = d[s_off:pos].decode("utf-16le")
        entries.append(VfsEntry(name=name, attr=attr, dtime=dtime, uncomp_size=sz1, data=d[data_off : data_off + sz2], flags=flags))
    return entries


def write_vfs(entries: list[VfsEntry], out_path: Path) -> None:
    count = len(entries)
    rec_size = 23
    # Build UTF-16LE filename pool (double-null terminated; header stores length in UTF-16LE code units)
    name_pool = bytearray()
    name_offsets: list[int] = []
    for e in entries:
        name_offsets.append(len(name_pool) // 2)
        name_pool.extend(e.name.encode("utf-16le") + b"\x00\x00")
    name_pool.extend(b"\x00\x00")
    names_chars = len(name_pool) // 2
    header_and_records = 16 + count * rec_size
    # table_size in VFS v2.00 is `count * rec_size` (verified: up110.vfs 73*23 = 1679 = 0x68f)
    table_size = count * rec_size
    data_start = header_and_records + 8 + len(name_pool)
    total_data = sum(len(e.data) for e in entries)
    file_size = data_start + total_data

    out = bytearray()
    out.extend(struct.pack("<2sHHHII", b"VF", 0x0200, count, rec_size, table_size, file_size))
    cur_off = data_start
    for e, name_ch in zip(entries, name_offsets):
        out.extend(struct.pack("<IHIIIIB", name_ch, e.attr, e.dtime, cur_off, e.uncomp_size, len(e.data), e.flags))
        cur_off += len(e.data)
    out.extend(struct.pack("<II", names_chars, 0))
    out.extend(name_pool)
    for e in entries:
        out.extend(e.data)
    assert len(out) == file_size
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(out))


# ---------------------------------------------------------------------------
# 2. AOIMY01 (.box) Container & Full Bytecode AST Codec
# ---------------------------------------------------------------------------

def aoimy_keybyte(edx: int) -> int:
    m = 0xFFFFFFFF
    esi = (edx - 0x5CC8E9D7) & m
    n0 = edx & 0xF
    edi = (0x5CC8E9D7 << (31 - n0)) & m
    eax = (0xA3371629 >> (n0 + 1)) & m
    eax = (eax - edi + esi) & m
    for shift in (4, 8, 12, 16, 20, 24, 28):
        n = (edx >> shift) & 0xF
        ebx = ((eax << (31 - n)) + esi) & m
        eax = ((eax >> (n + 1)) + ebx) & m
    return (eax >> (edx & 0xF)) & 0xFF


def aoimy_crypt(data: bytes, file_offset: int) -> bytes:
    return bytes(b ^ aoimy_keybyte(file_offset + j) for j, b in enumerate(data))


@dataclass
class AoiMySubScript:
    name: str
    raw_name: bytes  # exact 32-byte slot preserved for lossless round-trip
    data: bytes      # decrypted bytecode


def read_aoimy(blob: bytes) -> tuple[int, list[AoiMySubScript]]:
    if blob[:16] != AOIMY_MAGIC:
        raise ValueError("Not an AOIMY01 container")
    count, unk = struct.unpack_from(">II", blob, 16)
    items: list[AoiMySubScript] = []
    for i in range(count):
        base = 24 + i * 40
        raw_name = blob[base : base + 32]
        p = 0
        while p + 2 <= 32 and raw_name[p : p + 2] != b"\x00\x00":
            p += 2
        name = raw_name[:p].decode("utf-16le")
        offset, size = struct.unpack_from(">II", blob, base + 32)
        dec = aoimy_crypt(blob[offset : offset + size], offset)
        items.append(AoiMySubScript(name=name, raw_name=raw_name, data=dec))
    return unk, items


def write_aoimy(unk: int, items: list[AoiMySubScript]) -> bytes:
    count = len(items)
    data_start = 24 + count * 40
    out = bytearray()
    out.extend(AOIMY_MAGIC)
    out.extend(struct.pack(">II", count, unk))
    cur = data_start
    enc_blobs: list[bytes] = []
    for it in items:
        raw_name = it.raw_name
        if len(raw_name) != 32:
            enc_nm = it.name.encode("utf-16le")
            raw_name = (enc_nm + b"\x00" * 32)[:32]
        out.extend(raw_name)
        out.extend(struct.pack(">II", cur, len(it.data)))
        enc_blobs.append(aoimy_crypt(it.data, cur))
        cur += len(it.data)
    for eb in enc_blobs:
        out.extend(eb)
    return bytes(out)


@dataclass
class Operand:
    kind: str  # "jump", "u32", "u16", "u8", "str", "expr", "none"
    tag: int
    value: object
    chain: list[tuple[int, int]] = field(default_factory=list)

    def encode(self, jump_remap: dict[int, int] | None = None) -> bytes:
        out = bytearray([self.tag])
        if self.kind == "jump":
            tgt = self.value
            if jump_remap is not None:
                if tgt not in jump_remap:
                    raise KeyError(f"Unmapped jump target {tgt:#x}")
                tgt = jump_remap[tgt]
            out.extend(struct.pack(">I", tgt))
            for t, v2 in self.chain:
                out.append(t)
                out.extend(struct.pack(">H", v2))
        elif self.kind == "u32":
            out.extend(struct.pack(">I", self.value))
            for t, v2 in self.chain:
                out.append(t)
                out.extend(struct.pack(">H", v2))
        elif self.kind == "u16":
            out.extend(struct.pack(">H", self.value))
            for t, v2 in self.chain:
                out.append(t)
                out.extend(struct.pack(">H", v2))
        elif self.kind == "u8":
            out.append(self.value)
        elif self.kind == "str":
            s: str = self.value
            if len(s) > 255:
                raise ValueError(f"AOIMY string exceeds 255 UTF-16 code units ({len(s)}): {s[:40]!r}")
            out.append(len(s))
            out.extend(s.encode("utf-16le"))
        elif self.kind == "expr":
            raw: bytes = self.value
            out.append(len(raw))
            out.extend(raw)
        elif self.kind == "none":
            pass
        else:
            raise ValueError(f"Unknown operand kind: {self.kind}")
        return bytes(out)


@dataclass
class Insn:
    orig_addr: int  # original byte offset (-1 for newly inserted instructions)
    op: int
    args: list[Operand]

    def byte_len(self) -> int:
        # Exact encoded length (independent of jump target value because u32 is fixed 4 bytes)
        return 1 + sum(len(a.encode(None)) for a in self.args)

    def encode(self, jump_remap: dict[int, int]) -> bytes:
        out = bytearray([self.op])
        for a in self.args:
            out.extend(a.encode(jump_remap))
        return bytes(out)


def parse_operand(dec: bytes, pos: int) -> tuple[Operand, int]:
    tag = dec[pos]
    pos += 1
    if tag & 0x02:
        if tag & 0x80:
            val = struct.unpack_from(">I", dec, pos)[0]
            pos += 4
            kind = "jump" if (tag == 0x92) else "u32"
        else:
            val = struct.unpack_from(">H", dec, pos)[0]
            pos += 2
            kind = "u16"
        chain: list[tuple[int, int]] = []
        t = tag
        while t & 0x01:
            t = dec[pos]
            pos += 1
            v2 = struct.unpack_from(">H", dec, pos)[0]
            pos += 2
            chain.append((t, v2))
        return Operand(kind=kind, tag=tag, value=val, chain=chain), pos
    elif tag & 0x04:
        if tag & 0x80:
            val = dec[pos]
            pos += 1
            return Operand(kind="u8", tag=tag, value=val), pos
        else:
            val = struct.unpack_from(">H", dec, pos)[0]
            pos += 2
            return Operand(kind="u16", tag=tag, value=val), pos
    elif tag & 0x08:
        if tag & 0x80:
            slen = dec[pos]
            pos += 1
            s = dec[pos : pos + slen * 2].decode("utf-16le")
            pos += slen * 2
            return Operand(kind="str", tag=tag, value=s), pos
        else:
            val = struct.unpack_from(">H", dec, pos)[0]
            pos += 2
            return Operand(kind="u16", tag=tag, value=val), pos
    elif tag & 0x01:
        elen = dec[pos]
        pos += 1
        raw_expr = dec[pos : pos + elen]
        pos += elen
        return Operand(kind="expr", tag=tag, value=raw_expr), pos
    else:
        return Operand(kind="none", tag=tag, value=None), pos


def disassemble_script(dec: bytes, arg_counts: list[int]) -> list[Insn]:
    insns: list[Insn] = []
    pos = 0
    n = len(dec)
    while pos < n:
        start = pos
        op = dec[pos]
        pos += 1
        args: list[Operand] = []
        for _ in range(arg_counts[op]):
            arg, pos = parse_operand(dec, pos)
            args.append(arg)
        insns.append(Insn(orig_addr=start, op=op, args=args))
    if pos != n:
        raise ValueError(f"Script parse ended at {pos} != {n}")
    return insns


def assemble_script(insns: list[Insn], orig_end_addr: int) -> bytes:
    """Reassemble instructions with automatic relocation of all 0x92 jump targets."""
    # Pass 1: compute new byte offsets for every original address
    remap: dict[int, int] = {}
    cur = 0
    for insn in insns:
        if insn.orig_addr >= 0 and insn.orig_addr not in remap:
            remap[insn.orig_addr] = cur
        cur += insn.byte_len()
    remap[orig_end_addr] = cur
    # Pass 2: emit bytes with relocated jump targets
    out = bytearray()
    for insn in insns:
        out.extend(insn.encode(remap))
    return bytes(out)


# ---------------------------------------------------------------------------
# 3. Generic Self-Describing .obj Table Codec
# ---------------------------------------------------------------------------

@dataclass
class AoiObjTable:
    cols: int
    rows: int
    schema: bytes  # length == cols, each byte 0x01 (int) or 0xFF (string offset)
    grid: list[list[object]]  # int for 0x01 cols, str|None for 0xFF cols


def read_obj(raw: bytes) -> AoiObjTable:
    cols, total_cells = struct.unpack_from("<II", raw, len(raw) - 8)
    if total_cells % cols != 0:
        raise ValueError(f"Invalid .obj footer: total_cells={total_cells}, cols={cols}")
    rows = total_cells // cols
    schema = raw[len(raw) - 8 - cols : len(raw) - 8]
    table_bytes = total_cells * 4
    table_dec = bytes(b ^ 0xFF for b in raw[:table_bytes])
    pool_dec = bytes(b ^ 0xFF for b in raw[table_bytes : len(raw) - 8 - cols])
    grid: list[list[object]] = []
    for r in range(rows):
        row: list[object] = []
        for c in range(cols):
            val = struct.unpack_from("<I", table_dec, (r * cols + c) * 4)[0]
            if schema[c] == 0xFF:
                if val == 0xFFFFFFFF:
                    row.append(None)
                else:
                    end = val
                    while end + 2 <= len(pool_dec) and pool_dec[end : end + 2] != b"\x00\x00":
                        end += 2
                    row.append(pool_dec[val:end].decode("utf-16le"))
            else:
                row.append(val)
        grid.append(row)
    return AoiObjTable(cols=cols, rows=rows, schema=schema, grid=grid)


def write_obj(tbl: AoiObjTable) -> bytes:
    total_cells = tbl.rows * tbl.cols
    table_dec = bytearray(total_cells * 4)
    pool_dec = bytearray()
    pool_map: dict[str, int] = {}
    for r in range(tbl.rows):
        row = tbl.grid[r]
        for c in range(tbl.cols):
            cell_off = (r * tbl.cols + c) * 4
            val = row[c]
            if tbl.schema[c] == 0xFF:
                if val is None:
                    struct.pack_into("<I", table_dec, cell_off, 0xFFFFFFFF)
                else:
                    s = str(val)
                    s_off = pool_map.get(s)
                    if s_off is None:
                        s_off = len(pool_dec)
                        pool_map[s] = s_off
                        pool_dec.extend(s.encode("utf-16le") + b"\x00\x00")
                    struct.pack_into("<I", table_dec, cell_off, s_off)
            else:
                struct.pack_into("<I", table_dec, cell_off, int(val) & 0xFFFFFFFF)

    # Preserve SoftHouseChara's standard 12-byte string-pool sentinel ("    \0\0")
    pool_dec.extend(b" \x00 \x00 \x00 \x00\x00\x00\x00\x00")
    out = bytearray()
    out.extend(bytes(b ^ 0xFF for b in table_dec))
    out.extend(bytes(b ^ 0xFF for b in pool_dec))
    out.extend(tbl.schema)
    out.extend(struct.pack("<II", tbl.cols, total_cells))
    return bytes(out)


# ---------------------------------------------------------------------------
# 4. PE32 .en Section String-Pointer Patcher (for BunnyDRM.exe)
# ---------------------------------------------------------------------------

def patch_exe_strings(
    exe_bytes: bytes,
    replacements: dict[int, str],
    ptr_table_vas: set[int] | None = None,
) -> tuple[bytes, int]:
    """Append a read-only '.en' PE section to BunnyDRM.exe and retarget .text
    absolute VA references (and 4-byte aligned .rdata/.data pointer-table refs
    for VAs explicitly listed in `ptr_table_vas`) for each {orig_va: new_str}.
    Returns (patched_exe, reloc_count).
    """
    if not replacements:
        return exe_bytes, 0

    ptr_table_vas = ptr_table_vas or set()
    data = bytearray(exe_bytes)
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe_off : pe_off + 4] != b"PE\x00\x00":
        raise ValueError("Invalid PE header")
    nsec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_sz = struct.unpack_from("<H", data, pe_off + 20)[0]
    opt_off = pe_off + 24
    img_base = struct.unpack_from("<I", data, opt_off + 28)[0]
    sec_align = struct.unpack_from("<I", data, opt_off + 32)[0]
    file_align = struct.unpack_from("<I", data, opt_off + 36)[0]
    sec_tbl_off = opt_off + opt_sz

    # Locate .text, .rdata, .data sections and last section
    sec_map: dict[bytes, tuple[int, int, int]] = {}
    last_va_end = 0
    last_raw_end = 0
    for i in range(nsec):
        so = sec_tbl_off + i * 40
        name = bytes(data[so : so + 8]).rstrip(b"\x00")
        vsz, va, rsz, ro = struct.unpack_from("<IIII", data, so + 8)
        sec_map[name] = (ro, rsz, va)
        last_va_end = max(last_va_end, va + max(vsz, rsz))
        last_raw_end = max(last_raw_end, ro + rsz)

    if b".text" not in sec_map:
        raise ValueError(".text section not found")

    def align_up(v: int, a: int) -> int:
        return (v + a - 1) // a * a

    new_va = align_up(last_va_end, sec_align)
    new_raw = align_up(max(last_raw_end, len(data)), file_align)

    # Build .en string pool (UTF-16LE null-terminated, 4-byte aligned)
    en_pool = bytearray()
    va_map: dict[int, int] = {}
    for orig_va, new_str in sorted(replacements.items()):
        while len(en_pool) % 4 != 0:
            en_pool.append(0)
        va_map[orig_va] = img_base + new_va + len(en_pool)
        en_pool.extend(new_str.encode("utf-16le") + b"\x00\x00")

    en_vsize = len(en_pool)
    en_rsize = align_up(en_vsize, file_align)
    en_padded = bytes(en_pool) + b"\x00" * (en_rsize - en_vsize)

    # Verify space for a new 40-byte section header before first section raw data
    new_sec_hdr_off = sec_tbl_off + nsec * 40
    first_raw = min(struct.unpack_from("<I", data, sec_tbl_off + i * 40 + 20)[0] for i in range(nsec))
    if new_sec_hdr_off + 40 > first_raw:
        raise ValueError("No room in PE header for .en section")

    # Write new .en section header (INITIALIZED_DATA | MEM_READ = 0x40000040)
    struct.pack_into("<8sIIIIIIHHI", data, new_sec_hdr_off,
                     b".en\x00\x00\x00\x00\x00", en_vsize, new_va, en_rsize, new_raw,
                     0, 0, 0, 0, 0x40000040)
    # Update NumberOfSections and SizeOfImage
    struct.pack_into("<H", data, pe_off + 6, nsec + 1)
    new_img_size = align_up(new_va + en_vsize, sec_align)
    struct.pack_into("<I", data, opt_off + 56, new_img_size)

    # Retarget 32-bit immediate VA occurrences inside .text
    text_ro, text_rsz, _ = sec_map[b".text"]
    patched_refs = 0
    for orig_va, new_target_va in va_map.items():
        pat = struct.pack("<I", orig_va)
        rep = struct.pack("<I", new_target_va)
        pos = text_ro
        end = text_ro + text_rsz
        while True:
            idx = data.find(pat, pos, end)
            if idx < 0:
                break
            data[idx : idx + 4] = rep
            patched_refs += 1
            pos = idx + 4
        # Also retarget 4-byte aligned pointers in .rdata/.data when explicitly whitelisted
        if orig_va in ptr_table_vas:
            for sec_nm in (b".rdata", b".data"):
                if sec_nm not in sec_map:
                    continue
                sro, srsz, _ = sec_map[sec_nm]
                for off in range(sro, sro + (srsz // 4) * 4, 4):
                    if data[off : off + 4] == pat:
                        data[off : off + 4] = rep
                        patched_refs += 1

    # Pad file to new_raw and append .en section
    if len(data) < new_raw:
        data.extend(b"\x00" * (new_raw - len(data)))
    data.extend(en_padded)
    return bytes(data), patched_refs


def patch_dlgtemplateex(
    pe_bytes: bytes,
    dlg_raw_off: int,
    dlg_orig_size: int,
    rsrc_entry_off: int,
    title: str | None = None,
    font: str | None = None,
    control_map: dict[str, str] | None = None,
) -> bytes:
    """Rebuild a Win32 DLGTEMPLATEEX resource in place with localized title/font/control labels.
    Verifies the rebuilt template fits within dlg_orig_size and updates IMAGE_RESOURCE_DATA_ENTRY.Size.
    """
    control_map = control_map or {}
    d = pe_bytes[dlg_raw_off : dlg_raw_off + dlg_orig_size]
    ver, sig, helpid, exstyle, style, cdit, x, y, cx, cy = struct.unpack_from("<HHIIIHHHHH", d, 0)
    if ver != 1 or sig != 0xFFFF:
        raise ValueError(f"Not a DLGTEMPLATEEX at {dlg_raw_off:#x}")

    def read_sz_or_ord(buf: bytes, pos: int) -> tuple[tuple[str, object], int]:
        v = struct.unpack_from("<H", buf, pos)[0]
        if v == 0:
            return ("none", None), pos + 2
        if v == 0xFFFF:
            return ("ord", struct.unpack_from("<H", buf, pos + 2)[0]), pos + 4
        end = pos
        while buf[end : end + 2] != b"\x00\x00":
            end += 2
        return ("str", buf[pos:end].decode("utf-16le")), end + 2

    def write_sz_or_ord(out: bytearray, kind: str, val: object) -> None:
        if kind == "none":
            out.extend(b"\x00\x00")
        elif kind == "ord":
            out.extend(struct.pack("<HH", 0xFFFF, int(val)))
        else:
            out.extend(str(val).encode("utf-16le") + b"\x00\x00")

    p = 26
    menu, p = read_sz_or_ord(d, p)
    wcls, p = read_sz_or_ord(d, p)
    wtitle, p = read_sz_or_ord(d, p)

    out = bytearray(d[:26])
    write_sz_or_ord(out, *menu)
    write_sz_or_ord(out, *wcls)
    if title is not None and wtitle[0] == "str":
        write_sz_or_ord(out, "str", title)
    else:
        write_sz_or_ord(out, *wtitle)

    if style & 0x40:  # DS_SETFONT
        font_hdr = d[p : p + 6]
        p += 6
        end = p
        while d[end : end + 2] != b"\x00\x00":
            end += 2
        orig_font = d[p:end].decode("utf-16le")
        p = end + 2
        out.extend(font_hdr)
        out.extend((font if font is not None else orig_font).encode("utf-16le") + b"\x00\x00")

    for _ in range(cdit):
        p = (p + 3) & ~3
        while len(out) % 4 != 0:
            out.append(0)
        out.extend(d[p : p + 24])
        p += 24
        ccls, p = read_sz_or_ord(d, p)
        ctitle, p = read_sz_or_ord(d, p)
        extra_sz = struct.unpack_from("<H", d, p)[0]
        extra = d[p + 2 : p + 2 + extra_sz]
        p += 2 + extra_sz
        write_sz_or_ord(out, *ccls)
        if ctitle[0] == "str" and ctitle[1] in control_map:
            write_sz_or_ord(out, "str", control_map[str(ctitle[1])])
        else:
            write_sz_or_ord(out, *ctitle)
        out.extend(struct.pack("<H", extra_sz))
        out.extend(extra)

    if len(out) > dlg_orig_size:
        raise ValueError(f"Rebuilt DLGTEMPLATEEX ({len(out)} B) exceeds original size ({dlg_orig_size} B)")

    buf = bytearray(pe_bytes)
    buf[dlg_raw_off : dlg_raw_off + len(out)] = out
    buf[dlg_raw_off + len(out) : dlg_raw_off + dlg_orig_size] = b"\x00" * (dlg_orig_size - len(out))
    # Update IMAGE_RESOURCE_DATA_ENTRY.Size (4 bytes after DataRVA)
    struct.pack_into("<I", buf, rsrc_entry_off + 4, len(out))
    return bytes(buf)


# ---------------------------------------------------------------------------
# 5. AGF (0x8101 RLE/LZ77 32-bit BGRA) Image Codec
# ---------------------------------------------------------------------------

def decode_agf(raw: bytes) -> tuple[bytes, int, int, bytes]:
    """Decode SoftHouseChara AGF v1 (fmt 0x8101) into (header_bytes, width, height, bgra_bytes)."""
    magic, ver, _fsz, hsz = struct.unpack_from("<4sIII", raw, 0)
    if magic != b"AGF\x00" or ver != 1:
        raise ValueError(f"Unsupported AGF header: magic={magic!r} ver={ver}")
    w, h = struct.unpack_from("<II", raw, 28)
    fmt = struct.unpack_from("<I", raw, 72)[0]
    if fmt != 0x8101:
        raise ValueError(f"Unsupported AGF format {fmt:#x}")
    out = bytearray(w * h * 4)
    opx = 0
    pos = hsz
    n = len(raw)
    while pos < n:
        hdr = struct.unpack_from("<I", raw, pos)[0]
        pos += 4
        op = hdr & 0xFF
        v24 = hdr >> 8
        if op == 1:
            nb = v24 * 4
            out[opx : opx + nb] = raw[pos : pos + nb]
            pos += nb
            opx += nb
        elif op == 2:
            px = raw[pos : pos + 4]
            pos += 4
            nb = v24 * 4
            out[opx : opx + nb] = px * v24
            opx += nb
        elif op == 3:
            rep = v24 & 0xFF
            plen = v24 >> 8
            pat = raw[pos : pos + plen * 4]
            pos += plen * 4
            nb = plen * rep * 4
            out[opx : opx + nb] = pat * rep
            opx += nb
        elif op == 4:
            dist_px = v24 & 0xFFF
            cnt = v24 >> 12
            if cnt > dist_px:
                raise ValueError(
                    f"Overlapping AGF op=4 (cnt={cnt} > dist={dist_px}) at {pos - 4:#x}: "
                    "PgsvTd.dll uses memmove and corrupts overlapping copies"
                )
            dist = dist_px * 4
            src = opx - dist
            out[opx : opx + cnt * 4] = out[src : src + cnt * 4]
            opx += cnt * 4
        elif op == 0:
            break
        else:
            raise ValueError(f"Unknown AGF op {op:#x} at {pos - 4:#x}")
    if opx != w * h * 4:
        raise ValueError(f"AGF pixel count mismatch: {opx} != {w * h * 4}")
    return raw[:hsz], w, h, bytes(out)


def encode_agf(orig_hdr: bytes, bgra: bytes) -> bytes:
    """Encode 32-bit BGRA pixels into compact valid AGF v1 (fmt 0x8101)
    using RLE (op=2), LZ77 lookback (op=4, including scanline-back dist=width),
    and RAW (op=1) for minimal up110.vfs footprint.
    """
    hdr = bytearray(orig_hdr)
    w = struct.unpack_from("<I", orig_hdr, 28)[0]
    total_px = len(bgra) // 4
    # Unpack pixels as tuple of uint32 for fast Python equality/hashing
    pxs = struct.unpack(f"<{total_px}I", bgra)
    out = bytearray()
    raw_start = -1
    last_pos: dict[int, int] = {}

    def flush_raw(end_idx: int) -> None:
        nonlocal raw_start
        if raw_start >= 0:
            raw_len = end_idx - raw_start
            out.extend(struct.pack("<I", 1 | (raw_len << 8)))
            out.extend(bgra[raw_start * 4 : end_idx * 4])
            raw_start = -1

    i = 0
    while i < total_px:
        p = pxs[i]
        # 1. Measure RLE run (op=2: 8 bytes total, beats RAW whenever run >= 2)
        rle_end = i + 1
        rle_lim = min(total_px, i + 0xFFFFFF)
        while rle_end < rle_lim and pxs[rle_end] == p:
            rle_end += 1
        rle_len = rle_end - i

        # 2. Measure LZ77 match (op=4: 4 bytes total, beats RAW whenever len >= 2, beats RLE when len > rle_len)
        # CRITICAL: PgsvTd.dll executes op=4 via memmove(dst, dst - dist*4, cnt*4), so cnt MUST be <= dist
        # (non-overlapping). Any cnt > dist causes backward memmove from uninitialized 0x00000000 pixels!
        best_lz_len = 0
        best_lz_dist = 0
        # Candidate A: exact 1 scanline back (dist == w, very common in UI gradients/borders)
        if 2 <= w <= 4095 and i >= w and pxs[i - w] == p:
            src = i - w
            lz_lim_a = min(total_px, i + min(4095, w))
            k = 1
            while i + k < lz_lim_a and pxs[src + k] == pxs[i + k]:
                k += 1
            best_lz_len = k
            best_lz_dist = w
        # Candidate B: most recent occurrence of 2-pixel pair within 4095 pixels
        if i + 1 < total_px:
            pair = (p << 32) | pxs[i + 1]
            prev = last_pos.get(pair)
            if prev is not None:
                dist = i - prev
                if 2 <= dist <= 4095 and dist != best_lz_dist:
                    lz_lim_b = min(total_px, i + min(4095, dist))
                    k = 2
                    while i + k < lz_lim_b and pxs[prev + k] == pxs[i + k]:
                        k += 1
                    if k > best_lz_len:
                        best_lz_len = k
                        best_lz_dist = dist

        # Pick best token (if in a RAW run, switching costs 4B header; op=4 saves bytes at len>=2, op=2 at len>=3 or len>=2 when not in RAW)
        use_lz = best_lz_len >= 2 and (best_lz_len >= rle_len) and (best_lz_len >= 2 if raw_start < 0 else best_lz_len >= 3)
        use_rle = (not use_lz) and (rle_len >= 2 if raw_start < 0 else rle_len >= 3)

        if use_lz:
            flush_raw(i)
            out.extend(struct.pack("<I", 4 | (best_lz_dist << 8) | (best_lz_len << 20)))
            # Index boundary pair
            if i + 1 < total_px:
                last_pos[(p << 32) | pxs[i + 1]] = i
            i += best_lz_len
        elif use_rle:
            flush_raw(i)
            out.extend(struct.pack("<I", 2 | (rle_len << 8)))
            out.extend(bgra[i * 4 : i * 4 + 4])
            if i + 1 < total_px:
                last_pos[(p << 32) | pxs[i + 1]] = i
            i += rle_len
        else:
            if raw_start < 0:
                raw_start = i
            elif i - raw_start >= 0xFFFFFF:
                flush_raw(i)
                raw_start = i
            if i + 1 < total_px:
                last_pos[(p << 32) | pxs[i + 1]] = i
            i += 1

    flush_raw(total_px)
    struct.pack_into("<I", hdr, 8, len(hdr) + len(out))
    return bytes(hdr) + bytes(out)


# ---------------------------------------------------------------------------
# Self-Test: 100% lossless round-trip across up110.vfs, all 81 .box, all 40 .obj
# ---------------------------------------------------------------------------

def self_test(game_dir: Path = DEFAULT_GAME_DIR) -> None:
    arg_counts = load_arg_counts(game_dir / "BunnyDRM.exe")

    # 1. VFS round-trip on up110.vfs
    orig_vfs = (game_dir / "up110.vfs").read_bytes()
    entries = read_vfs(game_dir / "up110.vfs")
    tmp_vfs = Path("/home/ryan/Projects/bunny-black-en/work/_selftest_up110.vfs")
    write_vfs(entries, tmp_vfs)
    rebuilt_vfs = tmp_vfs.read_bytes()
    tmp_vfs.unlink()
    assert rebuilt_vfs == orig_vfs, f"VFS mismatch: {len(rebuilt_vfs)} vs {len(orig_vfs)}"
    print(f"[PASS] VFS v2.00 byte-for-byte round-trip: up110.vfs ({len(entries)} files, {len(orig_vfs)} B)")

    # 2. AOIMY01 + bytecode AST round-trip across ALL 81 .box files / 667 sub-scripts
    box_entries = read_vfs(game_dir / "box.vfs")
    sub_count = 0
    for be in box_entries:
        unk, subs = read_aoimy(be.data)
        rebuilt_subs = []
        for s in subs:
            insns = disassemble_script(s.data, arg_counts)
            re_dec = assemble_script(insns, len(s.data))
            assert re_dec == s.data, f"Bytecode mismatch in {be.name}/{s.name}"
            rebuilt_subs.append(AoiMySubScript(name=s.name, raw_name=s.raw_name, data=re_dec))
            sub_count += 1
        re_box = write_aoimy(unk, rebuilt_subs)
        assert re_box == be.data, f"AOIMY01 container mismatch in {be.name}"
    print(f"[PASS] AOIMY01 + full bytecode AST byte-for-byte round-trip: {len(box_entries)} .box files, {sub_count} sub-scripts")

    # 3. .obj semantic + structural round-trip across ALL 40 .obj tables
    obj_entries = read_vfs(game_dir / "obj.vfs")
    up110_map = {e.name: e for e in entries}
    obj_entries.append(up110_map["misOld.obj"])
    exact_cnt = 0
    for oe in obj_entries:
        t1 = read_obj(oe.data)
        re_raw = write_obj(t1)
        t2 = read_obj(re_raw)
        assert t1.cols == t2.cols and t1.rows == t2.rows and t1.schema == t2.schema and t1.grid == t2.grid, f".obj semantic mismatch in {oe.name}"
        if re_raw == oe.data:
            exact_cnt += 1
    print(f"[PASS] .obj table round-trip: {len(obj_entries)}/40 semantic 100% identical ({exact_cnt}/40 byte-for-byte identical)")


if __name__ == "__main__":
    self_test()
