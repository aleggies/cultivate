#!/usr/bin/env python3
"""End-to-end simulation of Cultivate on a GitHub-Pages-like host.
fake GitHub repo -> "Pages" static host (serves whatever is pushed, no checks, /cultivate/ subpath,
next to the real Shroomstead app) -> iPhone-sized browser with persistent storage.
Run before every release:  python3 tests/sim.py
Needs: git, python3, playwright (chromium)."""
import json, os, re, shutil, subprocess, sys, tempfile, time, threading, http.server, functools, socket, atexit
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
W = Path(tempfile.mkdtemp(prefix="cultivatesim-"))
PORT = int(os.environ.get("SIM_PORT", "8420"))
BASE = f"http://localhost:{PORT}/cultivate/"
UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Mobile/15E148 Safari/604.1"
PASS, PASS2, PASS3 = "spores-2026", "mycelium-77", "agar-plates-9"
RESULTS = []
SECRETS = ["BO rye #1", "Golden oyster", "Tub A", "CVG #1", "Isopropyl", "first try, worked", "Shoebox 1"]


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print(("  ✅ " if cond else "  ❌ ") + name + ("" if cond or not detail else f"  [{str(detail)[:400]}]"), flush=True)
    return cond


def section(t):
    print(f"\n── {t}", flush=True)


def sh(*a, cwd=None):
    r = subprocess.run([str(x) for x in a], cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"{a}: {r.stderr}{r.stdout}")
    return r.stdout


def wait(fn, timeout=30, step=0.25):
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


# ---------------- fake GitHub + "GitHub Pages" ----------------
remote = W / "remote.git"
sh("git", "init", "-q", "--bare", "-b", "main", remote)
dev = W / "dev"
shutil.copytree(ROOT, dev, ignore=shutil.ignore_patterns(".git", "__pycache__"))
(dev / "docs" / "version.json").unlink(missing_ok=True)
(dev / "CHANGELOG.md").unlink(missing_ok=True)
sh("git", "init", "-q", "-b", "main", cwd=dev)
sh("git", "config", "user.email", "sim@x", cwd=dev); sh("git", "config", "user.name", "sim", cwd=dev)
sh("git", "remote", "add", "origin", remote, cwd=dev)
SITE = W / "site"; SITE.mkdir()
neighbor = Path("/home/claude/aleggies/aleggies.github.io/shroomstead")
if neighbor.exists():
    shutil.copytree(neighbor, SITE / "shroomstead")


def pages_deploy(only=None):
    """Like GitHub Pages: publish docs/ from main as-is (no verification). `only` publishes a subset (CDN half-propagated)."""
    src = W / "pages-src"
    if src.exists():
        shutil.rmtree(src)
    sh("git", "clone", "-q", remote, src)
    tgt = SITE / "cultivate"
    if only:
        for f in only:
            shutil.copy2(src / "docs" / f, tgt / f)
        return
    tmp = SITE / ".cultivate-new"
    if tmp.exists():
        shutil.rmtree(tmp)
    shutil.copytree(src / "docs", tmp)
    if tgt.exists():
        old = SITE / ".cultivate-old"
        if old.exists():
            shutil.rmtree(old)
        tgt.rename(old)
    tmp.rename(tgt)


def release(ver, notes, mutate=None, tamper=None, deploy=True):
    if mutate:
        mutate(dev / "docs")
    sh(sys.executable, "tools/release.py", ver, notes, cwd=dev)
    if tamper:
        tamper(dev / "docs")
    sh("git", "add", "-A", cwd=dev); sh("git", "commit", "-qm", f"v{ver}", cwd=dev); sh("git", "push", "-q", "origin", "main", cwd=dev)
    if deploy:
        pages_deploy()


def edit(docs, a, b):
    p = docs / "index.html"; s = p.read_text()
    assert a in s, a
    p.write_text(s.replace(a, b, 1))


class PagesHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "max-age=600")  # like GitHub Pages
        super().end_headers()

    def log_message(self, *a):
        pass


with socket.socket() as _s:
    if _s.connect_ex(("127.0.0.1", PORT)) == 0:
        sys.exit(f"port {PORT} busy")
HTTPD = None


def start_host():
    global HTTPD
    HTTPD = http.server.ThreadingHTTPServer(("127.0.0.1", PORT), functools.partial(PagesHandler, directory=str(SITE)))
    threading.Thread(target=HTTPD.serve_forever, daemon=True).start()


def stop_host():
    HTTPD.shutdown(); HTTPD.server_close()


atexit.register(lambda: HTTPD and HTTPD.server_close())

section("Publish v1.1.0 to 'GitHub Pages'")
release("1.1.0", "First Pages release")
start_host()
check("site serves Cultivate at /cultivate/", b"Cultivate" in __import__("urllib.request").request.urlopen(BASE).read())

# ---------------- phone ----------------
pw = sync_playwright().start()
PROMPT = {"answer": ""}
DLS, EVENTS = [], [0]
ALL_ERRS = []


def open_phone(name="iphone", csp=False):
    ctx = pw.chromium.launch_persistent_context(str(W / name), viewport={"width": 402, "height": 874}, device_scale_factor=3,
                                                is_mobile=True, has_touch=True, user_agent=UA, accept_downloads=True, bypass_csp=not csp)
    pg = ctx.pages[0] if ctx.pages else ctx.new_page()
    pg.on("dialog", lambda d: (EVENTS.__setitem__(0, EVENTS[0] + 1), d.accept(PROMPT["answer"]) if d.type == "prompt" else d.accept()))
    pg.on("filechooser", lambda f: EVENTS.__setitem__(0, EVENTS[0] + 1))
    pg.on("download", lambda d: DLS.append(d))
    errs = []
    pg.on("pageerror", lambda e: (errs.append(str(e)), ALL_ERRS.append(str(e))))
    return ctx, pg, errs


def booted(pg, timeout=20):
    return wait(lambda: pg.evaluate("window.__booted===true"), timeout)


def ver(pg):
    try:
        return pg.evaluate("window.__booted && !document.getElementById('rescue') && APP_VERSION")
    except Exception:
        return None


def unlocked(pg):
    try:
        return pg.evaluate("!!DB&&!!DEK")
    except Exception:
        return False


def unlock(pg, code=PASS, timeout=20):
    wait(lambda: pg.is_visible("#lkp"), timeout)
    pg.fill("#lkp", code); pg.click("#lkgo")
    return wait(lambda: unlocked(pg), timeout)


def sw_state(pg):
    return pg.evaluate("caches.open('cultivate-state').then(c=>c.match('/__cultivate_state__')).then(r=>r?r.json():null)")


def snaps(pg):
    return pg.evaluate("IDB.snaps().then(a=>a.map(s=>s.reason))")


def storage_dump(pg):
    return pg.evaluate("""(async()=>{const out=[];for(let i=0;i<localStorage.length;i++){const k=localStorage.key(i);out.push(k+'='+localStorage.getItem(k))}
      for(const k of await IDB.keys())out.push(String(k)+'='+String(await IDB.get(k)));for(const s of await IDB.snaps())out.push(JSON.stringify(s));return out.join('\\n')})()""")


def closesheet(pg):
    pg.evaluate("closeAS();closeSheet();document.activeElement&&document.activeElement.blur&&document.activeElement.blur()")
    pg.wait_for_timeout(120)


def save_form(pg):
    pg.click("#snr"); pg.wait_for_timeout(250)


def act(pg, text):
    pg.click(f"#sheet .ab:has-text(\"{text}\")"); pg.wait_for_timeout(250)


def tap_row(pg, text, scope="#sheet"):
    pg.click(f"{scope} .row:has-text(\"{text}\") >> nth=0"); pg.wait_for_timeout(300)


def as_pick(pg, text):
    pg.click(f"#as button:has-text(\"{text}\")"); pg.wait_for_timeout(400)


def tab(pg, t, sub=None):
    closesheet(pg); pg.click(f"#tabs [data-tab={t}]")
    if sub:
        pg.click(f"#view [data-sub={sub}]")
    pg.wait_for_timeout(150)


def settings(pg):
    tab(pg, "home"); pg.click("#navL .nbtn"); pg.wait_for_timeout(400)


def secret(pg, value):
    wait(lambda: pg.is_visible("#sec_in"), 5); pg.fill("#sec_in", value); pg.click("#snr"); pg.wait_for_timeout(300)


def update_to(pg, v, code=PASS, timeout=60):
    """Updates install at the lock screen: lock, let it update, unlock."""
    closesheet(pg)
    wait(lambda: pg.evaluate("!!REG"), 10)
    if unlocked(pg):
        pg.evaluate("lock()")
    pg.evaluate("checkUpdates(false)")
    ok = wait(lambda: ver(pg) == v and pg.is_visible("#lkp"), timeout)
    return ok and unlock(pg, code)


SIG = "JSON.stringify([document.getElementById('toast').innerHTML,document.getElementById('sbody')?document.getElementById('sbody').scrollTop:0,STACK.length,document.getElementById('sheet').innerHTML.length,document.getElementById('as').className,UI.tab,UI.sub[UI.tab],document.getElementById('toast').className,DB?JSON.stringify(DB).length:-1,document.getElementById('view').innerHTML.length,scrollY,document.getElementById('lock').className])"


def tap_everything(pg, setup, sel, label, errs):
    n = pg.evaluate(f"(()=>{{{setup};return document.querySelectorAll('{sel}').length}})()")
    dead, before = [], len(errs)
    for i in range(n):
        if not unlocked(pg):
            unlock(pg)
        pg.evaluate(f"(()=>{{{setup};const t=document.getElementById('toast');t.className='';t.innerHTML=''}})()"); pg.wait_for_timeout(60)
        loc = pg.locator(sel).nth(i)
        try:
            if loc.evaluate("e=>e.matches('[data-sub].on')"):
                continue
            txt = (loc.evaluate("e=>e.innerText||e.textContent||e.getAttribute('aria-label')||e.tagName") or "?").strip().split("\n")[0][:40]
            sig = (pg.evaluate(SIG), len(DLS), EVENTS[0])
            loc.click(timeout=3000); pg.wait_for_timeout(280)
            if (pg.evaluate(SIG), len(DLS), EVENTS[0]) == sig:
                dead.append(txt)
        except Exception as e:
            dead.append(f"{i}:{str(e)[:80]}")
        pg.evaluate("closeAS()")
    check(f"{label}: all {n} tappable things respond, no errors", n > 0 and not dead and len(errs) == before, (dead, errs[before:]))
    if unlocked(pg):
        pg.evaluate("closeAS();sheetClose()")
    return n


ctx, pg, errs = open_phone()
section("First run: welcome → passcode → recovery key")
pg.goto(BASE)
check("app boots to the welcome screen", booted(pg) and pg.is_visible("#wlnew"))
check("service worker installs at /cultivate/ scope", wait(lambda: pg.evaluate("navigator.serviceWorker.controller&&REG&&REG.scope.endsWith('/cultivate/')"), 15))
pg.click("#wlnew"); pg.fill("#np1", "short"); pg.fill("#np2", "short"); pg.click("#npgo"); pg.wait_for_timeout(200)
check("passcode under 6 characters refused", "at least 6" in pg.inner_text(".lks"))
pg.fill("#np1", PASS); pg.fill("#np2", PASS); pg.click("#npgo")
RK = wait(lambda: pg.inner_text("#rkey").replace("\n", "").strip(), 20)
check("recovery key shown (25 chars, 5 groups)", RK and re.fullmatch(r"([A-Z2-9]{5}-){4}[A-Z2-9]{5}", RK), RK)
check("Continue disabled until 'I saved it' is checked", pg.is_disabled("#rkdone"))
pg.check("#rksaved"); pg.fill("#rkconfirm", RK[-5:]); pg.click("#rkdone")
check("unlocked into the Dashboard", wait(lambda: unlocked(pg) and "Dashboard" in pg.inner_text("#view"), 15))
check("offers Face ID after setup", wait(lambda: "Face ID" in pg.inner_text("#as"), 5))
closesheet(pg)
st = wait(lambda: (lambda s: s if s and s.get("confirmed") else None)(sw_state(pg)), 10)
check("release v1.1.0 verified, cached + confirmed on phone", st and st["current"] == "1.1.0", st)
check("starter recipe book + gear present (7 recipes, 5 tools)", pg.evaluate("DB.recipes.length===7&&DB.equipment.length===5"))
check("daily snapshot taken", wait(lambda: "daily" in snaps(pg), 10))

section("Grow workflow: jar → shake → tub → fruit → harvest")
tab(pg, "home"); pg.click("#navR .nbtn[aria-label=Add]"); as_pick(pg, "Grain jar / bag")
pg.fill("#f_label", "BO rye #1")
PROMPT["answer"] = "Golden oyster"
pg.select_option("#f_speciesId", "__new")
check("new species created from inside a form", pg.evaluate("DB.species.some(s=>s.name==='Golden oyster')"))
save_form(pg)
check("grain jar saved + detail page opened", pg.is_visible("#sheet .hero h2:has-text('BO rye #1')"))
act(pg, "Log check"); pg.fill("#f_pct", "12"); save_form(pg)
jar = pg.evaluate("DB.spawn[0].id")
pg.evaluate(f"(()=>{{const j=find('spawn','{jar}');j.inoculated=addDays(today(),-6);DB.journal.filter(e=>e.ref==='{jar}').forEach(e=>e.date=addDays(today(),-2));save();}})()")
closesheet(pg); pg.evaluate("render()")
pg.fill(f"#q_{jar}", "33"); pg.click(f"[data-quick='spawn:{jar}']"); pg.wait_for_timeout(200)
check("quick daily log from Dashboard", pg.evaluate(f"DB.journal.filter(e=>e.ref==='{jar}').length===2"))
p = pg.evaluate(f"(()=>{{const x=predict('spawn',find('spawn','{jar}'));return {{rate:x.rate,shake:x.eta(30),full:x.eta(100)}}}})()")
check("predictor gives shake + full-colonization dates", p["rate"] > 0 and p["shake"] and p["full"] > p["shake"], p)
check("Dashboard shows 'shake & break now'", "shake & break now" in pg.inner_text("#view"))
pg.click(f"#view .row[data-id='{jar}'] .t1"); pg.wait_for_timeout(400)
check("detail page shows colonization chart", pg.is_visible("#sheet svg.chart"))
act(pg, "Shaken today")
act(pg, "Spawn to tub"); pg.fill("#f_name", "Tub A"); save_form(pg)
tub = pg.evaluate("DB.tubs[0].id")
check("tub created, jar marked Spawned", pg.evaluate(f"find('spawn','{jar}').status==='Spawned' && find('tubs','{tub}').spawnId==='{jar}'"))
act(pg, "Log check"); pg.fill("#f_pct", "100"); save_form(pg)
act(pg, "Start fruiting")
act(pg, "Harvest"); pg.fill("#f_wet", "500"); pg.fill("#f_dry", "50"); save_form(pg)
check("harvest logged; dry stock = 50 g", pg.evaluate("DB.harvests[0].flush===1&&totalStock()===50"))
pg.click("#snl"); pg.wait_for_timeout(300)
pg.click("#sheet .hp .pbtn >> nth=0"); as_pick(pg, "Resting")
check("status changed from the status pill", pg.evaluate(f"find('tubs','{tub}').status==='Resting'"))

section("Substrate: mix from recipe → inventory → tubs")
pg.evaluate("(()=>{const s=n=>DB.supplies.find(x=>x.name===n);s('Coco coir').qty=5;s('Vermiculite').qty=10;s('Gypsum').qty=1000;s('Isopropyl alcohol 70%').qty=1000;save()})()")
tab(pg, "substrate", "batches"); tap_row(pg, "Mix a batch from a recipe", "#view"); tap_row(pg, "CVG")
pg.fill("#mx_amt", "24"); pg.wait_for_timeout(150)
check("recipe scales live (×2)", pg.inner_text("#mx_sc") == "×2")
save_form(pg)
check("ingredients subtracted from Inventory", pg.evaluate("(s=>s('Coco coir').qty===3&&s('Vermiculite').qty===6&&s('Gypsum').qty===700)(n=>DB.supplies.find(x=>x.name===n))"))
act(pg, "Use in tub"); pg.fill("#f_name", "Tub B"); pg.fill("#f_subQty", "6"); pg.select_option("#f_speciesId", index=1); save_form(pg)
check("tub takes 6 qt → batch 18 qt, Partly used", pg.evaluate("(b=>b.qty===18&&b.status==='Partly used')(DB.substrates.find(b=>b.name==='CVG #1'))"))
tab(pg, "substrate", "tools"); tap_row(pg, "BE calculator", "#view"); pg.fill("#be_d", "1000"); pg.fill("#be_w", "800"); pg.wait_for_timeout(100)
check("BE calculator", "80%" in pg.inner_text("#be_out"))
tab(pg, "inv", "supplies"); pg.click("#view .row:has-text('Isopropyl')"); pg.wait_for_timeout(300)
act(pg, "Log use"); pg.fill("#f_amt", "100"); save_form(pg)
check("supply use logged (1000 → 900 mL)", pg.evaluate("DB.supplies[0].qty===900"))

section("Past grows + CSV import → stats")
tab(pg, "stats", "history"); tap_row(pg, "Add a past grow", "#view")
pg.select_option("#f_speciesId", label="Lion's mane"); pg.fill("#f_spawned", "2025-03-01"); pg.fill("#f_finished", "2025-04-15")
pg.fill("[data-fl='0:wet']", "500"); pg.fill("[data-fl='0:dry']", "50")
tap_row(pg, "Add another flush")
pg.fill("[data-fl='1:wet']", "300"); pg.fill("[data-fl='1:dry']", "30"); save_form(pg)
check("past grow saved with 2 harvests, not in kitchen stock", pg.evaluate("(t=>t&&t.past&&DB.harvests.filter(h=>h.tubId===t.id).length===2)(DB.tubs.find(t=>t.past))&&totalStock()===50"))
csvp = W / "old.csv"
csvp.write_text('date,species,tub,flush,wet_g,dry_g,notes\n2024-08-02,Pink oyster,Shoebox 1,1,410,38,"first try, worked"\n8/20/2024,Pink oyster,Shoebox 1,2,220,20,\n')
tab(pg, "stats", "history"); pg.set_input_files("#impcsv", str(csvp))
check("CSV import adds harvests + past tub", wait(lambda: pg.evaluate("DB.harvests.length===5&&DB.tubs.some(t=>t.name==='Shoebox 1'&&t.past)"), 5))

section("Everything is tappable")
views = [("home", None), ("grows", "spawn"), ("grows", "tubs"), ("grows", "plates"), ("substrate", "batches"), ("substrate", "recipes"), ("substrate", "tools"),
         ("inv", "supplies"), ("inv", "equipment"), ("inv", "dry"), ("stats", "overview"), ("stats", "history"), ("stats", "species")]
PROMPT["answer"] = ""
total = 0
for t, s in views:
    total += tap_everything(pg, f"closeAS();sheetClose();S().gsDone=0;S().lastBackup=null;UI.tab='{t}';{f'UI.sub.{t}={chr(39)}{s}{chr(39)};' if s else ''}render();scrollTo(0,0)", "#nav [data-fn], #view [data-fn]", f"{t}{' / ' + s if s else ''} screen", errs)
for c in ["spawn", "tubs", "plates", "substrates", "recipes", "species", "supplies", "equipment", "harvests"]:
    pg.evaluate("1") if unlocked(pg) else unlock(pg)
    xid = pg.evaluate(f"DB.{c}.length?DB.{c}[0].id:null")
    if xid:
        total += tap_everything(pg, f"closeAS();sheetOpen(detailFn('{c}','{xid}'))", "#sheet [data-fn]", f"{c} detail page", errs)
total += tap_everything(pg, "closeAS();sheetOpen(settingsFn)", "#sheet [data-fn]", "settings", errs)
check(f"tapped {total} controls in total", total > 250, total)
if not unlocked(pg):
    unlock(pg)
pg.evaluate("closeAS();sheetClose();UI.tab='home';render()")
COUNT = "JSON.stringify([DB.spawn.length,DB.tubs.length,DB.harvests.length,DB.journal.length,DB.supplies[0].qty,DB.substrates.length])"
baseline = pg.evaluate(COUNT)

section("Encryption at rest")
pg.evaluate("flushSave()"); pg.wait_for_timeout(300)
dump = storage_dump(pg)
leaks = [s for s in SECRETS if s in dump]
check("no readable grow data anywhere in phone storage (main, mirror, snapshots)", not leaks and len(dump) > 2000, leaks)
check("stored data is AES-GCM ciphertext", pg.evaluate("(()=>{const o=JSON.parse(localStorage.getItem('cultivate.data'));return o.c==='cultivate'&&o.iv&&o.ct&&o.ct.length>1000})()"))
check("encryption key is never stored in the clear", pg.evaluate("(()=>{const v=JSON.parse(localStorage.getItem('cultivate.vault'));return v.pass.iter===600000&&v.pass.ct&&v.rec.ct&&!('key' in v)&&!('dek' in v)})()"))
pg.evaluate("lock()"); pg.wait_for_timeout(300)
check("Lock now: data cleared from memory and screen", pg.evaluate("DB===null&&DEK===null&&document.getElementById('view').innerHTML===''") and pg.is_visible("#lkp"))
check("locked UI hides everything behind it", pg.evaluate("getComputedStyle(document.querySelector('main')).visibility") == "hidden")
pg.fill("#lkp", "wrong-pass-1"); pg.click("#lkgo"); pg.wait_for_timeout(1500)
check("wrong passcode refused", not unlocked(pg) and "Wrong passcode" in pg.inner_text(".lks"))
check("right passcode unlocks with data intact", unlock(pg) and pg.evaluate(COUNT) == baseline)
pg.evaluate("S().lockAfter=0;save()")
pg.evaluate("Object.defineProperty(document,'visibilityState',{get:()=>'hidden',configurable:true});document.dispatchEvent(new Event('visibilitychange'))")
check("auto-lock when leaving the app (Immediately)", wait(lambda: pg.is_visible("#lkp"), 5) and not unlocked(pg))
pg.evaluate("Object.defineProperty(document,'visibilityState',{get:()=>'visible',configurable:true});document.dispatchEvent(new Event('visibilitychange'))")
unlock(pg); pg.evaluate("S().lockAfter=5;save()")
pg.reload()
check("relaunch opens at the lock screen", booted(pg) and pg.is_visible("#lkp") and not unlocked(pg))
unlock(pg)

section("Passcode, recovery key, Face ID")
settings(pg); tap_row(pg, "Change passcode"); secret(pg, PASS); secret(pg, PASS2); secret(pg, PASS2)
pg.evaluate("lock()"); pg.fill("#lkp", PASS); pg.click("#lkgo"); pg.wait_for_timeout(1500)
check("change passcode: old one stops working", not unlocked(pg))
check("…new one works", unlock(pg, PASS2) and pg.evaluate(COUNT) == baseline)
pg.evaluate("lock()"); pg.click("#lkrec"); pg.fill("#rkin", RK.lower().replace("-", " ")); pg.click("#rkf button")
check("recovery key (any case/spacing) leads to 'set a new passcode'", wait(lambda: pg.is_visible("#np1"), 10))
pg.fill("#np1", PASS3); pg.fill("#np2", PASS3); pg.click("#npgo")
check("recovery unlock → new passcode set, data intact", wait(lambda: unlocked(pg), 15) and pg.evaluate(COUNT) == baseline)
pg.evaluate("lock()")
check("…and the new passcode works next time", unlock(pg, PASS3))
settings(pg); tap_row(pg, "New recovery key"); secret(pg, PASS3)
RK2 = wait(lambda: pg.inner_text("#rkey").replace("\n", "").strip(), 10)
check("new recovery key replaces the old one", RK2 and RK2 != RK and pg.evaluate(f"unwrapAny(VAULT,'{RK}').then(r=>r===null)") and pg.evaluate(f"unwrapAny(VAULT,'{RK2}').then(r=>!!r)"))
closesheet(pg)
cdp = ctx.new_cdp_session(pg)
face_ok = False
try:
    cdp.send("WebAuthn.enable", {"enableUI": False})
    cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {"protocol": "ctap2", "ctap2Version": "ctap2_1", "transport": "internal", "hasResidentKey": True, "hasUserVerification": True, "isUserVerified": True, "automaticPresenceSimulation": True, "hasPrf": True}})
    face_ok = True
except Exception as e:
    print("   (virtual authenticator unavailable:", str(e)[:100], ")")
if face_ok:
    settings(pg); pg.click("#faceSw"); secret(pg, PASS3)
    check("Face ID (passkey PRF) turns on", wait(lambda: pg.evaluate("!!(VAULT&&VAULT.face)"), 15), pg.inner_text("#toast"))
    pg.evaluate("lock()"); pg.wait_for_selector("#lkface"); pg.click("#lkface")
    check("unlock with Face ID", wait(lambda: unlocked(pg), 15) and pg.evaluate(COUNT) == baseline, pg.inner_text(".lks") if not unlocked(pg) else "")
    if not unlocked(pg):
        unlock(pg, PASS3)
    settings(pg); pg.click("#faceSw"); pg.wait_for_timeout(500)
    check("Face ID can be turned off", pg.evaluate("!VAULT.face"))
closesheet(pg)

section("Encrypted backups")
settings(pg); DLS.clear(); tap_row(pg, "Export encrypted backup"); wait(lambda: DLS, 5)
bk = W / "backup.json"; DLS[0].save_as(bk); btxt = bk.read_text()
check("backup file is encrypted (no readable data)", not [s for s in SECRETS if s in btxt] and json.loads(btxt)["format"] == "cultivate-encrypted-backup")
settings(pg); PROMPT["answer"] = "ERASE"; tap_row(pg, "Erase all data")
check("erase all data", wait(lambda: pg.evaluate("DB.harvests.length===0"), 5))
PROMPT["answer"] = ""
settings(pg); tap_row(pg, "Snapshots"); wait(lambda: pg.is_visible("#sheet .row[data-k=snap]"), 8)
check("snapshots list decrypts for display", "harvests" in pg.inner_text("#sheet"))
pg.click("#sheet .row[data-k=snap]:has-text('pre-wipe') >> nth=0"); as_pick(pg, "Restore")
check("undo erase from an encrypted snapshot", wait(lambda: pg.evaluate(COUNT) == baseline, 5))
pg.evaluate("replaceData(seed(),'pre-wipe')"); pg.wait_for_timeout(300)
pg.evaluate("$('#imp').dataset.mode='replace'"); pg.set_input_files("#imp", str(bk))
check("restore own backup file (same key, no prompt needed)", wait(lambda: pg.evaluate(COUNT) == baseline, 8))
ctx.close()

section("New iPhone: restore encrypted backup from the welcome screen")
ctx2, pg2, errs2 = open_phone("iphone-new")
pg2.goto(BASE); booted(pg2)
pg2.click("#wlrest"); pg2.set_input_files("#imp", str(bk))
wait(lambda: pg2.is_visible("#bkin"), 10); pg2.fill("#bkin", "not-it"); pg2.click("#bkf button")
check("wrong backup passcode refused", wait(lambda: "Wrong" in pg2.inner_text("#lock"), 10))
pg2.fill("#bkin", RK2); pg2.click("#bkf button")
check("backup opens with its recovery key on a new phone", wait(lambda: unlocked(pg2), 20) and pg2.evaluate(COUNT) == baseline)
pg2.evaluate("lock()")
check("new phone uses the backup's passcode from then on", unlock(pg2, PASS3))
ctx2.close()

section("Old unencrypted data gets encrypted")
ctx3, pg3, errs3 = open_phone("iphone-legacy")
pg3.goto(BASE); booted(pg3)
pg3.evaluate("localStorage.setItem('cultivate.v1',JSON.stringify(Object.assign(seed(),{v:1,spawn:[{id:'x1',label:'Legacy jar BO rye #1',status:'Colonizing'}]})))")
pg3.click("#wlnew"); pg3.fill("#np1", PASS); pg3.fill("#np2", PASS); pg3.click("#npgo"); wait(lambda: pg3.is_visible("#rksaved"), 20); rk3 = pg3.inner_text("#rkey").replace("\n", "").strip(); pg3.check("#rksaved"); pg3.fill("#rkconfirm", rk3[-5:]); pg3.click("#rkdone")
check("legacy data adopted + migrated", wait(lambda: unlocked(pg3), 15) and pg3.evaluate("DB.spawn[0].label==='Legacy jar BO rye #1'&&DB.v===3"))
pg3.wait_for_timeout(500)
check("…and the unencrypted copy is gone", "Legacy jar" not in storage_dump(pg3) and pg3.evaluate("localStorage.getItem('cultivate.v1')===null"))
ctx3.close()

section("Privacy: the app can't send data anywhere")
ctx4, pg4, errs4 = open_phone("iphone-csp", csp=True)
pg4.goto(BASE); booted(pg4)
check("app runs under its strict content policy", pg4.is_visible("#wlnew") and not errs4, errs4)
blocked = pg4.evaluate("new Promise(r=>{document.addEventListener('securitypolicyviolation',e=>r(e.violatedDirective.startsWith('connect-src')),{once:true});fetch('https://example.com/collect',{method:'POST',body:'x'}).catch(()=>{});setTimeout(()=>r(false),3000)})")
check("outside network requests are blocked by the policy", blocked)
ctx4.close()

section("Updates from GitHub Pages")
ctx, pg, errs = open_phone()
pg.goto(BASE); unlock(pg, PASS3); wait(lambda: pg.evaluate("!!REG"), 10)
release("1.2.0", "Test update", mutate=lambda d: edit(d, "Nothing needs you right now", "Nothing needs you right now."))
pg.evaluate("checkUpdates(false)")
check("update downloads but waits while you're using the app", wait(lambda: pg.evaluate("!!(REG&&REG.waiting)"), 30) and ver(pg) == "1.1.0" and unlocked(pg))
check("…with a heads-up", "installs the next time" in pg.inner_text("#toast"))
pg.evaluate("lock()")
check("installs at the lock screen", wait(lambda: ver(pg) == "1.2.0" and pg.is_visible("#lkp"), 40))
check("unlock after update: data identical", unlock(pg, PASS3) and pg.evaluate(COUNT) == baseline)
check("'Updated to v1.2.0' notice shown", wait(lambda: "Updated to v1.2.0" in pg.inner_text("#toast"), 5))
check("pre-update snapshot made (while locked)", "pre-update" in snaps(pg))
st = sw_state(pg)
check("previous version kept as fallback", st["previous"] == "1.1.0" and st["confirmed"], st)

section("Half-published release (CDN lag) is refused until complete")
release("1.2.1", "cdn race", deploy=False)
pages_deploy(only=["sw.js"])  # new service worker live, rest of the files still old
pg.evaluate("lock()"); pg.evaluate("checkUpdates(false)"); pg.wait_for_timeout(5000)
check("phone refuses the mismatched files, stays on v1.2.0", ver(pg) == "1.2.0" and not pg.evaluate("!!(REG.waiting)"))
pages_deploy()
check("once fully published, v1.2.1 installs", update_to(pg, "1.2.1", PASS3))

section("Tampered files are refused by the phone")
release("1.2.2", "tampered", tamper=lambda d: (d / "index.html").write_text((d / "index.html").read_text() + "<!-- evil -->"))
pg.evaluate("lock()"); pg.evaluate("checkUpdates(false)"); pg.wait_for_timeout(5000)
check("checksum mismatch → stays on v1.2.1", ver(pg) == "1.2.1")
unlock(pg, PASS3)
release("1.2.3", "fixed tamper", mutate=lambda d: edit(d, "<!-- evil -->", ""))
check("next good release installs", update_to(pg, "1.2.3", PASS3))

section("Broken updates roll back")
release("1.3.0", "broken at start", mutate=lambda d: edit(d, "  if(VAULT)showLock();else showWelcome();", "  throw new Error('simulated crash');"))
pg.evaluate("lock()"); pg.evaluate("checkUpdates(false)")
check("broken version shows the rescue screen", wait(lambda: pg.is_visible("#rescue"), 40))
for _ in range(5):
    if ver(pg) == "1.2.3":
        break
    pg.reload(); pg.wait_for_timeout(1500)
check("auto-rolled back to v1.2.3 after failed starts", wait(lambda: ver(pg) == "1.2.3", 15))
check("data intact after rollback", unlock(pg, PASS3) and pg.evaluate(COUNT) == baseline)
release("1.3.1", "fix", mutate=lambda d: edit(d, "  throw new Error('simulated crash');", "  if(VAULT)showLock();else showWelcome();"))
check("fixed v1.3.1 installs", update_to(pg, "1.3.1", PASS3))
release("1.3.2", "crash after unlock", mutate=lambda d: edit(d, "    render();hideLock();", "    throw new Error('simulated unlock crash');"))
update_to(pg, "1.3.2", PASS3)
check("crash after unlock → rescue screen", wait(lambda: pg.is_visible("#rescue"), 15))
DLS.clear(); pg.click("#rb2"); wait(lambda: DLS, 5)
rescue_txt = Path(DLS[0].path()).read_text() if DLS else ""
check("rescue export is an encrypted backup", rescue_txt and json.loads(rescue_txt)["format"] == "cultivate-encrypted-backup" and not [s for s in SECRETS if s in rescue_txt])
pg.click("#rb1")
check("'Go back' restores v1.3.1", wait(lambda: ver(pg) == "1.3.1", 15) and unlock(pg, PASS3) and pg.evaluate(COUNT) == baseline)
release("1.3.3", "fix", mutate=lambda d: edit(d, "    throw new Error('simulated unlock crash');", "    render();hideLock();"))
check("v1.3.3 installs", update_to(pg, "1.3.3", PASS3))

section("Phone away for several releases → jumps to latest")
ctx.close()
release("1.4.0", "four"); release("1.5.0", "five")
ctx, pg, errs = open_phone(); pg.goto(BASE)
check("reopened app catches up straight to v1.5.0", wait(lambda: ver(pg) == "1.5.0" and pg.is_visible("#lkp"), 40))
check("data intact", unlock(pg, PASS3) and pg.evaluate(COUNT) == baseline)

section("Offline")
stop_host(); ctx.set_offline(True)
pg.reload()
check("works fully offline with GitHub unreachable", booted(pg) and unlock(pg, PASS3) and pg.evaluate(COUNT) == baseline)
closesheet(pg); pg.evaluate("checkUpdates(false)")
check("update check offline fails gracefully", unlocked(pg))
ctx.set_offline(False); start_host()

section("Storage damage recovery (still encrypted)")
pg.evaluate("localStorage.removeItem('cultivate.data')"); pg.reload()
check("main copy wiped → recovered from mirror", unlock(pg, PASS3) and pg.evaluate(COUNT) == baseline)
check("recovery notice shown", "recovered" in pg.inner_text("#toast"))
pg.evaluate("localStorage.setItem('cultivate.data','{corrupt')"); pg.reload()
check("main copy corrupted → recovered", unlock(pg, PASS3) and pg.evaluate(COUNT) == baseline)
pg.evaluate("(async()=>{localStorage.removeItem('cultivate.data');await IDB.put('db','garbage')})()"); pg.wait_for_timeout(300); pg.reload()
check("main + mirror gone → recovered from newest snapshot with data", unlock(pg, PASS3) and pg.evaluate("DB.harvests.length") == 5)
pg.evaluate("localStorage.removeItem('cultivate.vault')"); pg.reload()
check("lost key file in main storage → restored from its second copy", booted(pg) and pg.is_visible("#lkp") and unlock(pg, PASS3))
pg.evaluate("(()=>{DB.v=1;delete DB.settings.lockAfter;DB.tubs.forEach(t=>delete t.container);save()})()"); pg.evaluate("flushSave()"); pg.reload()
check("old-format data migrates (v1 → v3)", unlock(pg, PASS3) and pg.evaluate("DB.v===3&&DB.settings.lockAfter===5&&DB.tubs.every(t=>t.container)"))
check("pre-migration snapshot made", "pre-migration" in snaps(pg))

section("Living next to Shroomstead on the same site")
if (SITE / "shroomstead").exists():
    pg.goto(f"http://localhost:{PORT}/shroomstead/"); pg.wait_for_timeout(1000)
    pg.evaluate("navigator.serviceWorker.register('sw.js')")  # the game only does this itself on https (the real site)
    keys = wait(lambda: (lambda k: k if any(x.startswith('shroomstead-') for x in k) else None)(pg.evaluate("caches.keys()")), 15) or pg.evaluate("caches.keys()")
    check("Shroomstead installs its own offline cache", any(k.startswith("shroomstead-") for k in keys), keys)
    pg.goto(BASE); unlock(pg, PASS3)
    release("1.5.1", "neighbor test")
    check("Cultivate updates", update_to(pg, "1.5.1", PASS3))
    keys2 = pg.evaluate("caches.keys()")
    check("Cultivate's update left Shroomstead's cache alone", any(k.startswith("shroomstead-") for k in keys2), keys2)
    check("Shroomstead's service worker doesn't control Cultivate", pg.evaluate("navigator.serviceWorker.controller.scriptURL.includes('/cultivate/')"))
    check("Cultivate data unaffected", pg.evaluate(COUNT) == baseline)
else:
    print("   (Shroomstead files not found — skipped)")
check("no JS errors on healthy versions", not [e for e in ALL_ERRS if "simulated" not in e and "const" not in e], ALL_ERRS[:5])
ctx.close(); stop_host(); pw.stop()

ok = sum(1 for _, c in RESULTS if c)
print(f"\n{'='*40}\n{ok}/{len(RESULTS)} checks passed")
sys.exit(0 if ok == len(RESULTS) else 1)
