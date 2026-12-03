import contextlib
import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "source"))

from patcher.agy import patcher as agy_mod
from patcher.cli import (
    _format_agy_info,
    _format_mgr_info,
    _format_mgr_patch_label,
    _format_orch_status_label,
    _format_vscode_backend_info,
)
from patcher.ide.backend import bundle_status, patch_bundle, restore_bundle, transform_backend
from patcher.manager import patcher as mgr_mod
from patcher.utils.atomic import apply_patches_to_data
from patcher.utils.orchestrator import (
    RENDERER_ROLE_MARKER,
    apply_renderer_role_patch,
    find_embedded_renderer,
    patch_renderer_source,
    renderer_role_state,
)

# Representative 2.35-2.36 & 2.37 / agy 1.5.22 minified renderer snippets
RENDERER_236_JS = (
    'const E$=/-(low|medium|high|xhigh|max)$/;'
    'function pickDefault(a,b,c){for(let f of b==="orchestrator"?c.orchestrators:c.executors)'
    'if(f)return f;return null}'
    'function choices(a,b,c){var d=new Set(b==="orchestrator"?c.orchestrators:c.executors);'
    'return a.filter(f=>!f.disabled&&!f.isCustom&&f.value!==0&&!f.coordinator&&'
    'f.modelId!==void 0&&d.has(f.modelId.replace(E$,"")))}'
)

RENDERER_237_JS = (
    'var nW={orchestrators:[],executors:[]};'
    'const efc=/-(low|medium|high|xhigh|max)$/;'
    'const H={Model:{UNSPECIFIED:0}};'
    'function lW(f){return Boolean(f.coordinator)}'
    'function oW(a,b,c=nW){var d=new Set(b==="orchestrator"?c.orchestrators:c.executors);'
    'return a.filter(f=>!f.disabled&&!f.isCustom&&f.value!==H.Model.UNSPECIFIED&&'
    '!lW(f)&&f.modelId!==void 0&&d.has(f.modelId.replace(efc,"")))}'
)

LEGACY_RENDERER_JS = 'function legacyApp(){return "pre-orchestrator-2.30";}'

MODERN_LOADER_JS = (
    '/* [INSTALL] Initializing update check. */'
    'async function run(opts){'
    'const targetPathOverride=opts.targetPathOverride;'
    'let t=targetPathOverride!=null?targetPathOverride:getBin(),d=(0,path.dirname)(t);'
    'return t;}'
)

UNPATCHED_MGR_X64 = b"\x80\x78\x08\x00\x74\x10\x48\x8b\x44\x24\x20\x48\x89\x44\x60"

UNPATCHED_CLI_X64_CORE = (
    bytes.fromhex("4885c00f844e010000807808000f8544010000")
    + b"\x90" * 16
    + bytes.fromhex("4885c90f841e020000807908000f85140200004889c8")
    + b"\x90" * 16
    + bytes.fromhex("493b66100f86f3010000554889e54883ec684885c00f84dc010000488b4830904885c90f84ce010000")
)

UNPATCHED_ORCH_X64 = (
    bytes.fromhex(
        "4889da31ffeb0c4883c31048ffc70f1f440000"
        "4839f90f8e090400004889bc24e0000000"
    )
    + b"\x90" * 16
    + bytes.fromhex(
        "49c7c3ffffffff4d85db410f9dc34584db0f85bbfeffff4c8b184c8b6008"
    )
    + b"\x90" * 16
    + bytes.fromhex(
        "488b9424d80000004839d3740431c0eb104889d9"
        "488b9c2468020000e858a511fc84c00f8472feffff488b8c24c0020000"
    )
)

UNPATCHED_CLI_ARM64_CORE = (
    bytes.fromhex("0320403923010036aabbccdd031006a9")
    + b"\x00" * 16
    + bytes.fromhex("210100b5400100b4022040392201003710000094")
    + b"\x00" * 16
    + bytes.fromhex("400900b4082040390809003708a444a9")
    + b"\x00" * 16
    + bytes.fromhex("900b40f9ff6330eba90e0054fe0f18f8fd831ff8fd2300d1800d00b4020c43a9420d00b4")
)

UNPATCHED_ORCH_ARM64 = (
    bytes.fromhex(
        "21400091c60400915f0006eb6d110054"
        "272040a968ffffb4e68300f9e15b01f9"
        "e87700f9e74301f9e9031faa02000014"
        "290500913f0106ebea0300546a10098b"
    )
    + b"\x00" * 16
    + bytes.fromhex(
        "e37740f95f0003eba1faff54e14341f9ba38309740fa0736fb230b91601740a9"
    )
)


def _make_embedded_zip(main_js_text, prefix=b"GO_RODATA_PREFIX\x00", suffix=b"\x00GO_RODATA_SUFFIX"):
    """Build a valid embedded ZIP archive with a deflate-compressed main.js entry."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("index.html", "<!doctype html><script src='main.js'></script>")
        zf.writestr("main.js", main_js_text.encode("utf-8"))
    return prefix + buf.getvalue() + suffix


def _build_pe64(text_payload, rdata_payload):
    dos = bytearray(0x80)
    dos[:2] = b"MZ"
    struct.pack_into("<I", dos, 0x3C, 0x80)

    pe_hdr = bytearray(4 + 20 + 240)
    pe_hdr[:4] = b"PE\x00\x00"
    struct.pack_into("<HHIIIHH", pe_hdr, 4, 0x8664, 2, 0, 0, 0, 240, 0x0022)
    struct.pack_into("<H", pe_hdr, 24, 0x20B)

    text_off = 0x400
    text_padded = text_payload.ljust(((len(text_payload) + 0x1FF) // 0x200) * 0x200, b"\x90")
    rdata_off = text_off + len(text_padded)
    rdata_padded = rdata_payload.ljust(((len(rdata_payload) + 0x1FF) // 0x200) * 0x200, b"\x00")

    def make_sec(name, vaddr, raw_ptr, raw_size, chars):
        sec = bytearray(40)
        sec[: len(name)] = name
        struct.pack_into("<IIIIIIHHI", sec, 8, raw_size, vaddr, raw_size, raw_ptr, 0, 0, 0, 0, chars)
        return bytes(sec)

    sec_text = make_sec(b".text", 0x1000, text_off, len(text_padded), 0x60000020)
    sec_rdata = make_sec(b".rdata", 0x1000 + len(text_padded), rdata_off, len(rdata_padded), 0x40000040)
    return bytes(dos + pe_hdr + sec_text + sec_rdata).ljust(text_off, b"\x00") + text_padded + rdata_padded


def _build_static_elf64_single_pfx(payload):
    """Build a static musl-like ELF64 image where code and rodata share a single PF_X PT_LOAD."""
    ehdr = bytearray(64)
    ehdr[:6] = b"\x7fELF\x02\x01"
    struct.pack_into("<H", ehdr, 0x12, 62)  # EM_X86_64
    struct.pack_into("<Q", ehdr, 0x20, 64)  # e_phoff
    struct.pack_into("<HH", ehdr, 0x36, 56, 1)

    seg_off = 0x200
    seg_padded = payload.ljust(((len(payload) + 0xFF) // 0x100) * 0x100, b"\x00")
    ph = bytearray(56)
    struct.pack_into("<IIQQQQQQ", ph, 0, 1, 0x5, seg_off, seg_off, seg_off, len(seg_padded), len(seg_padded), 0x1000)
    return bytes(ehdr + ph).ljust(seg_off, b"\x00") + seg_padded


class OrchestratorUnlockTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node is needed for JavaScript behavior verification")
    def test_renderer_js_behavior_unlocks_both_roles_and_keeps_safety_filters(self):
        for snippet, fn_name in ((RENDERER_236_JS, "choices"), (RENDERER_237_JS, "oW")):
            patched_js, status = patch_renderer_source(snippet)
            self.assertEqual(status, "applied")
            self.assertIn(RENDERER_ROLE_MARKER, patched_js)
            self.assertEqual(patch_renderer_source(patched_js), (patched_js, "patched"))

            driver = patched_js + f"""
                const roles = {{orchestrators: ['gemini-4-neon'], executors: ['gemini-4-hydrogen']}};
                const options = [
                    {{modelId: 'gemini-4-neon-high', value: 1}},
                    {{modelId: 'gemini-4-hydrogen', value: 2}},
                    {{modelId: 'claude-sonnet-ordinary', value: 3}},
                    {{modelId: 'disabled-m', value: 4, disabled: true}},
                    {{modelId: 'custom-m', value: 5, isCustom: true}},
                    {{modelId: 'coord-m', value: 6, coordinator: true}},
                    {{modelId: 'unspec-m', value: 0}},
                    {{value: 7}},
                ];
                const out = ['orchestrator', 'executor'].map(r =>
                    {fn_name}(options, r, roles).map(o => o.modelId)
                );
                process.stdout.write(JSON.stringify(out));
            """
            proc = subprocess.run(["node", "-e", driver], capture_output=True, text=True, check=True)
            expected = ["gemini-4-neon-high", "gemini-4-hydrogen", "claude-sonnet-ordinary"]
            self.assertEqual(json.loads(proc.stdout), [expected, expected])

    def test_embedded_zip_roundtrip_and_zip_integrity(self):
        blob = _make_embedded_zip(RENDERER_237_JS)
        self.assertEqual(renderer_role_state(blob), "unpatched")

        patched_blob, status, spans = apply_renderer_role_patch(blob)
        self.assertEqual(status, "applied")
        self.assertEqual(len(spans), 3)
        self.assertEqual(len(patched_blob), len(blob))
        self.assertEqual(renderer_role_state(patched_blob), "patched")

        # Idempotent second pass
        again, status2, spans2 = apply_renderer_role_patch(patched_blob)
        self.assertEqual(status2, "patched")
        self.assertEqual(spans2, [])
        self.assertEqual(again, patched_blob)

        # Embedded ZIP remains structurally valid and passes CRC verification
        local, central, _dstart, _sz = find_embedded_renderer(patched_blob)
        local_rel = struct.unpack_from("<I", patched_blob, central + 42)[0]
        archive_start = local - local_rel
        eocd = patched_blob.find(b"PK\x05\x06", central)
        zip_slice = patched_blob[archive_start : eocd + 22]
        with zipfile.ZipFile(io.BytesIO(zip_slice), "r") as zf:
            self.assertIsNone(zf.testzip())
            self.assertIn(RENDERER_ROLE_MARKER, zf.read("main.js").decode("utf-8"))

    def test_pre_orchestrator_and_altered_ast_handling(self):
        self.assertEqual(renderer_role_state(b"plain binary without zip"), "not_applicable")

        old_blob = _make_embedded_zip(LEGACY_RENDERER_JS)
        self.assertEqual(renderer_role_state(old_blob), "not_applicable")
        out, status, spans = apply_renderer_role_patch(old_blob)
        self.assertEqual((out, status, spans), (old_blob, "not_applicable", []))

        altered_blob = _make_embedded_zip(
            'function futurePicker(a,b,c){const list=b==="orchestrator"?c.orchestrators:c.executors;return list}'
        )
        with self.assertRaises(ValueError):
            renderer_role_state(altered_blob)
        with self.assertRaises(ValueError):
            apply_renderer_role_patch(altered_blob)

    def test_manager_decoupled_orderings_backup_and_static_elf(self):
        orig_pe = _build_pe64(
            b"\x90" * 32 + UNPATCHED_MGR_X64 + b"\x90" * 32,
            b"AuthResult.ineligible\x00" + _make_embedded_zip(RENDERER_237_JS),
        )
        with tempfile.TemporaryDirectory() as tmp:
            # --- Order A: Eligibility PATCH first, then standalone Orchestrator unlock ---
            ver_dir_a = Path(tmp) / "order_a" / ".antigravity-server" / "bin" / "2.37.0"
            ver_dir_a.mkdir(parents=True)
            bin_a = str(ver_dir_a / "language_server.exe")
            bak_a = bin_a + mgr_mod.BAK_EXT
            Path(bin_a).write_bytes(orig_pe)

            with contextlib.redirect_stdout(io.StringIO()):
                mgr_mod.do_patch_manager(bin_a)

            detail_a = mgr_mod.get_detailed_status(bin_a)
            self.assertEqual(detail_a["status"], "patched")
            self.assertEqual(detail_a["orch_state"], "unpatched")
            self.assertEqual(mgr_mod.get_manager_orchestrator_status(bin_a), "unpatched")
            label_a, _ = _format_mgr_patch_label(bin_a)
            self.assertNotIn("Orchestrator", label_a)
            self.assertEqual(Path(bak_a).read_bytes(), orig_pe)

            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(mgr_mod.do_patch_manager_orchestrator(bin_a))

            self.assertEqual(mgr_mod.get_status(bin_a)[0], "patched")
            self.assertEqual(mgr_mod.get_manager_orchestrator_status(bin_a), "patched")
            self.assertEqual(Path(bak_a).read_bytes(), orig_pe)
            self.assertEqual(Path(bin_a).stat().st_size, len(orig_pe))

            with patch("patcher.cli.confirmed", return_value=True), contextlib.redirect_stdout(io.StringIO()):
                mgr_mod.do_restore_manager(bin_a)
            self.assertEqual(Path(bin_a).read_bytes(), orig_pe)

            # --- Order B: Standalone Orchestrator unlock first, then Eligibility PATCH ---
            ver_dir_b = Path(tmp) / "order_b" / ".antigravity-server" / "bin" / "2.37.0"
            ver_dir_b.mkdir(parents=True)
            bin_b = str(ver_dir_b / "language_server.exe")
            bak_b = bin_b + mgr_mod.BAK_EXT
            Path(bin_b).write_bytes(orig_pe)

            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(mgr_mod.do_patch_manager_orchestrator(bin_b))

            self.assertEqual(mgr_mod.get_status(bin_b)[0], "unpatched")
            self.assertEqual(mgr_mod.get_manager_orchestrator_status(bin_b), "patched")
            self.assertEqual(Path(bak_b).read_bytes(), orig_pe)

            # Restore must work directly from Orchestrator-only state without warning skip
            with patch("patcher.cli.confirmed", return_value=True), contextlib.redirect_stdout(io.StringIO()):
                mgr_mod.do_restore_manager(bin_b)
            self.assertEqual(Path(bin_b).read_bytes(), orig_pe)

            # Unlock Orchestrator again, then apply Eligibility PATCH: both stay active & .agybak stays pristine
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(mgr_mod.do_patch_manager_orchestrator(bin_b))
                mgr_mod.do_patch_manager(bin_b)

            self.assertEqual(mgr_mod.get_status(bin_b)[0], "patched")
            self.assertEqual(mgr_mod.get_manager_orchestrator_status(bin_b), "patched")
            self.assertEqual(Path(bak_b).read_bytes(), orig_pe)
            # Force re-patching eligibility must not wipe Orchestrator unlock
            with patch("patcher.utils.captcha.confirm_with_captcha", return_value=True), contextlib.redirect_stdout(io.StringIO()):
                mgr_mod.do_patch_manager(bin_b)
            self.assertEqual(mgr_mod.get_manager_orchestrator_status(bin_b), "patched")
            self.assertEqual(Path(bak_b).read_bytes(), orig_pe)

            # --- Static single-PF_X ELF allowed-write span verification ---
            ver_dir_elf = Path(tmp) / "elf" / ".antigravity-server" / "bin" / "2.37.0"
            ver_dir_elf.mkdir(parents=True)
            static_elf = _build_static_elf64_single_pfx(
                b"\x90" * 32 + UNPATCHED_MGR_X64 + b"\x90" * 32 + _make_embedded_zip(RENDERER_237_JS)
            )
            elf_path = str(ver_dir_elf / "language_server")
            Path(elf_path).write_bytes(static_elf)
            with contextlib.redirect_stdout(io.StringIO()):
                mgr_mod.do_patch_manager(elf_path)
            self.assertEqual(mgr_mod.get_status(elf_path)[0], "patched")
            self.assertEqual(mgr_mod.get_manager_orchestrator_status(elf_path), "unpatched")

            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(mgr_mod.do_patch_manager_orchestrator(elf_path))
            self.assertEqual(mgr_mod.get_status(elf_path)[0], "patched")
            self.assertEqual(mgr_mod.get_manager_orchestrator_status(elf_path), "patched")
            self.assertEqual(Path(elf_path + mgr_mod.BAK_EXT).read_bytes(), static_elf)

    def test_agy_and_bundled_backend_decoupling_orderings_and_atomic_group_guard(self):
        full_x64 = _build_pe64(
            b"\x90" * 32
            + UNPATCHED_MGR_X64
            + b"\x90" * 32
            + UNPATCHED_CLI_X64_CORE
            + b"\x90" * 32
            + UNPATCHED_ORCH_X64,
            _make_embedded_zip(RENDERER_237_JS),
        )
        full_arm64 = (
            b"\x00" * 32
            + UNPATCHED_CLI_ARM64_CORE
            + b"\x00" * 32
            + UNPATCHED_ORCH_ARM64
            + b"\x00" * 32
            + _make_embedded_zip(RENDERER_237_JS)
        )

        with tempfile.TemporaryDirectory() as tmp:
            for name, sample in (("agy_x64.exe", full_x64), ("agy_arm64", full_arm64)):
                # --- Order A: Eligibility PATCH first -> Orchestrator unlock second ---
                p_a = Path(tmp) / ("a_" + name)
                p_a.write_bytes(sample)
                self.assertEqual(agy_mod.get_status(str(p_a))[0], "unpatched")
                self.assertEqual(agy_mod.get_orchestrator_status(str(p_a)), "unpatched")

                backend_elig, b_state, b_applied = transform_backend(sample)
                self.assertEqual(b_state, "unpatched")
                self.assertEqual(len(b_applied), 4 if "x64" in name else 4)

                with contextlib.redirect_stdout(io.StringIO()), patch.object(
                    agy_mod, "_copy_to_user_bin", return_value=None
                ):
                    agy_mod.do_patch_agy(str(p_a))

                # Eligibility PATCH leaves Orchestrator untouched and matches transform_backend
                self.assertEqual(agy_mod.get_status(str(p_a))[0], "patched")
                self.assertEqual(agy_mod.get_orchestrator_status(str(p_a)), "unpatched")
                self.assertEqual(p_a.read_bytes(), backend_elig)
                self.assertEqual(transform_backend(p_a.read_bytes())[1], "patched")

                # Standalone Orchestrator unlock finishes role gates and preserves pristine .agybak
                with contextlib.redirect_stdout(io.StringIO()), patch.object(
                    agy_mod, "_copy_to_user_bin", return_value=None
                ):
                    self.assertTrue(agy_mod.do_patch_agy_orchestrator(str(p_a)))

                self.assertEqual(agy_mod.get_status(str(p_a))[0], "patched")
                self.assertEqual(agy_mod.get_orchestrator_status(str(p_a)), "patched")
                self.assertEqual(Path(str(p_a) + agy_mod.BAK_EXT).read_bytes(), sample)
                both_bytes_a = p_a.read_bytes()

                # --- Order B: Orchestrator unlock first -> Eligibility PATCH second ---
                p_b = Path(tmp) / ("b_" + name)
                p_b.write_bytes(sample)
                with contextlib.redirect_stdout(io.StringIO()), patch.object(
                    agy_mod, "_copy_to_user_bin", return_value=None
                ):
                    self.assertTrue(agy_mod.do_patch_agy_orchestrator(str(p_b)))

                self.assertEqual(agy_mod.get_status(str(p_b))[0], "unpatched")
                self.assertEqual(agy_mod.get_orchestrator_status(str(p_b)), "patched")
                self.assertEqual(Path(str(p_b) + agy_mod.BAK_EXT).read_bytes(), sample)

                # Restore works cleanly from Orchestrator-only state
                with patch("patcher.cli.confirmed", return_value=True), patch.object(
                    agy_mod, "_copy_to_user_bin", return_value=None
                ), contextlib.redirect_stdout(io.StringIO()):
                    agy_mod.do_restore_agy(str(p_b))
                self.assertEqual(p_b.read_bytes(), sample)

                # Re-apply Orchestrator first, then Eligibility PATCH -> identical combined output
                with contextlib.redirect_stdout(io.StringIO()), patch.object(
                    agy_mod, "_copy_to_user_bin", return_value=None
                ):
                    self.assertTrue(agy_mod.do_patch_agy_orchestrator(str(p_b)))
                    agy_mod.do_patch_agy(str(p_b))

                self.assertEqual(agy_mod.get_status(str(p_b))[0], "patched")
                self.assertEqual(agy_mod.get_orchestrator_status(str(p_b)), "patched")
                self.assertEqual(Path(str(p_b) + agy_mod.BAK_EXT).read_bytes(), sample)
                self.assertEqual(p_b.read_bytes(), both_bytes_a)

            # --- Partial Orchestrator state (Go CLI unlocked, Hub UI still unpatched) ---
            cli_only_orch = bytearray(full_x64)
            orch_patches = []
            for _st, offsets, concrete in agy_mod.CLI_ORCH_GATE.resolve_all(cli_only_orch):
                for off in offsets:
                    orch_patches.append((off, concrete))
            cli_only_orch = bytes(apply_patches_to_data(cli_only_orch, orch_patches))
            partial_p = Path(tmp) / "agy_partial_orch.exe"
            partial_bak = Path(str(partial_p) + agy_mod.BAK_EXT)
            partial_p.write_bytes(cli_only_orch)
            partial_bak.write_bytes(full_x64)

            self.assertEqual(agy_mod.get_status(str(partial_p))[0], "unpatched")
            self.assertEqual(agy_mod.get_orchestrator_status(str(partial_p)), "partial")
            with contextlib.redirect_stdout(io.StringIO()), patch.object(
                agy_mod, "_copy_to_user_bin", return_value=None
            ):
                self.assertTrue(agy_mod.do_patch_agy_orchestrator(str(partial_p)))
            self.assertEqual(agy_mod.get_orchestrator_status(str(partial_p)), "patched")
            self.assertEqual(agy_mod.get_status(str(partial_p))[0], "unpatched")
            self.assertEqual(partial_bak.read_bytes(), full_x64)

            # --- Bundled IDE backend (`patch_bundle` / `restore_bundle`) interoperability ---
            for order in ("ide_then_orch", "orch_then_ide"):
                ide_root = Path(tmp) / ("ide_" + order)
                main_js = ide_root / "out" / "main.js"
                loader_js = ide_root / "extensions" / "agy" / "vscode" / "extension.js"
                gemini_bin = ide_root / "gemini_bin" / "agy.exe"
                for p in (main_js, loader_js, gemini_bin):
                    p.parent.mkdir(parents=True, exist_ok=True)
                main_js.write_text("resetIsTierGCPTos(),this.foo.isGoogleInternal", encoding="utf-8")
                loader_js.write_text(MODERN_LOADER_JS, encoding="utf-8")
                gemini_bin.write_bytes(full_x64)

                with patch("patcher.ide.backend.find_gemini_antigravity_binary", return_value=str(gemini_bin)), \
                     contextlib.redirect_stdout(io.StringIO()):
                    if order == "ide_then_orch":
                        self.assertTrue(patch_bundle(str(main_js)))
                        self.assertEqual(agy_mod.get_orchestrator_status(str(gemini_bin)), "unpatched")
                        self.assertTrue(agy_mod.do_patch_agy_orchestrator(str(gemini_bin), copy_to_user_bin=False))
                    else:
                        self.assertTrue(agy_mod.do_patch_agy_orchestrator(str(gemini_bin), copy_to_user_bin=False))
                        self.assertEqual(bundle_status(str(main_js))["agy backend"], "unpatched")
                        self.assertTrue(patch_bundle(str(main_js)))

                    self.assertEqual(bundle_status(str(main_js)), {"bundled installer": "patched", "agy backend": "patched"})
                    self.assertEqual(agy_mod.get_orchestrator_status(str(gemini_bin)), "patched")
                    self.assertEqual(Path(str(gemini_bin) + ".agybak").read_bytes(), full_x64)

                    self.assertTrue(restore_bundle(str(main_js)))
                    self.assertEqual(gemini_bin.read_bytes(), full_x64)
                    self.assertEqual(loader_js.read_text(encoding="utf-8"), MODERN_LOADER_JS)

            # --- Incomplete AtomicGateGroup must fail Orchestrator without breaking eligibility ---
            broken_orch = _build_pe64(
                b"\x90" * 32
                + UNPATCHED_MGR_X64
                + b"\x90" * 32
                + UNPATCHED_CLI_X64_CORE
                + b"\x90" * 32
                + UNPATCHED_ORCH_X64[:40],  # Only HEAD sub-gate, missing SEEN and CMP
                b"rodata",
            )
            broken_p = Path(tmp) / "agy_broken.exe"
            broken_p.write_bytes(broken_orch)
            self.assertEqual(agy_mod.get_status(str(broken_p))[0], "unpatched")
            self.assertEqual(agy_mod.get_orchestrator_status(str(broken_p)), "unknown")
            with self.assertRaises(ValueError):
                agy_mod.transform_agy_orchestrator(broken_orch)
            # Eligibility backend transform still succeeds cleanly
            _, b_st, _ = transform_backend(broken_orch)
            self.assertEqual(b_st, "unpatched")

    def test_cli_status_helpers_keep_eligibility_and_orchestrator_separate(self):
        orig_mgr = _build_pe64(
            b"\x90" * 32 + UNPATCHED_MGR_X64 + b"\x90" * 32,
            b"AuthResult.ineligible\x00" + _make_embedded_zip(RENDERER_237_JS),
        )
        orig_agy = _build_pe64(
            b"\x90" * 32 + UNPATCHED_MGR_X64 + b"\x90" * 32 + UNPATCHED_CLI_X64_CORE + b"\x90" * 32 + UNPATCHED_ORCH_X64,
            _make_embedded_zip(RENDERER_237_JS),
        )
        with tempfile.TemporaryDirectory() as tmp:
            mgr_p = Path(tmp) / "language_server.exe"
            agy_p = Path(tmp) / "agy.exe"
            mgr_p.write_bytes(orig_mgr)
            agy_p.write_bytes(orig_agy)

            (m_patch, _), (m_orch, _) = _format_mgr_info(str(mgr_p))
            self.assertNotIn("Orchestrator", m_patch)
            self.assertEqual(m_orch, _format_orch_status_label("unpatched")[0])

            (a_patch, _), (a_orch, _) = _format_agy_info(str(agy_p))
            self.assertNotIn("Orchestrator", a_patch)
            self.assertEqual(a_orch, _format_orch_status_label("unpatched")[0])

            (v_patch, _), (v_orch, _) = _format_vscode_backend_info(str(agy_p))
            self.assertNotIn("Orchestrator", v_patch)
            self.assertEqual(v_orch, _format_orch_status_label("unpatched")[0])


if __name__ == "__main__":
    unittest.main()
