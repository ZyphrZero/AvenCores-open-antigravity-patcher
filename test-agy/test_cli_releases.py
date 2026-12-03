#!/usr/bin/env python3
"""Compatibility test suite for agy binary gates against official Antigravity CLI releases.

Downloads all release archives from https://github.com/google-antigravity/antigravity-cli/releases
(or the tag specified in AGY_RELEASE_TAG), extracts the CLI binaries (antigravity[.exe]),
and verifies:
  1. all expected gate signatures match (status is not "unknown");
  2. each fresh official binary reports status "unpatched";
  3. full patch -> "patched" -> restore -> "unpatched" round-trip on a temporary copy
     (downloaded originals are never modified).

Uses the Python standard library only.

Run from the repository root:
    python test-agy/test_cli_releases.py
    python -m unittest discover -s test-agy -v

Environment variables:
    AGY_RELEASE_TAG - test a specific release tag instead of latest (e.g. 1.5.22)
    AGY_TEST_CACHE  - directory to cache downloaded archives across runs (~700 MB for 8 archives)
    GITHUB_TOKEN    - optional GitHub API token to avoid anonymous rate limits
"""
import hashlib
import json
import os
import shutil
import sys
import tarfile
import tempfile
import unittest
import urllib.error
import urllib.request
import zipfile

REPO = "google-antigravity/antigravity-cli"
API_BASE = "https://api.github.com/repos/%s/releases" % REPO
RELEASES_PAGE = "https://github.com/%s/releases" % REPO
# CLI binary filenames inside archives (official archives ship `antigravity[.exe]`,
# while installed copies and the VS Code extension also use `agy[.exe]`).
BINARY_NAMES = ("agy", "agy.exe", "antigravity", "antigravity.exe")
USER_AGENT = "open-antigravity-patcher-compat-test"
ARCHIVE_SUFFIXES = (".tar.gz", ".tgz", ".zip")

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "source"))

from patcher.agy import patcher as agy  # noqa: E402
from patcher.utils.atomic import apply_patches_to_data  # noqa: E402
from patcher.utils.orchestrator import renderer_role_state  # noqa: E402

try:
    from patcher.ide.backend import transform_backend  # noqa: E402
except ModuleNotFoundError:
    transform_backend = None


def _request_json(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/vnd.github+json",
    })
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.load(resp)


def _download(url, dest, expected_size=None, attempts=3):
    """Download a file with retry on transient network failures."""
    error = None
    for _ in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=300) as resp, open(dest, "wb") as f:
                shutil.copyfileobj(resp, f, length=1024 * 1024)
            if expected_size and os.path.getsize(dest) != expected_size:
                raise IOError("size mismatch: got %d, expected %d"
                              % (os.path.getsize(dest), expected_size))
            return
        except Exception as e:  # noqa: BLE001 - retry loop, error re-raised below
            error = e
            try:
                os.unlink(dest)
            except OSError:
                pass
    raise error


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_within(base, target):
    base = os.path.normcase(os.path.abspath(base)) + os.sep
    return os.path.normcase(os.path.abspath(target)).startswith(base)


def _safe_extract_tar(archive, dest):
    with tarfile.open(archive, "r:*") as tf:
        for member in tf.getmembers():
            if not _is_within(dest, os.path.join(dest, member.name)):
                raise IOError("unsafe path in archive: %r" % member.name)
        try:
            tf.extractall(dest, filter="data")
        except TypeError:
            tf.extractall(dest)  # Python < 3.12 lacks the filter argument


def _safe_extract_zip(archive, dest):
    with zipfile.ZipFile(archive) as zf:
        for name in zf.namelist():
            if not _is_within(dest, os.path.join(dest, name)):
                raise IOError("unsafe path in archive: %r" % name)
        zf.extractall(dest)


def _find_agy_binaries(root):
    found = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if name in BINARY_NAMES:
                path = os.path.join(dirpath, name)
                if os.path.isfile(path) and not os.path.islink(path):
                    found.append(path)
    return sorted(found)


class CliReleaseCompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        tag = os.environ.get("AGY_RELEASE_TAG")
        api_url = "%s/tags/%s" % (API_BASE, tag) if tag else "%s/latest" % API_BASE
        try:
            release = _request_json(api_url)
        except (urllib.error.URLError, OSError) as e:
            raise unittest.SkipTest("no network access to GitHub API: %s" % e)

        cls.tag = release.get("tag_name", "?")
        assets = [a for a in release.get("assets", [])
                  if a.get("name", "").endswith(ARCHIVE_SUFFIXES)
                  and a.get("state") == "uploaded"]
        if not assets:
            raise unittest.SkipTest("release %s has no CLI archives" % cls.tag)

        cache_dir = os.environ.get("AGY_TEST_CACHE")
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)
            cls.workdir = cache_dir
            cls._cleanup = False
        else:
            cls.workdir = tempfile.mkdtemp(prefix="agy-release-test-")
            cls._cleanup = True

        print("\nRelease: %s (%d archives)" % (cls.tag, len(assets)))
        cls.cases = []     # [(asset_name, binary_path)]
        cls.problems = []  # [asset_name without agy binary]
        try:
            for asset in assets:
                cls._fetch_asset(release, asset)
        except (urllib.error.URLError, OSError) as e:
            raise unittest.SkipTest("network error while downloading: %s" % e)

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, "_cleanup", False):
            shutil.rmtree(cls.workdir, ignore_errors=True)
        super().tearDownClass()

    @classmethod
    def _fetch_asset(cls, release, asset):
        name = asset["name"]
        url = asset["browser_download_url"]
        size = asset.get("size")
        digest = (asset.get("digest") or "")
        archive = os.path.join(cls.workdir, "%s__%s" % (cls.tag, name))

        if os.path.isfile(archive) and size and os.path.getsize(archive) == size:
            print("  cached %s (%.1f MB)" % (name, size / 1024 / 1024))
        else:
            print("  downloading %s (%.1f MB)..." % (name, (size or 0) / 1024 / 1024))
            _download(url, archive, expected_size=size or None)

        if digest.startswith("sha256:") and _sha256(archive) != digest[7:]:
            raise IOError("sha256 mismatch for %s (see %s)" % (name, RELEASES_PAGE))

        dest = os.path.join(cls.workdir, "%s__%s extracted" % (cls.tag, name))
        if not os.path.isdir(dest):
            os.makedirs(dest, exist_ok=True)
            if name.endswith(".zip"):
                _safe_extract_zip(archive, dest)
            else:
                _safe_extract_tar(archive, dest)

        binaries = _find_agy_binaries(dest)
        if not binaries:
            cls.problems.append(name)
        for path in binaries:
            print("  found %s -> %s (%.1f MB)"
                  % (name, os.path.basename(path), os.path.getsize(path) / 1024 / 1024))
            cls.cases.append((name, path))

    def test_all_archives_contain_agy_binary(self):
        self.assertTrue(self.cases, "no CLI binaries %s found in release %s"
                        % (BINARY_NAMES, self.tag))
        self.assertEqual(self.problems, [],
                         "archives without CLI binary: %s" % self.problems)

    def test_signatures_known_and_unpatched(self):
        """Every fresh official binary is detected as unpatched for both eligibility and Orchestrator."""
        ver_parts = [int(p) for p in self.tag.lstrip("v").split(".") if p.isdigit()]
        for asset, path in self.cases:
            with self.subTest(asset=asset):
                status, _gate = agy.get_status(path)
                self.assertNotEqual(
                    status, "unknown",
                    "gate signature not found in %s (release %s unsupported?) - %s"
                    % (asset, self.tag, RELEASES_PAGE))
                self.assertEqual(
                    status, "unpatched",
                    "expected fresh 'unpatched' binary in %s, got %r" % (asset, status))
                orch_status = agy.get_orchestrator_status(path)
                if tuple(ver_parts) >= (1, 5, 22):
                    self.assertEqual(
                        orch_status, "unpatched",
                        "expected fresh Orchestrator 'unpatched' in %s, got %r" % (asset, orch_status))
                else:
                    self.assertIn(orch_status, ("unpatched", "not_applicable"))

    def test_modern_eligibility_gates_unique_per_arch(self):
        """1.5.21+ x64 & 1.5.22+ arm64: multi-gates match exactly once per arch without cross-arch hits."""
        ver_parts = [int(p) for p in self.tag.lstrip("v").split(".") if p.isdigit()]
        if tuple(ver_parts) < (1, 5, 21):
            self.skipTest("modern EligibilityError / rcx / w8 gates apply to >= 1.5.21")

        x64_gates = [
            agy.CLI_GATE_X64,
            agy.CLI_GATE_X64_RCX,
            agy.CLI_GATE_ELIG_ERR_X64,
            agy.CLI_EMBEDDED_AUTH_X64,
        ]
        arm_gates = [
            agy.CLI_GATE_ARM64_W2,
            agy.CLI_GATE_ELIG_ERR_ARM64,
            agy.CLI_EMBEDDED_AUTH_ARM64,
        ]
        if tuple(ver_parts) >= (1, 5, 22):
            x64_gates.extend([
                agy.CLI_ORCH_HEAD_X64,
                agy.CLI_ORCH_SEEN_X64,
                agy.CLI_ORCH_CMP_X64,
            ])
            arm_gates.extend([
                agy.CLI_GATE_ARM64_W8,
                agy.CLI_ORCH_HEAD_ARM64,
                agy.CLI_ORCH_CMP1_ARM64,
                agy.CLI_ORCH_CMP2_ARM64,
            ])

        for asset, path in self.cases:
            with open(path, "rb") as f:
                data = f.read()
            if tuple(ver_parts) >= (1, 5, 22):
                with self.subTest(asset=asset, gate="embedded renderer role filter"):
                    self.assertEqual(renderer_role_state(data), "unpatched")
            is_x64 = "_x64" in asset
            is_arm64 = "_arm64" in asset
            expected = x64_gates if is_x64 else arm_gates if is_arm64 else []
            forbidden = arm_gates if is_x64 else x64_gates if is_arm64 else []

            for gate in expected:
                with self.subTest(asset=asset, gate=gate.desc):
                    kind, offsets = gate.find(data)
                    self.assertEqual(kind, "unpatched")
                    self.assertEqual(
                        len(offsets), 1,
                        "%s: expected exactly 1 match for %r, got %d"
                        % (asset, gate.desc, len(offsets)),
                    )
            for gate in forbidden:
                with self.subTest(asset=asset, forbidden=gate.desc):
                    with self.assertRaises(LookupError):
                        gate.find(data)

    def test_patch_roundtrip_on_copies(self):
        """Verify decoupled eligibility, Orchestrator, and combined patch -> restore round-trips."""
        for asset, path in self.cases:
            with self.subTest(asset=asset):
                with open(path, "rb") as f:
                    original = f.read()
                orig_orch = agy.get_orchestrator_status_from_bytes(original)

                with tempfile.NamedTemporaryFile(prefix="agy-copy-", delete=False) as tmp:
                    copy_path = tmp.name
                try:
                    # 1. Eligibility-only PATCH (must match transform_backend and leave Orchestrator untouched)
                    patches = []
                    data = bytearray(original)
                    for gate_obj, _label in agy.ALL_GATES:
                        matches = gate_obj.resolve_all(data)
                        self.assertTrue(
                            matches, "%s: no gate matched fresh %s" % (asset, asset))
                        for kind, offsets, gate in matches:
                            with self.subTest(asset=asset, gate=gate.desc):
                                self.assertEqual(
                                    kind, "unpatched",
                                    "%s: gate %r already patched in fresh %s"
                                    % (asset, gate.desc, asset))
                            for off in offsets:
                                patches.append((off, gate))
                    for gate_obj, _label in getattr(agy, "OPTIONAL_GATES", ()):
                        try:
                            opt_matches = gate_obj.resolve_all(data)
                        except LookupError:
                            continue
                        for kind, offsets, gate in opt_matches:
                            with self.subTest(asset=asset, gate=gate.desc):
                                self.assertEqual(kind, "unpatched")
                            for off in offsets:
                                patches.append((off, gate))
                    self.assertTrue(patches, "no patches collected for %s" % asset)

                    elig_patched = bytes(apply_patches_to_data(bytearray(original), patches))
                    self.assertEqual(len(elig_patched), len(original),
                                     "eligibility patch changed file size for %s" % asset)
                    if transform_backend is not None:
                        backend_bytes, backend_state, _ = transform_backend(original)
                        self.assertEqual(backend_state, "unpatched")
                        self.assertEqual(
                            elig_patched, backend_bytes,
                            "do_patch_agy and transform_backend diverged on %s" % asset,
                        )
                    with open(copy_path, "wb") as f:
                        f.write(elig_patched)
                    self.assertEqual(
                        agy.get_status(copy_path)[0], "patched",
                        "eligibility-patched binary not detected for %s" % asset)
                    self.assertEqual(
                        agy.get_orchestrator_status(copy_path), orig_orch,
                        "eligibility patch unexpectedly altered Orchestrator status for %s" % asset)

                    # 2. Standalone Orchestrator-only unlock (must leave eligibility untouched)
                    orch_only, prev_orch, orch_applied = agy.transform_agy_orchestrator(original)
                    self.assertEqual(prev_orch, orig_orch)
                    self.assertEqual(len(orch_only), len(original),
                                     "Orchestrator unlock changed file size for %s" % asset)
                    with open(copy_path, "wb") as f:
                        f.write(orch_only)
                    self.assertEqual(
                        agy.get_status(copy_path)[0], "unpatched",
                        "Orchestrator unlock unexpectedly altered eligibility status for %s" % asset)
                    if orig_orch == "unpatched":
                        self.assertTrue(orch_applied)
                        self.assertEqual(agy.get_orchestrator_status(copy_path), "patched")

                    # 3. Combined Eligibility + Orchestrator unlock
                    combined, _prev2, _applied2 = agy.transform_agy_orchestrator(elig_patched)
                    self.assertEqual(len(combined), len(original))
                    with open(copy_path, "wb") as f:
                        f.write(combined)
                    self.assertEqual(agy.get_status(copy_path)[0], "patched")
                    if orig_orch == "unpatched":
                        self.assertEqual(agy.get_orchestrator_status(copy_path), "patched")

                    # 4. Restore byte-for-byte back to original
                    with open(copy_path, "wb") as f:
                        f.write(original)
                    with open(copy_path, "rb") as f:
                        self.assertEqual(f.read(), original)
                    self.assertEqual(
                        agy.get_status(copy_path)[0], "unpatched",
                        "restored binary not detected as unpatched for %s" % asset)
                    self.assertEqual(agy.get_orchestrator_status(copy_path), orig_orch)
                finally:
                    if os.path.exists(copy_path):
                        os.unlink(copy_path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
