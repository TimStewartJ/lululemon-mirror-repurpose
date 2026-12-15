import contextlib
import importlib.util
import io
import json
import pathlib
import struct
import sys
import tarfile
import tempfile
import unittest

REPO = pathlib.Path(__file__).resolve().parents[2]


def _load_extract_abi():
    path = REPO / "silvering" / "opt-in" / "root" / "extract_abi.py"
    spec = importlib.util.spec_from_file_location("extract_abi", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["extract_abi"] = module
    spec.loader.exec_module(module)
    return module


def _load_build_module():
    path = REPO / "silvering" / "opt-in" / "root" / "build_module.py"
    spec = importlib.util.spec_from_file_location("build_module", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


extract_abi = _load_extract_abi()
build_module = _load_build_module()


def _uleb128(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _build_synthetic_dwarf_module(size, name_off, init_off, exit_off, use_rela=True):
    """Build minimal DWARF v4 .debug_info, .debug_abbrev, .debug_str (and optional .rela.debug_info)."""
    # String table
    strings = {}
    strtab = bytearray(b"\x00")

    def add_str(text):
        if text not in strings:
            strings[text] = len(strtab)
            strtab.extend(text.encode("ascii") + b"\x00")
        return strings[text]

    s_module = add_str("module")
    s_name = add_str("name")
    s_init = add_str("init")
    s_exit = add_str("exit")

    # Abbrev table:
    # 1: DW_TAG_compile_unit (0x11), has_children=1, no attrs
    # 2: DW_TAG_structure_type (0x13), has_children=1, DW_AT_name(strp), DW_AT_byte_size(data2)
    # 3: DW_TAG_member (0x0d), has_children=0, DW_AT_name(strp), DW_AT_data_member_location(data2)
    abbrev = bytearray()
    abbrev += _uleb128(1) + _uleb128(0x11) + b"\x01" + b"\x00\x00"
    abbrev += (
        _uleb128(2) + _uleb128(0x13) + b"\x01"
        + _uleb128(0x03) + _uleb128(0x0E)  # DW_AT_name, DW_FORM_strp
        + _uleb128(0x0B) + _uleb128(0x05)  # DW_AT_byte_size, DW_FORM_data2
        + b"\x00\x00"
    )
    abbrev += (
        _uleb128(3) + _uleb128(0x0D) + b"\x00"
        + _uleb128(0x03) + _uleb128(0x0E)  # DW_AT_name, DW_FORM_strp
        + _uleb128(0x38) + _uleb128(0x05)  # DW_AT_data_member_location, DW_FORM_data2
        + b"\x00\x00"
    )
    abbrev += b"\x00"

    relas = []  # (offset_in_debug_info, addend)
    body = bytearray()
    body += struct.pack("<HI", 4, 0) + b"\x08"  # version=4, abbrev_off=0, addr_size=8

    def emit_strp(str_off):
        if use_rela:
            # Header is 4 bytes (unit_length) before body.
            relas.append((4 + len(body), str_off))
            body.extend(struct.pack("<I", 0))
        else:
            body.extend(struct.pack("<I", str_off))

    # CU DIE
    body += _uleb128(1)
    # struct module DIE
    body += _uleb128(2)
    emit_strp(s_module)
    body += struct.pack("<H", size)
    # members
    for str_off, mem_off in ((s_name, name_off), (s_init, init_off), (s_exit, exit_off)):
        body += _uleb128(3)
        emit_strp(str_off)
        body += struct.pack("<H", mem_off)
    body += b"\x00"  # end struct module children
    body += b"\x00"  # end CU children

    debug_info = struct.pack("<I", len(body)) + bytes(body)
    rela_bytes = bytearray()
    for r_off, r_addend in relas:
        # r_info: sym=0, type=R_AARCH64_ABS32 (258)
        rela_bytes += struct.pack("<QQq", r_off, 258, r_addend)
    return debug_info, bytes(abbrev), bytes(strtab), bytes(rela_bytes)


def build_synthetic_ko(
    *,
    ei_class=2,
    ei_data=1,
    e_type=1,
    e_machine=183,
    vermagic="4.19.0-test SMP preempt mod_unload modversions aarch64",
    include_modinfo=True,
    versions=(("module_layout", 0x11223344), ("printk", 0x55667788)),
    include_versions=True,
    versions_raw=None,
    include_this_module=True,
    module_name="canary_test",
    struct_size=512,
    name_offset=24,
    init_offset=256,
    exit_offset=496,
    dwarf_spec=None,
    include_symtab=True,
    define_init_exit=False,
    undef_symbols=(),
    local_undef_symbols=(),
):
    """Build a minimal valid ELF64 relocatable .ko image with chosen sections."""
    # Section list: (name, sh_type, sh_flags, data, sh_link_name, sh_info_name, sh_entsize)
    sections = []

    if include_modinfo:
        parts = [b"license=GPL"]
        if vermagic is not None:
            parts.append(f"vermagic={vermagic}".encode("ascii"))
        modinfo_bytes = b"\x00".join(parts) + b"\x00"
        sections.append((".modinfo", 1, 2, modinfo_bytes, None, None, 0))

    if include_versions:
        if versions_raw is not None:
            ver_bytes = versions_raw
        else:
            ver_bytes = bytearray()
            for sym, crc in versions:
                name_bytes = sym.encode("ascii")
                ver_bytes += struct.pack("<Q", crc)
                ver_bytes += name_bytes.ljust(56, b"\x00")
            ver_bytes = bytes(ver_bytes)
        sections.append(("__versions", 1, 2, ver_bytes, None, None, 0))

    # Build .strtab and .symtab when needed for RELA / symbol tests
    strtab = bytearray(b"\x00")

    def add_sym_str(s):
        off = len(strtab)
        strtab.extend(s.encode("ascii") + b"\x00")
        return off

    init_exit_shndx = 1 if define_init_exit else 0
    symtab = bytearray(struct.pack("<IBBHQQ", 0, 0, 0, 0, 0, 0))  # STN_UNDEF
    init_sym_idx = 1
    symtab += struct.pack("<IBBHQQ", add_sym_str("init_module"), 0x12, 0, init_exit_shndx, 0, 0)
    exit_sym_idx = 2
    symtab += struct.pack("<IBBHQQ", add_sym_str("cleanup_module"), 0x12, 0, init_exit_shndx, 0, 0)
    for item in undef_symbols:
        if isinstance(item, tuple):
            sym_name, bind = item
        else:
            sym_name, bind = item, 1  # STB_GLOBAL
        symtab += struct.pack("<IBBHQQ", add_sym_str(sym_name), (bind << 4) | 0x0, 0, 0, 0, 0)
    for sym_name in local_undef_symbols:
        symtab += struct.pack("<IBBHQQ", add_sym_str(sym_name), 0x00, 0, 0, 0, 0)  # STB_LOCAL

    if include_this_module:
        tm = bytearray(struct_size)
        name_raw = module_name.encode("ascii") + b"\x00"
        tm[name_offset:name_offset + len(name_raw)] = name_raw
        sections.append((".gnu.linkonce.this_module", 1, 3, bytes(tm), None, None, 0))

        if include_symtab:
            rela_tm = bytearray()
            if init_offset is not None:
                rela_tm += struct.pack("<QQq", init_offset, (init_sym_idx << 32) | 257, 0)
            if exit_offset is not None:
                rela_tm += struct.pack("<QQq", exit_offset, (exit_sym_idx << 32) | 257, 0)
            sections.append((
                ".rela.gnu.linkonce.this_module", 4, 0x40, bytes(rela_tm),
                ".symtab", ".gnu.linkonce.this_module", 24,
            ))

    if dwarf_spec is not None:
        d_size, d_name, d_init, d_exit, use_rela = dwarf_spec
        d_info, d_abbrev, d_str, d_rela = _build_synthetic_dwarf_module(
            d_size, d_name, d_init, d_exit, use_rela=use_rela
        )
        sections.append((".debug_info", 1, 0, d_info, None, None, 0))
        if use_rela and include_symtab:
            sections.append((".rela.debug_info", 4, 0x40, d_rela, ".symtab", ".debug_info", 24))
        sections.append((".debug_abbrev", 1, 0, d_abbrev, None, None, 0))
        sections.append((".debug_str", 1, 0x30, d_str, None, None, 1))

    if include_symtab:
        sections.append((".strtab", 3, 0, bytes(strtab), None, None, 0))
        sections.append((".symtab", 2, 0, bytes(symtab), ".strtab", None, 24))

    # Build .shstrtab
    shstr = bytearray(b"\x00")
    sh_name_offs = {}
    for sec in sections:
        sh_name_offs[sec[0]] = len(shstr)
        shstr.extend(sec[0].encode("ascii") + b"\x00")
    sh_name_offs[".shstrtab"] = len(shstr)
    shstr.extend(b".shstrtab\x00")
    sections.append((".shstrtab", 3, 0, bytes(shstr), None, None, 0))

    # Section indices: 0 is SHT_NULL, then 1..N
    name_to_idx = {sec[0]: i + 1 for i, sec in enumerate(sections)}
    shstr_idx = name_to_idx[".shstrtab"]

    out = bytearray(64)  # placeholder for ELF64 header
    sh_entries = [struct.pack("<IIQQQQIIQQ", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0)]
    for name, sh_type, sh_flags, sec_data, link_name, info_name, entsize in sections:
        while len(out) % 8:
            out.append(0)
        offset = len(out)
        out.extend(sec_data)
        sh_link = name_to_idx[link_name] if link_name else 0
        sh_info = name_to_idx[info_name] if info_name else 0
        sh_entries.append(
            struct.pack(
                "<IIQQQQIIQQ",
                sh_name_offs[name],
                sh_type,
                sh_flags,
                0,
                offset,
                len(sec_data),
                sh_link,
                sh_info,
                8,
                entsize,
            )
        )

    while len(out) % 8:
        out.append(0)
    e_shoff = len(out)
    for entry in sh_entries:
        out.extend(entry)

    # ELF64 header (little-endian layout; ei_class/ei_data configurable for negative tests)
    e_ident = bytes([0x7F, ord("E"), ord("L"), ord("F"), ei_class, ei_data, 1]) + b"\x00" * 9
    header = e_ident + struct.pack(
        "<HHIQQQIHHHHHH",
        e_type,
        e_machine,
        1,
        0,
        0,
        e_shoff,
        0,
        64,
        0,
        0,
        64,
        len(sh_entries),
        shstr_idx,
    )
    out[:64] = header
    return bytes(out)


class ExtractAbiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))

    def _write_tar(self, members):
        tar_path = self.tmp / "system.tar"
        with tarfile.open(tar_path, "w") as tar:
            for name, payload in members.items():
                info = tarfile.TarInfo(name)
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))
        return tar_path

    def test_extracts_valid_aarch64_ko_elf_only(self):
        ko_path = self.tmp / "sample.ko"
        ko_path.write_bytes(
            build_synthetic_ko(
                vermagic="4.19.0-test SMP preempt mod_unload modversions aarch64",
                versions=(("module_layout", 0x11223344), ("printk", 0x55667788)),
                struct_size=544,
                name_offset=24,
                init_offset=288,
                exit_offset=528,
            )
        )
        abi = extract_abi.extract_abi(str(ko_path))
        self.assertEqual(abi["schema"], "silvering-root-abi/1")
        self.assertEqual(abi["source"], "sample.ko")
        self.assertEqual(abi["arch"], "aarch64")
        self.assertEqual(abi["vermagic"], "4.19.0-test SMP preempt mod_unload modversions aarch64")
        self.assertEqual(abi["kernel_release"], "4.19.0-test")
        self.assertEqual(abi["module_layout_crc"], "0x11223344")
        self.assertEqual(
            abi["versions"],
            {"module_layout": "0x11223344", "printk": "0x55667788"},
        )
        self.assertEqual(
            abi["struct_module"],
            {
                "size": 544,
                "name_offset": 24,
                "init_offset": 288,
                "exit_offset": 528,
                "source": "elf",
            },
        )

    def test_extracts_and_crosschecks_elf_and_dwarf_with_rela(self):
        ko_bytes = build_synthetic_ko(
            struct_size=544,
            name_offset=24,
            init_offset=288,
            exit_offset=528,
            dwarf_spec=(544, 24, 288, 528, True),
        )
        abi = extract_abi.extract_abi_from_bytes(ko_bytes, source_name="with_dwarf.ko")
        self.assertEqual(
            abi["struct_module"],
            {
                "source": "elf+dwarf",
                "size": 544,
                "name_offset": 24,
                "init_offset": 288,
                "exit_offset": 528,
            },
        )

    def test_extracts_dwarf_only_when_this_module_absent(self):
        ko_bytes = build_synthetic_ko(
            include_this_module=False,
            dwarf_spec=(560, 24, 304, 544, False),
        )
        abi = extract_abi.extract_abi_from_bytes(ko_bytes)
        self.assertEqual(
            abi["struct_module"],
            {
                "source": "dwarf",
                "size": 560,
                "name_offset": 24,
                "init_offset": 304,
                "exit_offset": 544,
            },
        )

    def test_rejects_elf_and_dwarf_struct_module_mismatch(self):
        ko_bytes = build_synthetic_ko(
            struct_size=544,
            name_offset=24,
            init_offset=288,
            exit_offset=528,
            dwarf_spec=(552, 24, 296, 536, True),
        )
        with self.assertRaisesRegex(extract_abi.AbiError, "mismatch between ELF .* and DWARF"):
            extract_abi.extract_abi_from_bytes(ko_bytes)

    def test_system_tar_prefers_pronto_wlan_over_other_modules(self):
        other_ko = build_synthetic_ko(
            vermagic="4.19.0-other SMP preempt mod_unload modversions aarch64",
            versions=(("module_layout", 0xAABBCCDD),),
        )
        pronto_ko = build_synthetic_ko(
            vermagic="4.19.0-unit SMP preempt mod_unload modversions aarch64",
            versions=(("module_layout", 0x01020304),),
        )
        tar_path = self._write_tar(
            {
                "system/lib/modules/core_ctl.ko": other_ko,
                "system/lib/modules/pronto/pronto_wlan.ko": pronto_ko,
            }
        )
        abi = extract_abi.extract_abi(str(tar_path))
        self.assertEqual(abi["source"], "system/lib/modules/pronto/pronto_wlan.ko")
        self.assertEqual(abi["module_layout_crc"], "0x01020304")
        self.assertEqual(abi["kernel_release"], "4.19.0-unit")

        explicit = extract_abi.extract_abi(str(tar_path), member="system/lib/modules/core_ctl.ko")
        self.assertEqual(explicit["module_layout_crc"], "0xaabbccdd")

    def test_system_tar_errors_when_pronto_wlan_missing(self):
        other_ko = build_synthetic_ko()
        tar_path = self._write_tar({"system/lib/modules/other.ko": other_ko})
        with self.assertRaisesRegex(extract_abi.AbiError, "pronto_wlan.ko not found"):
            extract_abi.extract_abi(str(tar_path))

    def test_rejects_non_aarch64_and_invalid_elf_headers(self):
        x86_ko = build_synthetic_ko(e_machine=62)
        with self.assertRaisesRegex(extract_abi.AbiError, "expected AArch64 ELF"):
            extract_abi.extract_abi_from_bytes(x86_ko)

        arm32_ko = build_synthetic_ko(ei_class=1, e_machine=40)
        with self.assertRaisesRegex(extract_abi.AbiError, "expected 64-bit ELF"):
            extract_abi.extract_abi_from_bytes(arm32_ko)

        be_ko = build_synthetic_ko(ei_data=2)
        with self.assertRaisesRegex(extract_abi.AbiError, "expected little-endian ELF"):
            extract_abi.extract_abi_from_bytes(be_ko)

        exec_elf = build_synthetic_ko(e_type=2)
        with self.assertRaisesRegex(extract_abi.AbiError, "expected relocatable kernel module"):
            extract_abi.extract_abi_from_bytes(exec_elf)

        with self.assertRaisesRegex(extract_abi.AbiError, "not an ELF file"):
            extract_abi.extract_abi_from_bytes(b"not an elf at all")

    def test_rejects_missing_modversions_or_vermagic(self):
        no_modvers_vermagic = build_synthetic_ko(
            vermagic="4.19.0-test SMP preempt mod_unload aarch64",
        )
        with self.assertRaisesRegex(extract_abi.AbiError, "lacks modversions"):
            extract_abi.extract_abi_from_bytes(no_modvers_vermagic)

        no_versions_sec = build_synthetic_ko(include_versions=False)
        with self.assertRaisesRegex(extract_abi.AbiError, "lacks __versions section"):
            extract_abi.extract_abi_from_bytes(no_versions_sec)

        no_module_layout = build_synthetic_ko(versions=(("printk", 0x55667788),))
        with self.assertRaisesRegex(extract_abi.AbiError, "does not contain module_layout"):
            extract_abi.extract_abi_from_bytes(no_module_layout)

        bad_ver_size = build_synthetic_ko(versions_raw=b"\x00" * 30)
        with self.assertRaisesRegex(extract_abi.AbiError, "not a positive multiple of 64"):
            extract_abi.extract_abi_from_bytes(bad_ver_size)

        no_aarch64_vermagic = build_synthetic_ko(
            vermagic="4.19.0-test SMP preempt mod_unload modversions ARMv7",
        )
        with self.assertRaisesRegex(extract_abi.AbiError, "does not indicate aarch64"):
            extract_abi.extract_abi_from_bytes(no_aarch64_vermagic)

        no_modinfo = build_synthetic_ko(include_modinfo=False)
        with self.assertRaisesRegex(extract_abi.AbiError, "missing .modinfo"):
            extract_abi.extract_abi_from_bytes(no_modinfo)

    def test_cli_stdout_output_file_and_error_exit(self):
        ko_path = self.tmp / "cli.ko"
        ko_path.write_bytes(build_synthetic_ko())
        out_json = self.tmp / "abi.json"

        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = extract_abi.main([str(ko_path)])
        self.assertEqual(rc, 0)
        self.assertEqual(stderr.getvalue(), "")
        parsed = json.loads(stdout.getvalue())
        self.assertEqual(parsed["module_layout_crc"], "0x11223344")

        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = extract_abi.main([str(ko_path), "--output", str(out_json)])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out_json.read_text(encoding="utf-8")), parsed)

        bad_path = self.tmp / "bad.bin"
        bad_path.write_bytes(b"garbage")
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = extract_abi.main([str(bad_path)])
        self.assertEqual(rc, 1)
        self.assertIn("extract_abi:", stderr.getvalue())


class BuildModuleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.sample_abi = {
            "vermagic": "3.10.49-g52cbf28 SMP preempt mod_unload modversions aarch64",
            "versions": {
                "module_layout": "0x11223344",
                "printk": "0x55667788",
            },
            "struct_module": {
                "size": 544,
                "name_offset": 24,
                "init_offset": 288,
                "exit_offset": 528,
            },
        }

    def test_generate_abi_header_valid_and_printk_default(self):
        hdr = build_module.generate_abi_header(
            self.sample_abi,
            crc_kallsyms=build_module.DEFAULT_CRC_KALLSYMS_LOOKUP_NAME,
            crc_umh=build_module.DEFAULT_CRC_CALL_USERMODEHELPER,
        )
        self.assertIn(
            '#define SILVERING_VERMAGIC "3.10.49-g52cbf28 SMP preempt mod_unload modversions aarch64"',
            hdr,
        )
        self.assertIn("#define SILVERING_MODULE_SIZE 544U", hdr)
        self.assertIn("#define SILVERING_OFF_NAME 24U", hdr)
        self.assertIn("#define SILVERING_OFF_INIT 288U", hdr)
        self.assertIn("#define SILVERING_OFF_EXIT 528U", hdr)
        self.assertIn("#define SILVERING_CRC_MODULE_LAYOUT 0x11223344UL", hdr)
        self.assertIn("#define SILVERING_CRC_PRINTK 0x55667788UL", hdr)
        self.assertIn(
            f"#define SILVERING_CRC_KALLSYMS_LOOKUP_NAME 0x{build_module.DEFAULT_CRC_KALLSYMS_LOOKUP_NAME:08x}UL",
            hdr,
        )
        self.assertIn(
            f"#define SILVERING_CRC_CALL_USERMODEHELPER 0x{build_module.DEFAULT_CRC_CALL_USERMODEHELPER:08x}UL",
            hdr,
        )

        # Without printk in versions, falls back to DEFAULT_CRC_PRINTK.
        abi_no_printk = {
            **self.sample_abi,
            "versions": {"module_layout": "0x11223344"},
        }
        hdr_default = build_module.generate_abi_header(
            abi_no_printk,
            crc_kallsyms=build_module.DEFAULT_CRC_KALLSYMS_LOOKUP_NAME,
            crc_umh=build_module.DEFAULT_CRC_CALL_USERMODEHELPER,
        )
        self.assertIn(
            f"#define SILVERING_CRC_PRINTK 0x{build_module.DEFAULT_CRC_PRINTK:08x}UL",
            hdr_default,
        )

    def test_generate_abi_header_custom_crc_overrides(self):
        hdr = build_module.generate_abi_header(
            self.sample_abi,
            crc_kallsyms=0x0A0B0C0D,
            crc_umh=0xDEADBEEF,
            crc_printk_override="0xCAFEBABE",
        )
        self.assertIn("#define SILVERING_CRC_KALLSYMS_LOOKUP_NAME 0x0a0b0c0dUL", hdr)
        self.assertIn("#define SILVERING_CRC_CALL_USERMODEHELPER 0xdeadbeefUL", hdr)
        self.assertIn("#define SILVERING_CRC_PRINTK 0xcafebabeUL", hdr)

        with self.assertRaisesRegex(ValueError, "32-bit range"):
            build_module.generate_abi_header(
                self.sample_abi,
                crc_kallsyms=0x0A0B0C0D,
                crc_umh=0xDEADBEEF,
                crc_printk_override="0x100000000",
            )

    def test_generate_abi_header_rejects_missing_module_layout_and_bad_abi(self):
        no_layout = {**self.sample_abi, "versions": {"printk": "0x55667788"}}
        with self.assertRaisesRegex(extract_abi.AbiError, "lacks module_layout"):
            build_module.generate_abi_header(no_layout, 0x1, 0x2)

        incomplete_sm = {
            **self.sample_abi,
            "struct_module": {"size": 544, "name_offset": 24, "init_offset": 288},
        }
        with self.assertRaisesRegex(extract_abi.AbiError, "struct_module layout"):
            build_module.generate_abi_header(incomplete_sm, 0x1, 0x2)

        bad_vermagic = {
            **self.sample_abi,
            "vermagic": "3.10.49-g52cbf28 SMP preempt mod_unload aarch64",
        }
        with self.assertRaisesRegex(extract_abi.AbiError, "non-modversions vermagic"):
            build_module.generate_abi_header(bad_vermagic, 0x1, 0x2)

    def test_list_undefined_symbols_and_missing_symtab(self):
        ko = build_synthetic_ko(
            define_init_exit=True,
            undef_symbols=[
                ("printk", 1),
                ("kallsyms_lookup_name", 2),
                ("printk", 1),
                ("call_usermodehelper", 1),
            ],
            local_undef_symbols=("local_helper",),
        )
        self.assertEqual(
            build_module.list_undefined_symbols(ko),
            ["call_usermodehelper", "kallsyms_lookup_name", "printk"],
        )

        no_symtab_ko = build_synthetic_ko(include_symtab=False, include_this_module=False)
        with self.assertRaisesRegex(extract_abi.AbiError, "no .symtab"):
            build_module.list_undefined_symbols(no_symtab_ko)

    def test_verify_built_module_accepts_match_and_rejects_errors(self):
        vermagic = self.sample_abi["vermagic"]
        good_ko = build_synthetic_ko(
            vermagic=vermagic,
            versions=(
                ("module_layout", 0x11223344),
                ("printk", 0x55667788),
                ("kallsyms_lookup_name", 0xE007DE41),
            ),
            struct_size=544,
            name_offset=24,
            init_offset=288,
            exit_offset=528,
            define_init_exit=True,
            undef_symbols=("printk", "kallsyms_lookup_name"),
        )
        ko_path = self.tmp / "good.ko"
        ko_path.write_bytes(good_ko)
        built_abi, undef = build_module.verify_built_module(str(ko_path), self.sample_abi)
        self.assertEqual(built_abi["vermagic"], vermagic)
        self.assertEqual(undef, ["kallsyms_lookup_name", "printk"])

        cases = [
            (
                "vermagic mismatch",
                dict(vermagic="3.10.49-other SMP preempt mod_unload modversions aarch64"),
            ),
            (
                "struct_module size mismatch",
                dict(struct_size=560),
            ),
            (
                "struct_module.init_offset mismatch",
                dict(init_offset=296),
            ),
            (
                "module_layout CRC mismatch",
                dict(versions=(("module_layout", 0x99999999), ("printk", 0x55667788))),
            ),
            (
                "missing from __versions",
                dict(undef_symbols=("printk", "call_usermodehelper")),
            ),
        ]
        for expected_err, overrides in cases:
            with self.subTest(expected_err=expected_err):
                kwargs = dict(
                    vermagic=vermagic,
                    versions=(("module_layout", 0x11223344), ("printk", 0x55667788)),
                    struct_size=544,
                    name_offset=24,
                    init_offset=288,
                    exit_offset=528,
                    define_init_exit=True,
                    undef_symbols=("printk",),
                )
                kwargs.update(overrides)
                bad_path = self.tmp / "bad_built.ko"
                bad_path.write_bytes(build_synthetic_ko(**kwargs))
                with self.assertRaisesRegex(extract_abi.AbiError, expected_err):
                    build_module.verify_built_module(str(bad_path), self.sample_abi)


if __name__ == "__main__":
    unittest.main()
