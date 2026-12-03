#!/usr/bin/env python3
"""Cultivate host server — Python standard library only.

Runs on your PC (Windows, macOS or Linux) on your tailnet:
  * Every couple of minutes, fetches the private GitHub repo.
  * A new commit is only deployed if every file matches its SHA-256 in version.json,
    version markers agree, and the version is newer. Deploys are atomic (rename), the
    last few releases are kept, and a bad commit is rejected and never retried.
  * Serves the current release to your phone (bind to 127.0.0.1; expose with `tailscale serve`).
  * Receives daily data backups from the phone and keeps them (30 days of everything,
    plus one per month forever).

Usage:
  python3 cultivate_server.py --repo ~/cultivate/repo --data ~/cultivate/data
  python3 cultivate_server.py --repo ... --data ... --status | --check-once | --rollback
"""
import argparse, base64, datetime, hashlib, http.server, io, json, logging, os, re, shutil
import subprocess, sys, tarfile, tempfile, threading, time
from pathlib import Path
from urllib.parse import unquote, urlparse

SHIP = ["index.html", "sw.js", "manifest.webmanifest", "icon-192.png", "icon-512.png"]
SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,100}$")
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".json": "application/json",
         ".webmanifest": "application/manifest+json", ".png": "image/png", ".svg": "image/svg+xml"}
MAX_BACKUP = 25 * 1024 * 1024
log = logging.getLogger("cultivate")


def semver(v):
    m = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", str(v))
    if not m:
        raise ValueError(f"bad version {v!r}")
    return tuple(map(int, m.groups()))


def atomic_write(path: Path, data: bytes):
    tmp = path.with_name("." + path.name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(20):  # Windows: the target can be briefly locked by a reader
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05 * (attempt + 1))
    os.replace(tmp, path)


class Deployer:
    def __init__(self, repo, data, branch="main", keep=5):
        self.repo, self.data, self.branch, self.keep = Path(repo), Path(data), branch, keep
        self.releases = self.data / "releases"
        self.backups = self.data / "backups"
        for d in (self.releases, self.backups):
            d.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.last_check = None
        self.last_error = None
        self.rejected = set(self._read_json("rejected.json", []))

    # ---- state files ----
    def _read_json(self, name, default):
        try:
            return json.loads((self.data / name).read_text())
        except Exception:
            return default

    def _write_json(self, name, obj):
        atomic_write(self.data / name, json.dumps(obj, indent=2).encode())

    def current(self):
        cur = self._read_json("current.json", None)
        if cur and (self.releases / cur["name"] / "index.html").exists():
            return cur
        return None

    def current_dir(self):
        cur = self.current()
        return self.releases / cur["name"] if cur else None

    def _set_current(self, info):
        self._write_json("current.json", info)
        hist = self._read_json("history.json", [])
        hist.append(info)
        self._write_json("history.json", hist[-50:])

    # ---- git ----
    def _git(self, *args, binary=False):
        r = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, timeout=180)
        if r.returncode:
            raise RuntimeError(f"git {' '.join(args[:2])} failed: {r.stderr.decode(errors='replace').strip()[:300]}")
        return r.stdout if binary else r.stdout.decode().strip()

    def check(self):
        with self.lock:
            self.last_check = time.time()
            try:
                self._git("fetch", "--quiet", "origin", self.branch)
                rev = self._git("rev-parse", f"origin/{self.branch}")
            except Exception as e:
                self.last_error = f"fetch: {e}"
                log.warning(self.last_error)
                return False
            cur = self.current()
            if (cur and cur["commit"] == rev) or rev in self.rejected:
                return False
            try:
                self._deploy(rev)
                self.last_error = None
                return True
            except Exception as e:
                self.rejected.add(rev)
                self._write_json("rejected.json", sorted(self.rejected))
                self.last_error = f"rejected {rev[:7]}: {e}"
                log.error(self.last_error)
                return False

    def _deploy(self, rev):
        tar = self._git("archive", "--format=tar", rev, "app", binary=True)
        tmp = Path(tempfile.mkdtemp(dir=self.releases, prefix=".incoming-"))
        try:
            with tarfile.open(fileobj=io.BytesIO(tar)) as t:
                for m in t.getmembers():
                    if not m.isfile() or not m.name.startswith("app/"):
                        continue
                    name = m.name[4:]
                    if "/" in name or not SAFE_NAME.match(name):
                        continue
                    data = t.extractfile(m).read()
                    if name.endswith(".b64"):
                        name, data = name[:-4], base64.b64decode(data.strip(), validate=True)
                    (tmp / name).write_bytes(data)
            man = json.loads((tmp / "version.json").read_text())
            version = man["version"]
            semver(version)
            files = man.get("files") or {}
            missing = [f for f in SHIP if f not in files]
            if missing:
                raise ValueError(f"version.json missing {missing}")
            for f, want in files.items():
                p = tmp / f
                if not SAFE_NAME.match(f) or not p.exists():
                    raise ValueError(f"missing file {f}")
                got = hashlib.sha256(p.read_bytes()).hexdigest()
                if got != want:
                    raise ValueError(f"checksum mismatch on {f}")
            if f"const APP_VERSION='{version}'" not in (tmp / "index.html").read_text():
                raise ValueError("index.html APP_VERSION does not match version.json")
            if f"const VERSION = '{version}'" not in (tmp / "sw.js").read_text():
                raise ValueError("sw.js VERSION does not match version.json")
            cur = self.current()
            if cur and version == cur["version"]:
                cur_man = json.loads((self.releases / cur["name"] / "version.json").read_text())
                if cur_man.get("files") == files:  # app unchanged (docs/server-only commit): nothing to deploy
                    self._write_json("current.json", dict(cur, commit=rev))
                    log.info("commit %s has no app changes", rev[:7])
                    return
            if cur and semver(version) <= semver(cur["version"]):
                raise ValueError(f"version {version} is not newer than {cur['version']}")
            name = f"{version}-{rev[:7]}"
            final = self.releases / name
            if final.exists():
                shutil.rmtree(final)
            os.rename(tmp, final)
            self._set_current({"name": name, "version": version, "commit": rev,
                               "deployed": datetime.datetime.now().isoformat(timespec="seconds"), "notes": man.get("notes", "")})
            log.info("deployed %s", name)
            self._prune()
        finally:
            if tmp.exists():
                shutil.rmtree(tmp, ignore_errors=True)

    def _prune(self):
        cur = self.current()
        hist = [h["name"] for h in self._read_json("history.json", [])]
        protect = {cur["name"]} if cur else set()
        protect.update(hist[-2:])
        dirs = sorted((d for d in self.releases.iterdir() if d.is_dir() and not d.name.startswith(".")),
                      key=lambda d: d.stat().st_mtime, reverse=True)
        for d in dirs[self.keep:]:
            if d.name not in protect:
                shutil.rmtree(d, ignore_errors=True)

    def rollback(self):
        with self.lock:
            cur = self.current()
            hist = self._read_json("history.json", [])
            for h in reversed(hist):
                if cur and h["name"] == cur["name"]:
                    continue
                if (self.releases / h["name"] / "index.html").exists():
                    if cur:  # pin: don't redeploy the commit we just rolled back from
                        self.rejected.add(cur["commit"])
                        self._write_json("rejected.json", sorted(self.rejected))
                    self._set_current(dict(h, deployed=datetime.datetime.now().isoformat(timespec="seconds"), rollback=True))
                    return h
            return None

    def status(self):
        cur = self.current() or {}
        return {"version": cur.get("version"), "commit": (cur.get("commit") or "")[:7], "deployed": cur.get("deployed"),
                "notes": cur.get("notes"), "lastCheck": self.last_check, "lastError": self.last_error,
                "releases": sorted(d.name for d in self.releases.iterdir() if d.is_dir() and not d.name.startswith(".")),
                "backups": len(list(self.backups.glob("cultivate-*.json")))}

    # ---- backups ----
    def save_backup(self, raw: bytes):
        body = json.loads(raw)
        data = body.get("data") if isinstance(body, dict) else None
        if not isinstance(data, dict) or not any(isinstance(data.get(k), list) for k in ("species", "journal", "harvests")):
            raise ValueError("not a Cultivate backup")
        name = datetime.datetime.now().strftime("cultivate-%Y%m%d-%H%M%S.json")
        atomic_write(self.backups / name, raw)
        self._prune_backups()
        return name

    def _prune_backups(self):
        files = sorted(self.backups.glob("cultivate-*.json"), key=lambda p: p.name, reverse=True)
        cutoff = time.time() - 30 * 86400
        months = set()
        for p in files:
            if p.stat().st_mtime >= cutoff:
                continue
            month = p.name[len("cultivate-"):][:6]
            if month in months:
                p.unlink(missing_ok=True)
            else:
                months.add(month)

    def list_backups(self):
        return [{"name": p.name, "size": p.stat().st_size, "mtime": int(p.stat().st_mtime)}
                for p in sorted(self.backups.glob("cultivate-*.json"), key=lambda p: p.name, reverse=True)]


def make_handler(dep: Deployer):
    class H(http.server.BaseHTTPRequestHandler):
        server_version = "Cultivate"
        sys_version = ""

        def log_message(self, fmt, *args):
            log.debug("%s %s", self.address_string(), fmt % args)

        def _send(self, code, body=b"", ctype="text/plain; charset=utf-8", head=False):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            if not head:
                self.wfile.write(body)

        def _json(self, obj, code=200, head=False):
            self._send(code, json.dumps(obj).encode(), "application/json", head)

        def _get(self, head=False):
            path = unquote(urlparse(self.path).path)
            if path == "/api/status":
                return self._json(dep.status(), head=head)
            if path == "/api/backups":
                return self._json(dep.list_backups(), head=head)
            if path.startswith("/api/backups/"):
                name = path.rsplit("/", 1)[1]
                p = dep.backups / name
                if not SAFE_NAME.match(name) or not p.exists():
                    return self._send(404, b"not found", head=head)
                return self._send(200, p.read_bytes(), "application/json", head)
            if path.startswith("/api/"):
                return self._send(404, b"not found", head=head)
            d = dep.current_dir()
            if not d:
                return self._send(503, b"No Cultivate release deployed yet. Check server.log.", head=head)
            name = path.lstrip("/") or "index.html"
            p = d / name
            if not SAFE_NAME.match(name) or not p.is_file():
                return self._send(404, b"not found", head=head)
            self._send(200, p.read_bytes(), TYPES.get(p.suffix, "application/octet-stream"), head)

        def do_GET(self):
            self._get()

        def do_HEAD(self):
            self._get(head=True)

        def do_POST(self):
            if urlparse(self.path).path != "/api/backup":
                return self._send(404, b"not found")
            if self.headers.get("X-Cultivate") != "1":
                return self._send(403, b"forbidden")
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BACKUP:
                return self._send(413, b"bad size")
            try:
                name = dep.save_backup(self.rfile.read(n))
            except Exception as e:
                return self._json({"ok": False, "error": str(e)[:200]}, 400)
            self._json({"ok": True, "name": name})
    return H


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--port", type=int, default=8420)
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--interval", type=float, default=120)
    ap.add_argument("--branch", default="main")
    ap.add_argument("--keep", type=int, default=5)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--status", action="store_true")
    g.add_argument("--check-once", action="store_true")
    g.add_argument("--rollback", action="store_true")
    a = ap.parse_args()
    Path(a.data).mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(Path(a.data) / "server.log")] + ([logging.StreamHandler()] if sys.stderr else []))  # pythonw has no console
    dep = Deployer(a.repo, a.data, a.branch, a.keep)
    if a.status:
        print(json.dumps(dep.status(), indent=2)); return
    if a.check_once:
        dep.check(); print(json.dumps(dep.status(), indent=2)); return
    if a.rollback:
        h = dep.rollback(); print("rolled back to " + h["name"] if h else "no earlier release available"); return

    def loop():
        while True:
            try:
                dep.check()
            except Exception:
                log.exception("check crashed")
            time.sleep(a.interval)
    threading.Thread(target=loop, daemon=True).start()
    srv = http.server.ThreadingHTTPServer((a.bind, a.port), make_handler(dep))
    log.info("Cultivate server on http://%s:%d (repo %s)", a.bind, a.port, a.repo)
    srv.serve_forever()


if __name__ == "__main__":
    main()
