"""Shared test harness: serves docs/ like GitHub Pages at /cultivate/ and drives an iPhone-sized browser.
Used by tests/qa.py (scenario tests). tests/sim.py is the standalone end-to-end release simulation."""
import functools, http.server, json, os, shutil, socket, sys, tempfile, threading, time
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
UA_IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Mobile/15E148 Safari/604.1"
PASS = "spores-2026"
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print(("  ✅ " if cond else "  ❌ ") + name + ("" if cond or not detail else f"  [{str(detail)[:500]}]"), flush=True)
    return bool(cond)


def section(t):
    print(f"\n── {t}", flush=True)


def wait(fn, timeout=20, step=0.2):
    end = time.time() + timeout
    while time.time() < end:
        try:
            v = fn()
            if v:
                return v
        except Exception:
            pass
        time.sleep(step)
    return None


class Host:
    """Static host like GitHub Pages: /cultivate/ = a copy of docs/."""
    def __init__(self, port=8470, docs=None):
        self.dir = Path(tempfile.mkdtemp(prefix="cultivate-qa-"))
        self.site = self.dir / "site"; self.site.mkdir()
        shutil.copytree(docs or ROOT / "docs", self.site / "cultivate")
        self.port = port
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                sys.exit(f"port {port} busy")
        self.offline = False
        host = self

        class H(http.server.SimpleHTTPRequestHandler):
            def end_headers(self):
                self.send_header("Cache-Control", "max-age=600")
                super().end_headers()

            def do_GET(self):
                if host.offline:
                    self.send_error(503); return
                super().do_GET()

            def log_message(self, *a):
                pass
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", port), functools.partial(H, directory=str(self.site)))
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://localhost:{port}/cultivate/"

    def stop(self):
        self.httpd.shutdown(); self.httpd.server_close()


class Phone:
    def __init__(self, pw, host, name="phone", viewport=(402, 874), mobile=True, csp=False, scheme="light"):
        self.dir = host.dir / name
        self.events = [0]; self.downloads = []; self.errors = []; self.prompt = {"answer": ""}; self.dialogs = []; self.dismiss = False
        self.ctx = pw.chromium.launch_persistent_context(
            str(self.dir), viewport={"width": viewport[0], "height": viewport[1]}, device_scale_factor=2 if mobile else 1,
            is_mobile=mobile, has_touch=mobile, user_agent=UA_IPHONE if mobile else None, accept_downloads=True,
            bypass_csp=not csp, color_scheme=scheme)
        self.pg = self.ctx.pages[0] if self.ctx.pages else self.ctx.new_page()
        self._wire()
        self.host = host

    def _wire(self):
        pg = self.pg
        pg.on("dialog", self._dialog)
        pg.on("filechooser", lambda f: self.events.__setitem__(0, self.events[0] + 1))
        pg.on("download", lambda d: self.downloads.append(d))
        pg.on("pageerror", lambda e: self.errors.append(str(e)))

    def _dialog(self, d):
        self.events[0] += 1; self.dialogs.append(d.message)
        if self.dismiss:
            d.dismiss()
        elif d.type == "prompt":
            d.accept(self.prompt["answer"])
        else:
            d.accept()

    def close(self):
        self.ctx.close()

    # ---- app helpers ----
    def ev(self, js, *a):
        return self.pg.evaluate(js, *a)

    def booted(self, t=20):
        return wait(lambda: self.ev("window.__booted===true"), t)

    def unlocked(self):
        try:
            return self.ev("!!DB&&!!DEK")
        except Exception:
            return False

    def setup(self, code=PASS):
        self.pg.goto(self.host.base); self.booted()
        self.pg.click("#wlnew"); self.pg.fill("#np1", code); self.pg.fill("#np2", code); self.pg.click("#npgo")
        wait(lambda: self.pg.is_visible("#rksaved"), 20)
        rk = self.pg.inner_text("#rkey").replace("\n", "").strip()
        self.pg.check("#rksaved"); self.pg.fill("#rkconfirm", rk[-5:]); self.pg.click("#rkdone")
        wait(self.unlocked, 15); self.pg.wait_for_timeout(900); self.ev("closeAS()")
        return rk

    def unlock(self, code=PASS, t=20):
        wait(lambda: self.pg.is_visible("#lkp"), t)
        self.pg.fill("#lkp", code); self.pg.click("#lkgo")
        return wait(self.unlocked, t)

    def reopen(self, code=PASS):
        self.pg.goto(self.host.base); self.booted()
        return self.unlock(code)

    def close_sheets(self):
        self.ev("closeAS();sheetClose();document.activeElement&&document.activeElement.blur&&document.activeElement.blur()")
        self.pg.wait_for_timeout(120)

    def tab(self, t, sub=None):
        self.close_sheets(); self.pg.click(f"#tabs [data-tab={t}]")
        if sub:
            self.pg.click(f"#view [data-sub={sub}]")
        self.pg.wait_for_timeout(150)

    def save_form(self):
        self.pg.click("#snr"); self.pg.wait_for_timeout(300)

    def act(self, text):
        self.pg.click(f"#sheet .ab:has-text(\"{text}\")"); self.pg.wait_for_timeout(250)

    def tap_row(self, text, scope="#sheet"):
        self.pg.click(f"{scope} .row:has-text(\"{text}\") >> nth=0"); self.pg.wait_for_timeout(300)

    def as_pick(self, text):
        self.pg.click(f"#as button:has-text(\"{text}\")"); self.pg.wait_for_timeout(400)

    def settings(self):
        self.tab("home"); self.pg.click("#navL .nbtn"); self.pg.wait_for_timeout(400)

    def toast(self):
        return self.pg.inner_text("#toast")

    def storage_dump(self):
        return self.ev("""(async()=>{const out=[];for(let i=0;i<localStorage.length;i++){const k=localStorage.key(i);out.push(k+'='+localStorage.getItem(k))}
          for(const k of await IDB.keys())out.push(String(k)+'='+String(await IDB.get(k)));for(const s of await IDB.snaps())out.push(JSON.stringify(s));return out.join('\\n')})()""")


def start():
    return sync_playwright().start()


def summary():
    ok = sum(1 for _, c in RESULTS if c)
    print(f"\n{'=' * 40}\n{ok}/{len(RESULTS)} checks passed", flush=True)
    return ok == len(RESULTS)
