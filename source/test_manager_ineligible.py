"""Unit and integration tests for Antigravity Manager (2.35.1+ / 2.37.0+) patching,
executable-section protection, atomic replacement, WSL/Remote discovery, and updater.

Run from the source directory:
    python -m unittest test_manager_ineligible -v
"""

import io
import os
import struct
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from unittest import mock

from patcher.cli import _format_mgr_patch_label
from patcher.manager.discovery import (
    get_antigravity_version,
    resolve_manager_path,
)
from patcher.manager.patcher import (
    BAK_EXT,
    MANAGER_CLIENT_GATE_NEW,
    MANAGER_CLIENT_GATE_OLD,
    MANAGER_GATE,
    MANAGER_GATE_ARM64,
    _apply_client_gate,
    _client_gate_state,
    _count_sub,
    _get_protected_ranges,
    do_patch_manager,
    do_restore_manager,
    get_detailed_status,
    get_status,
)
from patcher.utils import update as update_mod
from patcher.utils.atomic import apply_patches_to_data, atomic_replace

UNPATCHED_X64_GATE = b"\x80\x78\x08\x00\x74\x10\x48\x8b\x44\x24\x20\x48\x89\x44\x60"
UNPATCHED_ARM64_GATE = b"\x03\x20\x40\x39\x23\x01\x00\x36\xaa\xbb\xcc\xdd\x03\x10\x06\xa9"


def _build_synthetic_pe64(text_payload: bytes, rdata_payload: bytes) -> bytes:
    """Build a minimal valid PE64 image with .text (EXECUTE) and .rdata (READ) sections."""
    dos = bytearray(0x80)
    dos[:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x80)

    pe_hdr = bytearray(4 + 20 + 240)
    pe_hdr[:4] = b"PE\x00\x00"
    struct.pack_into("<HHIIIHH", pe_hdr, 4, 0x8664, 2, 0, 0, 0, 240, 0x0022)
    struct.pack_into("<H", pe_hdr, 24, 0x20B)  # PE32+

    text_off = 0x400
    text_padded = text_payload.ljust(0x200, b"\x90")
    rdata_off = text_off + len(text_padded)
    rdata_padded = rdata_payload.ljust(0x200, b"\x00")

    def make_sec(name: bytes, vaddr: int, raw_ptr: int, raw_size: int, chars: int) -> bytes:
        sec = bytearray(40)
        sec[:len(name)] = name
        struct.pack_into("<IIIIIIHHI", sec, 8, raw_size, vaddr, raw_size, raw_ptr, 0, 0, 0, 0, chars)
        return bytes(sec)

    sec_text = make_sec(b".text", 0x1000, text_off, len(text_padded), 0x60000020)   # MEM_EXECUTE | MEM_READ
    sec_rdata = make_sec(b".rdata", 0x2000, rdata_off, len(rdata_padded), 0x40000040)  # MEM_READ

    headers = bytes(dos + pe_hdr + sec_text + sec_rdata)
    assert len(headers) <= text_off
    return headers.ljust(text_off, b"\x00") + text_padded + rdata_padded


def _build_synthetic_elf64(exec_payload: bytes, ro_payload: bytes) -> bytes:
    """Build a minimal valid 64-bit little-endian ELF with PF_X and PF_R PT_LOAD segments."""
    ehdr = bytearray(64)
    ehdr[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<Q", ehdr, 0x20, 64)  # e_phoff
    struct.pack_into("<HH", ehdr, 0x36, 56, 2)  # e_phentsize, e_phnum

    exec_off = 0x200
    exec_padded = exec_payload.ljust(0x100, b"\x90")
    ro_off = exec_off + len(exec_padded)
    ro_padded = ro_payload.ljust(0x100, b"\x00")

    def make_phdr(flags: int, offset: int, filesz: int) -> bytes:
        ph = bytearray(56)
        struct.pack_into("<IIQQQQQQ", ph, 0, 1, flags, offset, offset, offset, filesz, filesz, 0x1000)
        return bytes(ph)

    ph_exec = make_phdr(0x5, exec_off, len(exec_padded))  # PF_R | PF_X
    ph_ro = make_phdr(0x4, ro_off, len(ro_padded))        # PF_R
    return bytes(ehdr + ph_exec + ph_ro).ljust(exec_off, b"\x00") + exec_padded + ro_padded


def _build_synthetic_macho64(text_payload: bytes, const_payload: bytes) -> bytes:
    """Build a minimal 64-bit Mach-O with __TEXT,__text (instructions) and __TEXT,__const (data)."""
    lc_size = 72 + 80 * 2
    mh = struct.pack("<IIIIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 1, lc_size, 0, 0)

    text_off = 0x200
    text_padded = text_payload.ljust(0x100, b"\x00")
    const_off = text_off + len(text_padded)
    const_padded = const_payload.ljust(0x100, b"\x00")

    seg = bytearray(72)
    struct.pack_into("<II", seg, 0, 0x19, lc_size)
    seg[8:14] = b"__TEXT"
    struct.pack_into("<QQQQIIII", seg, 24, 0, len(text_padded) + len(const_padded), text_off, len(text_padded) + len(const_padded), 0x5, 0x5, 2, 0)

    def make_sect64(sectname: bytes, off: int, sz: int, flags: int) -> bytes:
        s = bytearray(80)
        s[:len(sectname)] = sectname
        s[16:22] = b"__TEXT"
        struct.pack_into("<QQ", s, 32, off, sz)
        struct.pack_into("<IIIIIIII", s, 48, off, 0, 0, 0, flags, 0, 0, 0)
        return bytes(s)

    s_text = make_sect64(b"__text", text_off, len(text_padded), 0x80000400)  # PURE_INSTRUCTIONS | SOME_INSTRUCTIONS
    s_const = make_sect64(b"__const", const_off, len(const_padded), 0x0)     # plain read-only data
    return (mh + bytes(seg) + s_text + s_const).ljust(text_off, b"\x00") + text_padded + const_padded


class ClientGateTests(unittest.TestCase):
    def test_rename_is_equal_length(self):
        self.assertEqual(len(MANAGER_CLIENT_GATE_OLD), len(MANAGER_CLIENT_GATE_NEW))
        self.assertEqual(MANAGER_CLIENT_GATE_OLD, b"ineligible")
        self.assertEqual(MANAGER_CLIENT_GATE_NEW, b"inexigible")

    def test_count_and_apply(self):
        data = bytearray(b"x ineligible y ineligible z")
        self.assertEqual(_count_sub(data, MANAGER_CLIENT_GATE_OLD), 2)
        patched, count = _apply_client_gate(data)
        self.assertEqual(count, 2)
        self.assertEqual(len(patched), len(data))
        self.assertEqual(_count_sub(patched, MANAGER_CLIENT_GATE_OLD), 0)
        self.assertEqual(_count_sub(patched, MANAGER_CLIENT_GATE_NEW), 2)

    def test_state(self):
        self.assertEqual(_client_gate_state(b"no gate here"), "not_applicable")
        self.assertEqual(_client_gate_state(b"ineligible"), "unpatched")
        self.assertEqual(_client_gate_state(b"inexigible"), "patched")
        self.assertEqual(_client_gate_state(b"ineligible inexigible"), "partial")

    def test_apply_without_gate_is_noop(self):
        data = b"no gate here"
        patched, count = _apply_client_gate(data)
        self.assertEqual(count, 0)
        self.assertEqual(patched, data)

    def test_pe64_executable_section_protected(self):
        # Embed accidental 'ineligible' inside .text alongside the real x64 gate
        pe = _build_synthetic_pe64(
            b"\x90" * 16 + b"ineligible" + b"\x90" * 16 + UNPATCHED_X64_GATE,
            b"proto:ineligible;json:ineligible\x00",
        )
        protected = _get_protected_ranges(pe)
        self.assertTrue(protected, "PE64 protected ranges must be detected")
        self.assertEqual(_client_gate_state(pe, protected), "unpatched")

        patched_pe, replaced = _apply_client_gate(pe)
        self.assertEqual(replaced, 2)
        self.assertEqual(len(patched_pe), len(pe))
        # .text accidental bytes must remain completely untouched
        for rs, re_ in protected:
            self.assertEqual(pe[rs:re_], patched_pe[rs:re_])
        self.assertEqual(_client_gate_state(patched_pe, protected), "patched")

    def test_elf64_and_macho64_executable_section_protected(self):
        for builder in (_build_synthetic_elf64, _build_synthetic_macho64):
            img = builder(b"\x00" * 8 + b"ineligible" + b"\x00" * 8, b"tag:ineligible!")
            protected = _get_protected_ranges(img)
            self.assertTrue(protected)
            patched, replaced = _apply_client_gate(img)
            self.assertEqual(replaced, 1)
            for rs, re_ in protected:
                self.assertEqual(img[rs:re_], patched[rs:re_])
            self.assertEqual(_client_gate_state(patched, protected), "patched")

    def test_arm64_gate_and_duplicate_patched_rejection(self):
        buf = bytearray(b"\x00" * 16 + UNPATCHED_ARM64_GATE + b"\x00" * 16)
        kind, off, gate = MANAGER_GATE.resolve(buf)
        self.assertEqual(kind, "unpatched")
        self.assertIs(gate, MANAGER_GATE_ARM64)

        apply_patches_to_data(buf, [(off, gate)])
        kind2, off2, _ = MANAGER_GATE.resolve(buf)
        self.assertEqual((kind2, off2), ("patched", off))

        dup = bytes(buf) + bytes(buf)
        with self.assertRaises(LookupError):
            MANAGER_GATE.resolve(dup)

    def test_end_to_end_patch_partial_repatch_and_restore(self):
        orig_pe = _build_synthetic_pe64(
            b"\x90" * 32 + UNPATCHED_X64_GATE + b"\x90" * 16,
            b"AuthResult.ineligible\x00LoadCodeAssist.ineligible_tiers\x00",
        )
        with tempfile.TemporaryDirectory() as tmp:
            ver_dir = os.path.join(tmp, ".antigravity-server", "bin", "2.37.0")
            os.makedirs(ver_dir, exist_ok=True)
            bin_path = os.path.join(ver_dir, "language_server.exe")
            with open(bin_path, "wb") as f:
                f.write(orig_pe)

            self.assertEqual(get_antigravity_version(bin_path), "2.37.0")
            self.assertEqual(resolve_manager_path(tmp), bin_path)
            self.assertEqual(get_status(bin_path)[0], "unpatched")

            # Simulate legacy patcher (only Gate 1 applied, pristine .agybak created)
            bak_path = bin_path + BAK_EXT
            with open(bak_path, "wb") as f:
                f.write(orig_pe)
            partial_buf = bytearray(orig_pe)
            _, g_off, g_obj = MANAGER_GATE.resolve(partial_buf)
            apply_patches_to_data(partial_buf, [(g_off, g_obj)])
            atomic_replace(bin_path, bytes(partial_buf))

            detail = get_detailed_status(bin_path)
            self.assertEqual(detail["status"], "partial")
            label, _ = _format_mgr_patch_label(bin_path)
            self.assertIn("partially patched", label)

            # Complete missing client gate via do_patch_manager; pristine .agybak must survive
            with redirect_stdout(io.StringIO()):
                do_patch_manager(bin_path)

            self.assertEqual(get_status(bin_path)[0], "patched")
            with open(bak_path, "rb") as f:
                self.assertEqual(f.read(), orig_pe)

            # Force re-patch rebuilds cleanly from pristine .agybak
            with mock.patch("patcher.utils.captcha.confirm_with_captcha", return_value=True), \
                 redirect_stdout(io.StringIO()):
                do_patch_manager(bin_path)
            self.assertEqual(get_status(bin_path)[0], "patched")

            # Restore brings back exact original bytes
            with mock.patch("patcher.cli.confirmed", return_value=True), \
                 redirect_stdout(io.StringIO()):
                do_restore_manager(bin_path)
            with open(bin_path, "rb") as f:
                self.assertEqual(f.read(), orig_pe)
            self.assertEqual(get_status(bin_path)[0], "unpatched")

            # Simulate app auto-update (new larger unpatched binary vs old .agybak)
            updated_pe = orig_pe + b"\x00" * 512
            atomic_replace(bin_path, updated_pe)
            stale_detail = get_detailed_status(bin_path)
            self.assertTrue(stale_detail["backup_stale"])
            stale_label, _ = _format_mgr_patch_label(bin_path)
            self.assertIn("app updated", stale_label)

            # Declining mismatched-size restore prompt keeps updated binary intact
            with mock.patch("patcher.cli.confirmed", return_value=False), \
                 redirect_stdout(io.StringIO()):
                do_restore_manager(bin_path)
            with open(bin_path, "rb") as f:
                self.assertEqual(f.read(), updated_pe)

    def test_wsl_version_sorting_and_updater_404(self):
        with tempfile.TemporaryDirectory() as tmp:
            for ver in ("2.35.1", "2.37.0", "2.35.2"):
                d = os.path.join(tmp, ".antigravity-server", "bin", ver)
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, "language_server"), "wb") as f:
                    f.write(b"stub")
            resolved = resolve_manager_path(tmp)
            self.assertTrue(resolved.endswith(os.path.join("2.37.0", "language_server")))
            self.assertEqual(get_antigravity_version(resolved), "2.37.0")

        # Updater HTTP 404 should report 'no_release' without polluting LAST_UPDATE_RESULT
        update_mod.set_last_update_result(None)
        err_404 = urllib.error.HTTPError("https://example.com", 404, "Not Found", hdrs=None, fp=None)
        with mock.patch("urllib.request.urlopen", side_effect=err_404):
            has_upd = update_mod.check_for_updates(silent=True)
        self.assertFalse(has_upd)
        self.assertIsNone(update_mod.get_last_update_result())


if __name__ == "__main__":
    unittest.main()
