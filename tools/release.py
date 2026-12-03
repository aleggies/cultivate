#!/usr/bin/env python3
"""Stamp a new Cultivate release.

    python3 tools/release.py 1.2.0 "What changed, in one line"

- Version must be higher than the current one (semver).
- Stamps APP_VERSION in app/index.html and VERSION in app/sw.js.
- Writes app/version.json with the SHA-256 of every shipped file (decoded from *.b64).
- Appends to CHANGELOG.md.
The server and the phone both refuse a release whose files don't match these hashes.
"""
import base64, datetime, hashlib, json, pathlib, re, sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP = ROOT / "docs"
SHIP = ["index.html", "sw.js", "manifest.webmanifest", "icon-192.png", "icon-512.png"]


def semver(v):
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", v)
    if not m:
        sys.exit(f"bad version {v!r} — use X.Y.Z")
    return tuple(map(int, m.groups()))


def file_bytes(name):
    p = APP / name
    if p.exists():
        return p.read_bytes()
    b = APP / (name + ".b64")
    if b.exists():
        return base64.b64decode(b.read_text().strip(), validate=True)
    sys.exit(f"missing docs/{name}")


def manifest(version, notes):
    files = {n: hashlib.sha256(file_bytes(n)).hexdigest() for n in SHIP}
    return {"version": version, "released": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "notes": notes, "files": files}


def main():
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    version, notes = sys.argv[1], sys.argv[2]
    vj = APP / "version.json"
    if vj.exists():
        old = json.loads(vj.read_text())["version"]
        if semver(version) <= semver(old):
            sys.exit(f"version {version} must be higher than current {old}")
    else:
        semver(version)
    idx = (APP / "index.html").read_text()
    idx, n1 = re.subn(r"const APP_VERSION='[^']*'", f"const APP_VERSION='{version}'", idx)
    sw = (APP / "sw.js").read_text()
    sw, n2 = re.subn(r"const VERSION = '[^']*'", f"const VERSION = '{version}'", sw)
    if n1 != 1 or n2 != 1:
        sys.exit("could not stamp version markers")
    (APP / "index.html").write_text(idx)
    (APP / "sw.js").write_text(sw)
    m = manifest(version, notes)
    vj.write_text(json.dumps(m, indent=2) + "\n")
    cl = ROOT / "CHANGELOG.md"
    prev = cl.read_text() if cl.exists() else "# Changelog\n"
    head, _, rest = prev.partition("\n")
    cl.write_text(f"{head}\n\n## v{version} — {m['released'][:10]}\n{notes}\n{rest}")
    print(f"stamped v{version}")


if __name__ == "__main__":
    main()
