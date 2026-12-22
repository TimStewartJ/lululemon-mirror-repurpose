#!/usr/bin/env python3
"""Extract kernel module ABI metadata from an AArch64 .ko or unit system.tar.

Pure-Python, clean-room ELF64/DWARF parser with no external binary dependencies
and no unit-specific constants. Reads an AArch64 Linux kernel module (.ko) or a
unit system.tar containing pronto_wlan.ko and emits JSON describing:

  - arch ("aarch64")
  - vermagic and kernel_release
  - module_layout CRC and all __versions symbol CRCs
  - struct module size and key field offsets (name, init, exit) from ELF
    (.gnu.linkonce.this_module + .rela.gnu.linkonce.this_module) and/or DWARF
    (.debug_info) when present.

Usage:
  extract_abi.py INPUT [--member PATH] [--output PATH]
"""

import argparse
import json
import os
import re
import struct
import sys
import tarfile

ELF_MAGIC = b"\x7fELF"
ELFCLASS64 = 2
ELFDATA2LSB = 1
ET_REL = 1
EM_AARCH64 = 183

R_AARCH64_ABS64 = 257
R_AARCH64_ABS32 = 258

SHT_SYMTAB = 2
SHT_RELA = 4

MODVERSION_ENTRY_SIZE = 64  # LP64: 8-byte unsigned long crc + 56-byte name
MODULE_NAME_RE = re.compile(rb"^[A-Za-z0-9_.-]+$")

PREFERRED_TAR_MEMBERS = (
    "system/lib/modules/pronto/pronto_wlan.ko",
    "./system/lib/modules/pronto/pronto_wlan.ko",
)

# DWARF constants (v2-v4)
DW_TAG_member = 0x0D
DW_TAG_structure_type = 0x13

DW_AT_name = 0x03
DW_AT_byte_size = 0x0B
DW_AT_data_member_location = 0x38

DW_FORM_addr = 0x01
DW_FORM_block2 = 0x03
DW_FORM_block4 = 0x04
DW_FORM_data2 = 0x05
DW_FORM_data4 = 0x06
DW_FORM_data8 = 0x07
DW_FORM_string = 0x08
DW_FORM_block = 0x09
DW_FORM_block1 = 0x0A
DW_FORM_data1 = 0x0B
DW_FORM_flag = 0x0C
DW_FORM_sdata = 0x0D
DW_FORM_strp = 0x0E
DW_FORM_udata = 0x0F
DW_FORM_ref_addr = 0x10
DW_FORM_ref1 = 0x11
DW_FORM_ref2 = 0x12
DW_FORM_ref4 = 0x13
DW_FORM_ref8 = 0x14
DW_FORM_ref_udata = 0x15
DW_FORM_indirect = 0x16
DW_FORM_sec_offset = 0x17
DW_FORM_exprloc = 0x18
DW_FORM_flag_present = 0x19
DW_FORM_ref_sig8 = 0x20

DW_OP_plus_uconst = 0x23


class AbiError(Exception):
    """Raised when an input is not a valid AArch64 modversions kernel module."""


def _read_cstr(buf, offset):
    if offset < 0 or offset >= len(buf):
        raise AbiError(f"string table offset out of bounds: {offset}")
    end = buf.find(b"\x00", offset)
    if end == -1:
        end = len(buf)
    return buf[offset:end].decode("ascii", errors="replace")


def _parse_elf64_sections(data):
    """Validate an AArch64 ELF64 little-endian relocatable file and return sections."""
    if len(data) < 64 or data[:4] != ELF_MAGIC:
        raise AbiError("input is not an ELF file")

    ei_class = data[4]
    ei_data = data[5]
    if ei_class != ELFCLASS64:
        raise AbiError(f"expected 64-bit ELF (ELFCLASS64), got class {ei_class}")
    if ei_data != ELFDATA2LSB:
        raise AbiError(f"expected little-endian ELF (ELFDATA2LSB), got data encoding {ei_data}")

    e_type, e_machine = struct.unpack_from("<HH", data, 16)
    if e_machine != EM_AARCH64:
        raise AbiError(f"expected AArch64 ELF (e_machine={EM_AARCH64}), got {e_machine}")
    if e_type != ET_REL:
        raise AbiError(f"expected relocatable kernel module (ET_REL={ET_REL}), got type {e_type}")

    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", data, 58)
    if e_shoff == 0 or e_shnum == 0 or e_shentsize < 64:
        raise AbiError("ELF file has no valid section header table")
    if e_shoff + e_shnum * e_shentsize > len(data):
        raise AbiError("ELF section header table extends past end of file")
    if e_shstrndx >= e_shnum:
        raise AbiError("ELF section header string table index out of range")

    raw_sections = []
    for idx in range(e_shnum):
        hdr_off = e_shoff + idx * e_shentsize
        (
            sh_name,
            sh_type,
            sh_flags,
            sh_addr,
            sh_offset,
            sh_size,
            sh_link,
            sh_info,
            sh_addralign,
            sh_entsize,
        ) = struct.unpack_from("<IIQQQQIIQQ", data, hdr_off)
        raw_sections.append(
            {
                "index": idx,
                "name_off": sh_name,
                "type": sh_type,
                "flags": sh_flags,
                "addr": sh_addr,
                "offset": sh_offset,
                "size": sh_size,
                "link": sh_link,
                "info": sh_info,
                "addralign": sh_addralign,
                "entsize": sh_entsize,
            }
        )

    shstr = raw_sections[e_shstrndx]
    shstr_end = shstr["offset"] + shstr["size"]
    if shstr_end > len(data):
        raise AbiError("ELF .shstrtab extends past end of file")
    shstr_bytes = data[shstr["offset"]:shstr_end]

    by_name = {}
    for sec in raw_sections:
        sec["name"] = _read_cstr(shstr_bytes, sec["name_off"])
        # SHT_NOBITS (8) occupies no file bytes.
        if sec["type"] != 8 and sec["offset"] + sec["size"] > len(data):
            raise AbiError(f"ELF section {sec['name']!r} extends past end of file")
        if sec["name"]:
            by_name[sec["name"]] = sec

    return raw_sections, by_name


def _section_bytes(data, sec):
    return data[sec["offset"]:sec["offset"] + sec["size"]]


def _parse_modinfo(data, by_name):
    if ".modinfo" not in by_name:
        raise AbiError("kernel module is missing .modinfo section")
    raw = _section_bytes(data, by_name[".modinfo"])
    entries = {}
    for item in raw.split(b"\x00"):
        if not item:
            continue
        if b"=" in item:
            key, value = item.split(b"=", 1)
            k = key.decode("ascii", errors="replace")
            v = value.decode("ascii", errors="replace")
            entries.setdefault(k, []).append(v)

    vermagics = entries.get("vermagic")
    if not vermagics or not vermagics[0].strip():
        raise AbiError("kernel module .modinfo is missing vermagic")
    vermagic = vermagics[0].strip()
    tokens = vermagic.split()
    if "aarch64" not in tokens:
        raise AbiError(f"vermagic does not indicate aarch64: {vermagic!r}")
    if "modversions" not in tokens:
        raise AbiError(f"kernel module lacks modversions in vermagic: {vermagic!r}")
    return vermagic, tokens[0]


def _parse_versions(data, by_name):
    if "__versions" not in by_name:
        raise AbiError("kernel module lacks __versions section (modversions disabled)")
    raw = _section_bytes(data, by_name["__versions"])
    if len(raw) == 0 or len(raw) % MODVERSION_ENTRY_SIZE != 0:
        raise AbiError(
            f"__versions section size ({len(raw)}) is not a positive multiple of "
            f"{MODVERSION_ENTRY_SIZE}"
        )

    versions = {}
    for pos in range(0, len(raw), MODVERSION_ENTRY_SIZE):
        crc = struct.unpack_from("<Q", raw, pos)[0]
        sym_raw = raw[pos + 8:pos + MODVERSION_ENTRY_SIZE].split(b"\x00", 1)[0]
        sym = sym_raw.decode("ascii", errors="replace")
        if not sym:
            raise AbiError(f"empty symbol name in __versions at byte offset {pos}")
        if crc > 0xFFFFFFFF:
            raise AbiError(f"unexpected >32-bit CRC 0x{crc:x} for symbol {sym!r}")
        versions[sym] = f"0x{crc:08x}"

    if "module_layout" not in versions:
        raise AbiError("__versions section does not contain module_layout CRC")
    return versions


def _resolve_symtab(data, raw_sections, symtab_index):
    if symtab_index >= len(raw_sections):
        raise AbiError(f"symbol table section index {symtab_index} out of range")
    symtab = raw_sections[symtab_index]
    if symtab["type"] != SHT_SYMTAB:
        raise AbiError(f"section {symtab_index} is not SHT_SYMTAB")
    if symtab["link"] >= len(raw_sections):
        raise AbiError("symtab sh_link string table index out of range")
    strtab = raw_sections[symtab["link"]]
    sym_bytes = _section_bytes(data, symtab)
    str_bytes = _section_bytes(data, strtab)
    entsize = symtab["entsize"] or 24
    count = len(sym_bytes) // entsize

    def symbol_name(sym_idx):
        if sym_idx >= count:
            return ""
        st_name, st_info, _st_other, st_shndx, _st_value, _st_size = struct.unpack_from(
            "<IBBHQQ", sym_bytes, sym_idx * entsize
        )
        if st_name != 0:
            return _read_cstr(str_bytes, st_name)
        # STT_SECTION (3): fall back to section name.
        if (st_info & 0x0F) == 3 and st_shndx < len(raw_sections):
            return raw_sections[st_shndx]["name"]
        return ""

    return symbol_name


def _extract_struct_module_from_elf(data, raw_sections, by_name):
    if ".gnu.linkonce.this_module" not in by_name:
        return None
    tm = by_name[".gnu.linkonce.this_module"]
    tm_bytes = _section_bytes(data, tm)
    if len(tm_bytes) == 0:
        return None

    result = {"size": len(tm_bytes)}

    # Locate the NUL-terminated module name string inside this_module.
    pos = 0
    while pos < len(tm_bytes):
        if tm_bytes[pos] != 0:
            end = tm_bytes.find(b"\x00", pos)
            if end != -1 and end > pos:
                cand = tm_bytes[pos:end]
                if MODULE_NAME_RE.match(cand):
                    result["name_offset"] = pos
                    break
            pos = end + 1 if end != -1 else len(tm_bytes)
        else:
            pos += 1

    # Locate init and exit function pointer offsets via RELA relocations.
    rela_sec = by_name.get(".rela.gnu.linkonce.this_module")
    if rela_sec is not None and rela_sec["type"] == SHT_RELA:
        sym_name = _resolve_symtab(data, raw_sections, rela_sec["link"])
        rela_bytes = _section_bytes(data, rela_sec)
        entsize = rela_sec["entsize"] or 24
        for off in range(0, len(rela_bytes), entsize):
            if off + 24 > len(rela_bytes):
                break
            r_offset, r_info, _r_addend = struct.unpack_from("<QQq", rela_bytes, off)
            target = sym_name(r_info >> 32)
            if target in ("init_module", ".init.text"):
                result["init_offset"] = r_offset
            elif target in ("cleanup_module", ".exit.text"):
                result["exit_offset"] = r_offset

    return result


# --- Minimal pure-Python DWARF v2-v4 reader for struct module ---

def _read_uleb128(buf, pos):
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise AbiError("truncated ULEB128 in DWARF data")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if (byte & 0x80) == 0:
            return result, pos
        shift += 7


def _read_sleb128(buf, pos):
    result = 0
    shift = 0
    while True:
        if pos >= len(buf):
            raise AbiError("truncated SLEB128 in DWARF data")
        byte = buf[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        shift += 7
        if (byte & 0x80) == 0:
            if byte & 0x40:
                result |= -(1 << shift)
            return result, pos


def _apply_debug_info_relas(data, by_name):
    """Apply AArch64 ABS32/ABS64 addends from .rela.debug_info onto a copy of .debug_info."""
    buf = bytearray(_section_bytes(data, by_name[".debug_info"]))
    rela = by_name.get(".rela.debug_info")
    if rela is None or rela["type"] != SHT_RELA:
        return bytes(buf)
    rela_bytes = _section_bytes(data, rela)
    entsize = rela["entsize"] or 24
    for off in range(0, len(rela_bytes), entsize):
        if off + 24 > len(rela_bytes):
            break
        r_offset, r_info, r_addend = struct.unpack_from("<QQq", rela_bytes, off)
        r_type = r_info & 0xFFFFFFFF
        if r_type == R_AARCH64_ABS32 and r_offset + 4 <= len(buf):
            struct.pack_into("<I", buf, r_offset, r_addend & 0xFFFFFFFF)
        elif r_type == R_AARCH64_ABS64 and r_offset + 8 <= len(buf):
            struct.pack_into("<Q", buf, r_offset, r_addend & 0xFFFFFFFFFFFFFFFF)
    return bytes(buf)


def _parse_abbrev_table(abbrev_bytes, start_offset):
    table = {}
    pos = start_offset
    while pos < len(abbrev_bytes):
        code, pos = _read_uleb128(abbrev_bytes, pos)
        if code == 0:
            break
        tag, pos = _read_uleb128(abbrev_bytes, pos)
        if pos >= len(abbrev_bytes):
            break
        has_children = abbrev_bytes[pos] != 0
        pos += 1
        attrs = []
        while pos < len(abbrev_bytes):
            at_name, pos = _read_uleb128(abbrev_bytes, pos)
            at_form, pos = _read_uleb128(abbrev_bytes, pos)
            if at_name == 0 and at_form == 0:
                break
            attrs.append((at_name, at_form))
        table[code] = (tag, has_children, attrs)
    return table


def _read_dwarf_form(buf, pos, form, addr_size, dwarf_offset_size, debug_str, cu_version):
    if form == DW_FORM_indirect:
        actual_form, pos = _read_uleb128(buf, pos)
        return _read_dwarf_form(
            buf, pos, actual_form, addr_size, dwarf_offset_size, debug_str, cu_version
        )
    if form == DW_FORM_addr:
        val = int.from_bytes(buf[pos:pos + addr_size], "little")
        return val, pos + addr_size
    if form in (DW_FORM_data1, DW_FORM_ref1, DW_FORM_flag):
        return buf[pos], pos + 1
    if form in (DW_FORM_data2, DW_FORM_ref2):
        return struct.unpack_from("<H", buf, pos)[0], pos + 2
    if form in (DW_FORM_data4, DW_FORM_ref4):
        return struct.unpack_from("<I", buf, pos)[0], pos + 4
    if form in (DW_FORM_data8, DW_FORM_ref8, DW_FORM_ref_sig8):
        return struct.unpack_from("<Q", buf, pos)[0], pos + 8
    if form == DW_FORM_udata or form == DW_FORM_ref_udata:
        return _read_uleb128(buf, pos)
    if form == DW_FORM_sdata:
        return _read_sleb128(buf, pos)
    if form == DW_FORM_flag_present:
        return True, pos
    if form == DW_FORM_sec_offset:
        val = int.from_bytes(buf[pos:pos + dwarf_offset_size], "little")
        return val, pos + dwarf_offset_size
    if form == DW_FORM_ref_addr:
        size = addr_size if cu_version == 2 else dwarf_offset_size
        val = int.from_bytes(buf[pos:pos + size], "little")
        return val, pos + size
    if form == DW_FORM_string:
        end = buf.find(b"\x00", pos)
        if end == -1:
            end = len(buf)
        return buf[pos:end].decode("ascii", errors="replace"), end + 1
    if form == DW_FORM_strp:
        str_off = int.from_bytes(buf[pos:pos + dwarf_offset_size], "little")
        val = _read_cstr(debug_str, str_off) if str_off < len(debug_str) else ""
        return val, pos + dwarf_offset_size
    if form == DW_FORM_block1:
        n = buf[pos]
        return buf[pos + 1:pos + 1 + n], pos + 1 + n
    if form == DW_FORM_block2:
        n = struct.unpack_from("<H", buf, pos)[0]
        return buf[pos + 2:pos + 2 + n], pos + 2 + n
    if form == DW_FORM_block4:
        n = struct.unpack_from("<I", buf, pos)[0]
        return buf[pos + 4:pos + 4 + n], pos + 4 + n
    if form in (DW_FORM_block, DW_FORM_exprloc):
        n, pos = _read_uleb128(buf, pos)
        return buf[pos:pos + n], pos + n
    return None, None


def _decode_member_offset(raw_val):
    if isinstance(raw_val, int):
        return raw_val
    if isinstance(raw_val, (bytes, bytearray)) and raw_val:
        if raw_val[0] == DW_OP_plus_uconst:
            offset, _ = _read_uleb128(raw_val, 1)
            return offset
    return None


def _extract_struct_module_from_dwarf(data, by_name):
    if ".debug_info" not in by_name or ".debug_abbrev" not in by_name:
        return None
    debug_info = _apply_debug_info_relas(data, by_name)
    debug_abbrev = _section_bytes(data, by_name[".debug_abbrev"])
    debug_str = _section_bytes(data, by_name[".debug_str"]) if ".debug_str" in by_name else b""

    abbrev_cache = {}
    pos = 0
    while pos + 11 <= len(debug_info):
        unit_len = struct.unpack_from("<I", debug_info, pos)[0]
        pos += 4
        if unit_len == 0xFFFFFFFF:
            if pos + 8 > len(debug_info):
                break
            unit_len = struct.unpack_from("<Q", debug_info, pos)[0]
            pos += 8
            dwarf_off_size = 8
        else:
            dwarf_off_size = 4

        cu_end = pos + unit_len
        if unit_len == 0 or cu_end > len(debug_info):
            break

        version = struct.unpack_from("<H", debug_info, pos)[0]
        pos += 2
        if version not in (2, 3, 4):
            pos = cu_end
            continue

        abbrev_off = int.from_bytes(debug_info[pos:pos + dwarf_off_size], "little")
        pos += dwarf_off_size
        addr_size = debug_info[pos]
        pos += 1

        if abbrev_off not in abbrev_cache:
            abbrev_cache[abbrev_off] = _parse_abbrev_table(debug_abbrev, abbrev_off)
        abbrevs = abbrev_cache[abbrev_off]

        depth = 0
        in_module_depth = None
        found = None
        aborted = False

        while pos < cu_end:
            code, pos = _read_uleb128(debug_info, pos)
            if code == 0:
                depth = max(0, depth - 1)
                if in_module_depth is not None and depth < in_module_depth:
                    return found
                continue
            entry = abbrevs.get(code)
            if entry is None:
                aborted = True
                break
            tag, has_children, attrs = entry
            parsed_attrs = {}
            for at_name, at_form in attrs:
                val, next_pos = _read_dwarf_form(
                    debug_info, pos, at_form, addr_size, dwarf_off_size, debug_str, version
                )
                if next_pos is None:
                    aborted = True
                    break
                pos = next_pos
                if at_name in (DW_AT_name, DW_AT_byte_size, DW_AT_data_member_location):
                    parsed_attrs[at_name] = val
            if aborted:
                break

            if (
                in_module_depth is None
                and tag == DW_TAG_structure_type
                and parsed_attrs.get(DW_AT_name) == "module"
                and isinstance(parsed_attrs.get(DW_AT_byte_size), int)
            ):
                found = {"size": parsed_attrs[DW_AT_byte_size]}
                if has_children:
                    in_module_depth = depth + 1
                else:
                    return found
            elif in_module_depth is not None and depth == in_module_depth and tag == DW_TAG_member:
                member_name = parsed_attrs.get(DW_AT_name)
                if member_name in ("name", "init", "exit") and DW_AT_data_member_location in parsed_attrs:
                    off = _decode_member_offset(parsed_attrs[DW_AT_data_member_location])
                    if off is not None:
                        found[f"{member_name}_offset"] = off

            if has_children:
                depth += 1

        if found is not None:
            return found
        pos = cu_end

    return None


def _merge_struct_module(elf_info, dwarf_info):
    if elf_info is None and dwarf_info is None:
        return None
    if elf_info is not None and dwarf_info is None:
        return {**elf_info, "source": "elf"}
    if elf_info is None and dwarf_info is not None:
        return {**dwarf_info, "source": "dwarf"}

    merged = {"source": "elf+dwarf"}
    for key in ("size", "name_offset", "init_offset", "exit_offset"):
        ev = elf_info.get(key)
        dv = dwarf_info.get(key)
        if ev is not None and dv is not None and ev != dv:
            raise AbiError(
                f"struct module {key} mismatch between ELF ({ev}) and DWARF ({dv})"
            )
        if dv is not None:
            merged[key] = dv
        elif ev is not None:
            merged[key] = ev
    return merged


def extract_abi_from_bytes(data, source_name="<memory>"):
    """Parse an AArch64 .ko module in memory and return an ABI metadata dict."""
    raw_sections, by_name = _parse_elf64_sections(data)
    vermagic, kernel_release = _parse_modinfo(data, by_name)
    versions = _parse_versions(data, by_name)
    elf_mod = _extract_struct_module_from_elf(data, raw_sections, by_name)
    dwarf_mod = _extract_struct_module_from_dwarf(data, by_name)
    struct_module = _merge_struct_module(elf_mod, dwarf_mod)

    return {
        "schema": "silvering-root-abi/1",
        "source": source_name,
        "arch": "aarch64",
        "vermagic": vermagic,
        "kernel_release": kernel_release,
        "module_layout_crc": versions["module_layout"],
        "struct_module": struct_module,
        "versions": versions,
    }


def _select_tar_member(tar, requested_member=None):
    members = [m for m in tar.getmembers() if m.isfile()]
    by_name = {m.name: m for m in members}
    if requested_member:
        candidates = (requested_member, requested_member.lstrip("./"), "./" + requested_member.lstrip("./"))
        for cand in candidates:
            if cand in by_name:
                return by_name[cand]
        raise AbiError(f"member {requested_member!r} not found in archive")

    for preferred in PREFERRED_TAR_MEMBERS:
        if preferred in by_name:
            return by_name[preferred]

    pronto = [m for m in members if os.path.basename(m.name) == "pronto_wlan.ko"]
    if pronto:
        return pronto[0]

    ko_names = [m.name for m in members if m.name.endswith(".ko")]
    if ko_names:
        raise AbiError(
            f"pronto_wlan.ko not found in archive; pass --member explicitly "
            f"(available .ko members: {', '.join(sorted(ko_names)[:5])})"
        )
    raise AbiError("no kernel modules (.ko) found in archive")


def extract_abi(input_path, member=None):
    """Extract ABI metadata from a .ko file or a unit system.tar archive."""
    if not os.path.isfile(input_path):
        raise AbiError(f"input file does not exist: {input_path}")

    with open(input_path, "rb") as f:
        head = f.read(4)

    if head == ELF_MAGIC:
        if member is not None:
            raise AbiError("--member is only valid when INPUT is a tar archive")
        with open(input_path, "rb") as f:
            data = f.read()
        return extract_abi_from_bytes(data, source_name=os.path.basename(input_path))

    if tarfile.is_tarfile(input_path):
        try:
            with tarfile.open(input_path, "r:*") as tar:
                chosen = _select_tar_member(tar, requested_member=member)
                extracted = tar.extractfile(chosen)
                if extracted is None:
                    raise AbiError(f"cannot read tar member {chosen.name!r}")
                data = extracted.read()
                return extract_abi_from_bytes(data, source_name=chosen.name)
        except tarfile.TarError as exc:
            raise AbiError(f"invalid tar archive: {exc}") from exc

    raise AbiError("input is neither an ELF kernel module (.ko) nor a tar archive")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Extract AArch64 kernel module ABI metadata from a .ko or unit system.tar."
    )
    parser.add_argument("input", help="Path to pronto_wlan.ko (or any AArch64 .ko) or unit system.tar")
    parser.add_argument("--member", help="Tar member path when INPUT is a tar archive")
    parser.add_argument("--output", "-o", help="Write JSON output to file instead of stdout")
    args = parser.parse_args(argv)

    try:
        abi = extract_abi(args.input, member=args.member)
    except (AbiError, OSError) as exc:
        print(f"extract_abi: {exc}", file=sys.stderr)
        return 1

    encoded = json.dumps(abi, indent=2, sort_keys=False) + "\n"
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(encoded)
    else:
        sys.stdout.write(encoded)
    return 0


if __name__ == "__main__":
    sys.exit(main())
