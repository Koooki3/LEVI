"""Verify an explicitly allowlisted review directory without changing it."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import sys
import unicodedata


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def portable_name(name):
    if not isinstance(name, str) or not name or "\\" in name or ":" in name:
        raise ValueError(f"invalid relative path: {name!r}")
    parts = name.split("/")
    if any(not p or p.startswith(".") or p.endswith((" ", ".")) or
           re.search(r'[<>"|?*\x00-\x1f]', p) or
           re.fullmatch(r"(?i:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", p)
           for p in parts) or PurePosixPath(name).is_absolute():
        raise ValueError(f"invalid relative path: {name!r}")
    return unicodedata.normalize("NFC", name).casefold()


def reject_link(path):
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        raise ValueError(f"link or reparse point: {path}")
    return info


def load_manifest(path):
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)
    if not isinstance(data, dict) or set(data) != {"files"} or not isinstance(data["files"], dict):
        raise ValueError("manifest must contain a files object")
    if not data["files"]:
        raise ValueError("empty allowlist")
    seen = set()
    for name, digest in data["files"].items():
        key = portable_name(name)
        if key in seen:
            raise ValueError(f"duplicate portable path: {name!r}")
        seen.add(key)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError(f"invalid SHA256: {name!r}")
    return data["files"]


def verify(root, manifest):
    root = Path(os.path.abspath(root))
    manifest = Path(os.path.abspath(manifest))
    for path in (*reversed(root.parents), root, *reversed(manifest.parents), manifest):
        reject_link(path)
    if root == manifest or root in manifest.parents:
        raise ValueError("manifest must be outside the review directory")
    if not root.is_dir() or not manifest.is_file():
        raise ValueError("root must be a directory and manifest a file")
    allowed = load_manifest(manifest)
    expected_dirs = {str(parent) for name in allowed for parent in PurePosixPath(name).parents
                     if str(parent) != "."}
    actual = set()
    names = set()

    def visit(directory):
        for path in sorted(directory.iterdir()):
            name = path.relative_to(root).as_posix()
            key = portable_name(name)
            if key in names:
                raise ValueError(f"duplicate portable path: {name!r}")
            names.add(key)
            info = reject_link(path)
            if getattr(info, "st_file_attributes", 0) & 0x2:
                raise ValueError(f"hidden entry: {name!r}")
            if stat.S_ISDIR(info.st_mode):
                if name not in expected_dirs:
                    raise ValueError(f"unexpected directory: {name!r}")
                visit(path)
            elif stat.S_ISREG(info.st_mode):
                if info.st_nlink > 1:
                    raise ValueError(f"hard link: {name!r}")
                if name not in allowed:
                    raise ValueError(f"unexpected file: {name!r}")
                digest = hashlib.sha256()
                with path.open("rb") as stream:
                    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                        digest.update(chunk)
                if digest.hexdigest() != allowed[name]:
                    raise ValueError(f"SHA256 mismatch: {name!r}")
                actual.add(name)
            else:
                raise ValueError(f"non-regular entry: {name!r}")

    visit(root)
    missing = sorted(set(allowed) - actual)
    if missing:
        raise ValueError(f"missing files: {missing!r}")
    return len(actual)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    args = parser.parse_args()
    try:
        count = verify(args.root, args.manifest)
    except (OSError, ValueError, UnicodeError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print(f"PASS: {count} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
