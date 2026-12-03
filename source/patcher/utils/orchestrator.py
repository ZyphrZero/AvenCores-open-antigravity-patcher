"""In-place embedded renderer (ZIP main.js) Orchestrator role-filter patcher.

Antigravity APP (`language_server`) and monolithic Antigravity CLI (`agy`) binaries
embed a deflate-compressed `main.js` bundle inside an uncompressed ZIP archive for the
desktop / remote-control Hub UI.  Removing the `orchestrator-model-roles` Set membership
check (`d.has(...)`) while preserving all model eligibility guards (`!disabled`,
`!isCustom`, `!== UNSPECIFIED`, `!coordinator`, `modelId !== undefined`) exposes every
eligible chat model on the account in both the Orchestrator and Executor role pickers
without altering each role's default model resolution or binary file size.

Embedded ZIP patching approach adapted from Fanch-hui/agy-lab (MIT License).
"""

import re
import struct
import zlib

RENDERER_ROLE_MARKER = "/*agy-orch*/"
RENDERER_ROLE_DESC = "orchestrator role filter off (embedded UI)"

# Matches the minified role-picker filter across variable renamings while requiring
# exact structural anchors (`==="orchestrator"`, `.orchestrators:`, `.executors`,
# `.filter(`, `.modelId!==void 0`, `.has(`, `.modelId.replace(`).
ROLE_FILTER_RE = re.compile(
    r'var (?P<set>[A-Za-z_$][\w$]*)=new Set\((?P<role>[A-Za-z_$][\w$]*)==="orchestrator"\?'
    r'(?P<cfg>[A-Za-z_$][\w$]*)\.orchestrators:(?P=cfg)\.executors\);'
    r'(?P<keep>return (?P<arr>[A-Za-z_$][\w$]*)\.filter\((?P<item>[A-Za-z_$][\w$]*)=>'
    r'[^;{}]+?(?P=item)\.modelId!==void 0)'
    r'&&(?P=set)\.has\((?P=item)\.modelId\.replace\([A-Za-z_$][\w$]*,""\)\)'
)


def find_embedded_renderer(data):
    """Locate the unique embedded `main.js` ZIP entry inside `data` (bytes/bytearray/mmap).

    Returns `(local_off, central_off, data_start, compressed_size)` when present, or
    `None` when the binary contains no embedded `main.js` ZIP entry (e.g. older builds
    or minimal unit-test fixtures).  Raises `ValueError` if an embedded `main.js` entry
    exists with an unsupported or inconsistent ZIP layout.
    """
    n = len(data)
    if n < 98:
        return None

    local_matches = []
    start = 0
    while True:
        idx = data.find(b"main.js", start)
        if idx < 0:
            break
        if idx >= 30 and data[idx - 30 : idx - 26] == b"PK\x03\x04":
            hdr = bytes(data[idx - 30 : idx])
            name_len = struct.unpack_from("<H", hdr, 26)[0]
            if name_len == 7:
                local_matches.append(idx - 30)
        start = idx + 7

    if not local_matches:
        return None
    if len(local_matches) != 1:
        raise ValueError(
            f"Embedded renderer local ZIP entry is not unique (found {len(local_matches)})"
        )

    local = local_matches[0]
    local_hdr = bytes(data[local : local + 30])
    flags, method = struct.unpack_from("<HH", local_hdr, 6)
    crc, size, raw_size = struct.unpack_from("<III", local_hdr, 14)
    name_len, extra_len = struct.unpack_from("<HH", local_hdr, 26)
    # Allow bit 11 (UTF-8 filename flag) while rejecting encryption / data descriptors.
    if (flags & ~0x0800) != 0 or method != 8:
        raise ValueError("Embedded renderer ZIP layout is unsupported")

    data_start = local + 30 + name_len + extra_len
    if data_start + size > n:
        raise ValueError("Embedded renderer ZIP payload is truncated")

    central_matches = []
    pos = data_start + size
    while True:
        pos = data.find(b"main.js", pos)
        if pos < 0:
            break
        if pos >= 46 and data[pos - 46 : pos - 42] == b"PK\x01\x02":
            c_off = pos - 46
            c_hdr = bytes(data[c_off : c_off + 46])
            c_name_len = struct.unpack_from("<H", c_hdr, 28)[0]
            if c_name_len == 7 and struct.unpack_from("<III", c_hdr, 16) == (crc, size, raw_size):
                central_matches.append(c_off)
        pos += 7

    if len(central_matches) != 1:
        raise ValueError(
            f"Embedded renderer central ZIP entry is not unique (found {len(central_matches)})"
        )

    central = central_matches[0]
    c_hdr = bytes(data[central : central + 46])
    local_offset = struct.unpack_from("<I", c_hdr, 42)[0]
    archive_start = local - local_offset
    if archive_start < 0:
        raise ValueError("Embedded renderer ZIP archive start offset is invalid")

    eocd = data.find(b"PK\x05\x06", central)
    if eocd < 0 or eocd + 22 > n:
        raise ValueError("Embedded renderer ZIP directory is incomplete")
    eocd_hdr = bytes(data[eocd : eocd + 22])
    central_size, central_offset = struct.unpack_from("<II", eocd_hdr, 12)
    if eocd - central_size - central_offset != archive_start:
        raise ValueError("Embedded renderer ZIP offsets are inconsistent")

    return local, central, data_start, size


def _read_renderer_source(data, data_start, size):
    try:
        raw = zlib.decompress(bytes(data[data_start : data_start + size]), -15)
        return raw.decode("utf-8")
    except (zlib.error, UnicodeDecodeError) as exc:
        raise ValueError(f"Embedded renderer decompression failed: {exc}") from exc


def patch_renderer_source(source):
    """Transform `main.js` text.

    Returns `(new_source, status)` where `status` is `'applied'`, `'patched'`, or
    `'not_applicable'`.  Raises `ValueError` when Orchestrator role configuration is
    present in `source` but the picker filter no longer matches the expected AST shape.
    """
    if RENDERER_ROLE_MARKER in source:
        if ROLE_FILTER_RE.search(source):
            raise ValueError("Embedded renderer is in an inconsistent partially patched state")
        return source, "patched"

    matches = list(ROLE_FILTER_RE.finditer(source))
    if len(matches) == 1:
        patched = ROLE_FILTER_RE.sub(RENDERER_ROLE_MARKER + r"\g<keep>", source, count=1)
        return patched, "applied"
    if len(matches) > 1:
        raise ValueError(
            f"Unsupported embedded renderer: expected 1 Orchestrator role filter, found {len(matches)}"
        )
    if ".orchestrators:" in source:
        raise ValueError("Unsupported embedded renderer: Orchestrator role filter format changed")
    return source, "not_applicable"


def renderer_role_state(data):
    """Inspect `data` and return `'unpatched'`, `'patched'`, or `'not_applicable'`.

    Raises `ValueError` if an embedded renderer exists with a corrupted ZIP structure or
    an unrecognized Orchestrator role filter variant.
    """
    located = find_embedded_renderer(data)
    if located is None:
        return "not_applicable"
    _local, _central, data_start, size = located
    source = _read_renderer_source(data, data_start, size)
    if RENDERER_ROLE_MARKER in source:
        return "partial" if ROLE_FILTER_RE.search(source) else "patched"
    matches = list(ROLE_FILTER_RE.finditer(source))
    if len(matches) == 1:
        return "unpatched"
    if len(matches) > 1:
        raise ValueError(
            f"Unsupported embedded renderer: expected 1 Orchestrator role filter, found {len(matches)}"
        )
    if ".orchestrators:" in source:
        raise ValueError("Unsupported embedded renderer: Orchestrator role filter format changed")
    return "not_applicable"


def _compress_raw_deflate(payload, max_size):
    for level in (6, 9):
        compressor = zlib.compressobj(level=level, wbits=-15)
        compressed = compressor.compress(payload) + compressor.flush()
        if len(compressed) <= max_size:
            return compressed
    raise ValueError(
        f"Patched embedded renderer ({len(compressed)} B) exceeds original ZIP slot ({max_size} B)"
    )


def apply_renderer_role_patch(data):
    """Patch the embedded `main.js` ZIP entry inside `data` in place without changing total size.

    Returns `(updated_data, status, write_spans)` where:
      - `status` is `'applied'`, `'patched'`, or `'not_applicable'`;
      - `write_spans` is a list of `(start, end)` byte intervals modified in `updated_data`.
    """
    located = find_embedded_renderer(data)
    if located is None:
        return data, "not_applicable", []

    local, central, data_start, size = located
    source = _read_renderer_source(data, data_start, size)
    patched_source, status = patch_renderer_source(source)
    if status != "applied":
        return data, status, []

    updated_bytes = patched_source.encode("utf-8")
    compressed = _compress_raw_deflate(updated_bytes, size)
    crc = zlib.crc32(updated_bytes) & 0xFFFFFFFF
    metadata = struct.pack("<III", crc, len(compressed), len(updated_bytes))

    buf = data if isinstance(data, bytearray) else bytearray(data)
    buf[local + 14 : local + 26] = metadata
    buf[central + 16 : central + 28] = metadata
    buf[data_start : data_start + size] = compressed + (b"\x00" * (size - len(compressed)))

    spans = [
        (local + 14, local + 26),
        (data_start, data_start + size),
        (central + 16, central + 28),
    ]
    if isinstance(data, bytes):
        return bytes(buf), "applied", spans
    return buf, "applied", spans
