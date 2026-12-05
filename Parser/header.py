"""Decode V8 code-cache (.jsc) headers and resolve V8/Node.js/Electron versions.

Uses V8's Version::Hash() bit-mixing algorithm (both 64-bit and 32-bit, forward
and reverse fold orders) to match header version hashes against official Node.js
and Electron release indexes using only Python's standard library, with an
offline fallback table.
"""

import json
import os
import re
import struct
import sys
import urllib.error
import urllib.request
from typing import Dict, List, Optional, Set, Tuple, Union

MAGIC_XOR = 0xC0DE0000
LEGACY_SIZE = 24
MODERN_SIZE = 28

NODE_RELEASES_URL = "https://nodejs.org/dist/index.json"
ELECTRON_RELEASES_URL = "https://releases.electronjs.org/releases.json"

_RELEASE_CACHE: Optional[List[Dict[str, str]]] = None

# Offline fallback matrix (hashes are computed dynamically via v8_version_hashes)
OFFLINE_VERSIONS: List[Dict[str, str]] = [
    {"v8": "13.6.233.17", "node": "v24.x", "electron": "v35.x, v36.x"},
    {"v8": "12.9.202.28", "node": "v23.x", "electron": "v34.x"},
    {"v8": "12.4.254.21", "node": "v22.x", "electron": "v31.x - v33.x"},
    {"v8": "11.8.172.17", "node": "v21.x", "electron": "v28.x - v30.x"},
    {"v8": "11.3.244.8", "node": "v20.x", "electron": "v25.x - v27.x"},
    {"v8": "10.8.168.25", "node": "v19.x", "electron": "v23.x, v24.x"},
    {"v8": "10.2.154.26", "node": "v18.x", "electron": "v20.x - v22.x"},
    {"v8": "9.4.146.24", "node": "v16.x", "electron": "v15.x - v19.x"},
    {"v8": "8.4.371.19", "node": "v14.x", "electron": "v10.x - v12.x"},
    {"v8": "7.8.279.23", "node": "v12.x", "electron": "v7.x - v9.x"},
    {"v8": "6.8.275.32", "node": "v10.x", "electron": "v3.x - v5.x"},
]


def hash_value_unsigned(v: int) -> int:
    """V8 base::hash_value(unsigned) 32-bit integer hash."""
    v = ((v << 15) - v - 1) & 0xFFFFFFFF
    v = (v ^ (v >> 12)) & 0xFFFFFFFF
    v = (v + (v << 2)) & 0xFFFFFFFF
    v = (v ^ (v >> 4)) & 0xFFFFFFFF
    v = (v * 2057) & 0xFFFFFFFF
    v = (v ^ (v >> 16)) & 0xFFFFFFFF
    return v


def hash_combine_64(seed: int, value: int) -> int:
    """V8 base::hash_combine for 64-bit size_t (MurmurHash64A-style mix)."""
    m = 0xC6A4A7935BD1E995
    r = 47
    value = (value * m) & 0xFFFFFFFFFFFFFFFF
    value = (value ^ (value >> r)) & 0xFFFFFFFFFFFFFFFF
    value = (value * m) & 0xFFFFFFFFFFFFFFFF
    seed = (seed ^ value) & 0xFFFFFFFFFFFFFFFF
    seed = (seed * m) & 0xFFFFFFFFFFFFFFFF
    return seed


def hash_combine_32(seed: int, value: int) -> int:
    """V8 base::hash_combine for 32-bit size_t (MurmurHash3-style mix)."""
    c1 = 0xCC9E2D51
    c2 = 0x1B873593
    value = (value * c1) & 0xFFFFFFFF
    value = ((value >> 15) | (value << 17)) & 0xFFFFFFFF
    value = (value * c2) & 0xFFFFFFFF
    seed = (seed ^ value) & 0xFFFFFFFF
    seed = ((seed >> 13) | (seed << 19)) & 0xFFFFFFFF
    seed = (seed * 5 + 0xE6546B64) & 0xFFFFFFFF
    return seed


def v8_version_hashes(major: int, minor: int, build: int, patch: int) -> Set[int]:
    """Return all valid V8 Version::Hash() uint32 values for (major, minor, build, patch).

    Covers both 64-bit and 32-bit builds as well as both forward
    (major..patch, newer V8) and reverse (patch..major, older V8) fold orders.
    """
    parts = (major, minor, build, patch)
    hashes: Set[int] = set()
    for combine in (hash_combine_64, hash_combine_32):
        for order in (parts, parts[::-1]):
            seed = 0
            for comp in order:
                seed = combine(seed, hash_value_unsigned(comp))
            hashes.add(seed & 0xFFFFFFFF)
    return hashes


def parse_v8_version_tuple(v8_str: str) -> Optional[Tuple[int, int, int, int]]:
    """Parse a V8 version string like '13.6.233.17-node.63' into (13, 6, 233, 17)."""
    if not v8_str:
        return None
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)(?:\.(\d+))?", v8_str.strip())
    if not m:
        return None
    return (
        int(m.group(1)),
        int(m.group(2)),
        int(m.group(3)),
        int(m.group(4)) if m.group(4) is not None else 0,
    )


def _fetch_json(url: str, timeout: int = 10) -> list:
    req = urllib.request.Request(url, headers={"User-Agent": "View8"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_release_versions(timeout: int = 10) -> List[Dict[str, str]]:
    """Fetch Node.js and Electron release version metadata (cached in-process)."""
    global _RELEASE_CACHE
    if _RELEASE_CACHE is not None:
        return _RELEASE_CACHE

    entries: List[Dict[str, str]] = []
    try:
        for item in _fetch_json(NODE_RELEASES_URL, timeout=timeout):
            if item.get("v8"):
                entries.append({
                    "source": "node",
                    "v8": str(item["v8"]),
                    "release": str(item.get("version", "")),
                })
    except (OSError, urllib.error.URLError, ValueError):
        pass

    try:
        for item in _fetch_json(ELECTRON_RELEASES_URL, timeout=timeout):
            if item.get("v8"):
                entries.append({
                    "source": "electron",
                    "v8": str(item["v8"]),
                    "release": f"v{item['version']}" if item.get("version") else "",
                })
    except (OSError, urllib.error.URLError, ValueError):
        pass

    if entries:
        _RELEASE_CACHE = entries
    return entries


def _summarize_releases(releases: List[str], limit: int = 4) -> str:
    if not releases:
        return "Unknown"
    unique = list(dict.fromkeys(releases))
    if len(unique) <= limit:
        return ", ".join(unique)
    return f"{unique[0]} .. {unique[-1]} ({len(unique)} releases)"


def decode_header(data: bytes, total_size: Optional[int] = None) -> Dict[str, Union[str, int, None]]:
    """Decode the header of raw .jsc bytes."""
    if len(data) < LEGACY_SIZE:
        raise ValueError(f"file too small for a header: {len(data)} bytes")

    magic = struct.unpack_from("<I", data, 0)[0]
    if (magic & 0xFFFF0000) != MAGIC_XOR:
        raise ValueError(
            f"invalid V8 code-cache magic 0x{magic:08x} (expected 0xC0DE****)"
        )

    file_len = total_size if total_size is not None else len(data)

    candidates = []
    for size in (MODERN_SIZE, LEGACY_SIZE):
        if len(data) < size:
            continue
        aligned = (size + 7) & ~7  # POINTER_SIZE_ALIGN on 64-bit
        if size == MODERN_SIZE:
            (magic_m, ver, src, flags, ro, pay, chk) = struct.unpack_from("<7I", data, 0)
            if pay <= file_len - aligned:
                candidates.append({
                    "layout": "modern",
                    "magic": magic_m,
                    "version_hash": ver,
                    "source_hash": src,
                    "flag_hash": flags,
                    "ro_snapshot_checksum": ro,
                    "payload_length": pay,
                    "checksum": chk,
                    "header_size": aligned,
                    "payload_offset": aligned,
                    "trailing_bytes": file_len - aligned - pay,
                })
        else:
            (magic_l, ver, src, flags, pay, chk) = struct.unpack_from("<6I", data, 0)
            if pay <= file_len - aligned:
                candidates.append({
                    "layout": "legacy",
                    "magic": magic_l,
                    "version_hash": ver,
                    "source_hash": src,
                    "flag_hash": flags,
                    "ro_snapshot_checksum": None,
                    "payload_length": pay,
                    "checksum": chk,
                    "header_size": aligned,
                    "payload_offset": aligned,
                    "trailing_bytes": file_len - aligned - pay,
                })

    if candidates:
        for cand in candidates:
            if cand["trailing_bytes"] == 0:
                return cand
        return candidates[0]

    raise ValueError(
        f"payload length fits neither header layout (file size {file_len}). Not a V8 code cache, or truncated."
    )


def read_header_from_file(file_path: str) -> Dict[str, Union[str, int, None]]:
    """Read and decode header directly from a file path."""
    total_size = os.path.getsize(file_path)
    with open(file_path, "rb") as f:
        data = f.read(64)
    return decode_header(data, total_size=total_size)


def find_version_info(
    header: Dict[str, Union[str, int, None]],
    online: bool = True,
) -> Dict[str, str]:
    """Resolve V8, Node.js, and Electron versions from a decoded .jsc header."""
    ver_hash = header.get("version_hash")

    if isinstance(ver_hash, int):
        # 1. Exact hash match against online Node.js + Electron release indexes
        if online:
            matched_v8: Optional[str] = None
            node_hits: List[str] = []
            electron_hits: List[str] = []
            for entry in fetch_release_versions():
                tup = parse_v8_version_tuple(entry["v8"])
                if tup and ver_hash in v8_version_hashes(*tup):
                    if matched_v8 is None:
                        matched_v8 = ".".join(str(x) for x in tup)
                    if entry["source"] == "node" and entry["release"]:
                        node_hits.append(entry["release"])
                    elif entry["source"] == "electron" and entry["release"]:
                        electron_hits.append(entry["release"])
            if matched_v8 is not None:
                return {
                    "v8": matched_v8,
                    "node": _summarize_releases(node_hits),
                    "electron": _summarize_releases(electron_hits),
                    "confidence": "exact",
                }

        # 2. Exact hash match against offline fallback table
        for entry in OFFLINE_VERSIONS:
            tup = parse_v8_version_tuple(entry["v8"])
            if tup and ver_hash in v8_version_hashes(*tup):
                return {
                    "v8": entry["v8"],
                    "node": entry["node"],
                    "electron": entry["electron"],
                    "confidence": "exact",
                }

    # 3. Unknown hash: report layout-based fallback honestly as unknown/inferred
    return {
        "v8": "Unknown",
        "node": "Unknown",
        "electron": "Unknown",
        "confidence": "unknown",
    }


def detect_and_print_version(file_path: str, online: bool = True) -> bool:
    """Detect and print V8, Node.js, and Electron versions for a .jsc file."""
    try:
        header = read_header_from_file(file_path)
    except Exception as e:
        sys.stderr.write(f"Error reading header from {file_path}: {e}\n")
        return False

    info = find_version_info(header, online=online)
    ver_hash_str = f"0x{header['version_hash']:08X}" if header.get("version_hash") is not None else "unknown"
    ro_chk = header.get("ro_snapshot_checksum")
    ro_chk_str = f"0x{ro_chk:08X}" if ro_chk is not None else "n/a"

    print("==================================================")
    print("V8 Code-Cache (.jsc) Version Information")
    print("==================================================")
    print(f"Target File:      {os.path.abspath(file_path)}")
    print(f"Header Layout:    {header['layout']} ({header['header_size']} bytes, payload: {header['payload_length']} bytes)")
    print(f"Version Hash:     {ver_hash_str}")
    print(f"RO Checksum:      {ro_chk_str}")
    print(f"V8 Version:       {info['v8']} ({info['confidence']})")
    print(f"Node.js Version:  {info['node']}")
    print(f"Electron Version: {info['electron']}")
    print("==================================================")
    return True
