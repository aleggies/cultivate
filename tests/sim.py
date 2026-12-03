#!/usr/bin/env python3
"""End-to-end simulation of Cultivate: fake GitHub -> real server -> phone browser (persistent storage).
Run before every release:  python3 tests/sim.py
Needs: git, python3, playwright (chromium)."""
import json, os, re, shutil, subprocess, sys, tempfile, time, urllib.request, urllib.error, datetime
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
W = Path(tempfile.mkdtemp(prefix="cultivatesim-"))
PORT = int(os.environ.get("SIM_PORT", "8420"))
BASE = f"http://localhost:{PORT}/"
UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Mobile/15E148 Safari/604.1"
RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond)))
    print(("  ✅ " if cond else "  ❌ ") + name + ("" if cond or not detail else f"  [{detail}]"), flush=True)
    return cond


def section(t):
    print(f"\n── {t}", flush=True)


def sh(*a, cwd=None, env=None):
    r = subprocess.run([str(x) for x in a], cwd=cwd, capture_output=True, text=True, env=env)
    if r.returncode:
        raise RuntimeError(f"{a}: {r.stderr}{r.stdout}")
    return r.stdout


def http(path, data=None, headers=None, port=PORT):
    req = urllib.request.Request(f"http://localhost:{port}/{path}", data=data, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def status(port=PORT):
    return json.loads(http("api/status", port=port)[1])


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


# ---------------- fake GitHub + dev checkout ----------------
remote = W / "remote.git"
sh("git", "init", "-q", "--bare", "-b", "main", remote)
dev = W / "dev"
shutil.copytree(ROOT, dev, ignore=shutil.ignore_patterns(".git", "__pycache__"))
(dev / "app" / "version.json").unlink(missing_ok=True)
(dev / "CHANGELOG.md").unlink(missing_ok=True)
sh("git", "init", "-q", "-b", "main", cwd=dev)
sh("git", "config", "user.email", "sim@x", cwd=dev); sh("git", "config", "user.name", "sim", cwd=dev)
sh("git", "remote", "add", "origin", remote, cwd=dev)


def release(ver, notes, mutate=None, tamper=None):
    if mutate:
        mutate(dev / "app")
    sh(sys.executable, "tools/release.py", ver, notes, cwd=dev)
    if tamper:
        tamper(dev / "app")
    sh("git", "add", "-A", cwd=dev); sh("git", "commit", "-qm", f"v{ver}", cwd=dev); sh("git", "push", "-q", "origin", "main", cwd=dev)


def edit(app, a, b):
    p = app / "index.html"; s = p.read_text()
    assert a in s, a
    p.write_text(s.replace(a, b, 1))


release("1.1.0", "Self-updating + 4-layer backups")
srv_repo = W / "server-repo"
sh("git", "clone", "-q", remote, srv_repo)
data = W / "server-data"
SERVER = ROOT / "server" / "cultivate_server.py"
proc = None


import atexit, socket
atexit.register(lambda: proc and proc.poll() is None and proc.terminate())
with socket.socket() as _s:
    if _s.connect_ex(("127.0.0.1", PORT)) == 0:
        sys.exit(f"port {PORT} busy — stop the other server first")


def start_server():
    global proc
    proc = subprocess.Popen([sys.executable, SERVER, "--repo", srv_repo, "--data", data, "--port", str(PORT), "--interval", "1"],
                            stdout=open(W / "srv.out", "a"), stderr=subprocess.STDOUT)
    return wait(lambda: status()["version"], 20)


def stop_server():
    proc.terminate(); proc.wait(5)


section("Server deploys from GitHub")
check("server verified + deployed v1.1.0", start_server() == "1.1.0")
check("serves app over HTTP", http("")[0] == 200 and b"Cultivate" in http("")[1])

# ---------------- phone ----------------
pw = sync_playwright().start()
PROMPT = {"answer": ""}
DLS = []
EVENTS = [0]


def open_phone():
    ctx = pw.chromium.launch_persistent_context(str(W / "iphone"), viewport={"width": 402, "height": 874}, device_scale_factor=3,
                                                is_mobile=True, has_touch=True, user_agent=UA, accept_downloads=True)
    pg = ctx.pages[0] if ctx.pages else ctx.new_page()
    pg.on("dialog", lambda d: (EVENTS.__setitem__(0, EVENTS[0] + 1), d.accept(PROMPT["answer"]) if d.type == "prompt" else d.accept()))
    pg.on("filechooser", lambda f: EVENTS.__setitem__(0, EVENTS[0] + 1))
    pg.on("download", lambda d: DLS.append(d))
    errs = []
    pg.on("pageerror", lambda e: errs.append(str(e)))
    return ctx, pg, errs


def booted(pg, timeout=20):
    return wait(lambda: pg.evaluate("window.__booted===true"), timeout)


def ver(pg):
    try:
        return pg.evaluate("window.__booted && APP_VERSION")
    except Exception:
        return None


def sw_state(pg):
    return pg.evaluate("caches.open('cultivate-state').then(c=>c.match('/__cultivate_state__')).then(r=>r?r.json():null)")


def snaps(pg):
    return pg.evaluate("IDB.snaps().then(a=>a.map(s=>s.reason))")


def closesheet(pg):
    pg.evaluate("closeSheet();document.activeElement&&document.activeElement.blur()")


def submit(pg):
    try:
        pg.click("#frm button[type=submit]", timeout=4000)
    except Exception:
        print("DEBUG toast", pg.evaluate("[document.getElementById('toast').className, document.getElementById('toast').innerText, JSON.stringify(document.getElementById('toast').getBoundingClientRect()), JSON.stringify(document.querySelector('#frm button[type=submit]').getBoundingClientRect()), getComputedStyle(document.getElementById('toast')).pointerEvents]"))
        raise
    pg.wait_for_timeout(150)


def act(pg, text):
    pg.click(f"#panel button.act:has-text('{text}')")
    pg.wait_for_timeout(150)


def update_to(pg, v, timeout=40):
    closesheet(pg)
    pg.evaluate("checkUpdates(false)")
    return wait(lambda: ver(pg) == v, timeout)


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


def update_to(pg, v, timeout=40):
    closesheet(pg)
    pg.evaluate("checkUpdates(false)")
    return wait(lambda: ver(pg) == v, timeout)


SIG = "JSON.stringify([document.getElementById('toast').innerHTML,document.getElementById('sbody')?document.getElementById('sbody').scrollTop:0,STACK.length,document.getElementById('sheet').innerHTML.length,document.getElementById('as').className,UI.tab,UI.sub[UI.tab],document.getElementById('toast').className,JSON.stringify(DB).length,document.getElementById('view').innerHTML.length,scrollY])"


def tap_everything(pg, setup, sel, label):
    """Tap every tappable element in `scope` (re-running `setup` before each) and require each one to do something."""
    n = pg.evaluate(f"(()=>{{{setup};return document.querySelectorAll('{sel}').length}})()")
    dead, before_errs = [], len(errs)
    for i in range(n):
        pg.evaluate(f"(()=>{{{setup};const t=document.getElementById('toast');t.className='';t.innerHTML=''}})()"); pg.wait_for_timeout(60)
        loc = pg.locator(sel).nth(i)
        try:
            if loc.evaluate("e=>e.matches('[data-sub].on')"):
                continue  # the segment you're already on
            txt = (loc.evaluate("e=>e.innerText||e.textContent||e.getAttribute('aria-label')||e.tagName") or "?").strip().split("\n")[0][:40]
            sig = (pg.evaluate(SIG), len(DLS), EVENTS[0])
            loc.click(timeout=3000); pg.wait_for_timeout(260)
            if (pg.evaluate(SIG), len(DLS), EVENTS[0]) == sig:
                dead.append(txt)
        except Exception as e:
            dead.append(f"{i}:{str(e)[:60]}")
        pg.evaluate("closeAS()")
    check(f"{label}: all {n} tappable things respond, no errors", n > 0 and not dead and len(errs) == before_errs, (dead, errs[before_errs:]))
    pg.evaluate("closeAS();sheetClose()")
    return n


ctx, pg, errs = open_phone()
section("First install on the phone")
pg.goto(BASE)
check("app boots", booted(pg))
check("service worker takes control", wait(lambda: pg.evaluate("!!navigator.serviceWorker.controller"), 15))
st = wait(lambda: (lambda s: s if s and s.get("confirmed") else None)(sw_state(pg)), 10)
check("release v1.1.0 verified, cached + confirmed on phone", st and st["current"] == "1.1.0", st)
check("daily snapshot taken", wait(lambda: "daily" in snaps(pg), 10))
check("auto backup reached the PC server", wait(lambda: status()["backups"] >= 1, 15))
check("starter recipe book + gear present (7 recipes, 5 tools)", pg.evaluate("DB.recipes.length===7&&DB.equipment.length===5"))

section("Grow workflow: jar → shake → tub → fruit → harvest")
tab(pg, "home"); pg.click("#navR .nbtn"); as_pick(pg, "Grain jar / bag")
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
check("quick daily log from Home", pg.evaluate(f"DB.journal.filter(e=>e.ref==='{jar}').length===2"))
p = pg.evaluate(f"(()=>{{const x=predict('spawn',find('spawn','{jar}'));return {{rate:x.rate,shake:x.eta(30),full:x.eta(100)}}}})()")
check("predictor gives shake + full-colonization dates", p["rate"] > 0 and p["shake"] and p["full"] > p["shake"], p)
check("Home shows 'shake & break now'", "shake & break now" in pg.inner_text("#view"))
pg.click(f"#view .row[data-id='{jar}'] .t1"); pg.wait_for_timeout(400)
check("detail page shows colonization chart", pg.is_visible("#sheet svg.chart"))
act(pg, "Shaken today")
check("shaken date recorded", pg.evaluate(f"find('spawn','{jar}').shaken===today()"))
act(pg, "Spawn to tub"); pg.fill("#f_name", "Tub A"); save_form(pg)
tub = pg.evaluate("DB.tubs[0].id")
check("tub created, jar marked Spawned", pg.evaluate(f"find('spawn','{jar}').status==='Spawned' && find('tubs','{tub}').spawnId==='{jar}'"))
act(pg, "Log check"); pg.fill("#f_pct", "100"); save_form(pg)
act(pg, "Start fruiting")
check("fruiting started (date + status)", pg.evaluate(f"(t=>t.fruiting===today()&&t.status==='Fruiting')(find('tubs','{tub}'))"))
act(pg, "Harvest"); pg.fill("#f_wet", "500"); pg.fill("#f_dry", "50"); save_form(pg)
check("harvest logged as flush 1, species carried over", pg.evaluate("DB.harvests[0].flush===1&&!!DB.harvests[0].speciesId"))
check("dry stock = 50 g", pg.evaluate("totalStock()===50"))
pg.click("#snl"); pg.wait_for_timeout(300)
pg.click("#sheet .hp .pbtn >> nth=0"); as_pick(pg, "Resting")
check("status changed from the status pill", pg.evaluate(f"find('tubs','{tub}').status==='Resting'"))

section("Substrate: mix from recipe → inventory → tubs")
pg.evaluate("(()=>{const s=n=>DB.supplies.find(x=>x.name===n);s('Coco coir').qty=5;s('Vermiculite').qty=10;s('Gypsum').qty=1000;save()})()")
tab(pg, "substrate", "batches"); tap_row(pg, "Mix a batch from a recipe", "#view"); tap_row(pg, "CVG")
pg.fill("#mx_amt", "24"); pg.wait_for_timeout(150)
check("recipe scales live (×2)", pg.inner_text("#mx_sc") == "×2" and "2 brick" in pg.inner_text("#mx_list"))
save_form(pg)
check("batch created: 24 qt, Ready", pg.evaluate("(b=>b&&b.qty===24&&b.status==='Ready'&&b.unit==='qt')(DB.substrates.find(b=>b.name==='CVG #1'))"))
check("ingredients subtracted from Inventory (coir 5→3, verm 10→6, gypsum 1000→700)", pg.evaluate("(s=>s('Coco coir').qty===3&&s('Vermiculite').qty===6&&s('Gypsum').qty===700)(n=>DB.supplies.find(x=>x.name===n))"))
check("inventory usage log records the batch", pg.evaluate("DB.supplies.find(x=>x.name==='Gypsum').log.some(e=>e.note==='Mixed CVG #1'&&e.delta===-300)"))
act(pg, "Use in tub"); pg.fill("#f_name", "Tub B"); pg.fill("#f_subQty", "6"); pg.select_option("#f_speciesId", index=1); save_form(pg)
check("tub takes 6 qt → batch 18 qt, Partly used", pg.evaluate("(b=>b.qty===18&&b.status==='Partly used')(DB.substrates.find(b=>b.name==='CVG #1'))"))
pg.click("#snr"); pg.fill("#f_subQty", "8"); save_form(pg)
check("editing the tub re-balances the batch (→ 16 qt)", pg.evaluate("DB.substrates.find(b=>b.name==='CVG #1').qty===16"))
tab(pg, "substrate", "batches"); pg.click("#navR .nbtn"); tap_row(pg, "Add batch without a recipe")
pg.fill("#f_name", "CVG old"); pg.fill("#f_treated", pg.evaluate("addDays(today(),-5)")); save_form(pg)
tab(pg, "home")
check("aging pasteurized substrate flagged on Home", "CVG old: use soon" in pg.inner_text("#view"))
tab(pg, "substrate", "tools"); tap_row(pg, "Recipe scaler", "#view")
pg.select_option("#sc_r", label="CVG"); pg.wait_for_timeout(200); pg.fill("#sc_amt", "6"); pg.wait_for_timeout(150)
check("recipe scaler (CVG for 6 qt → ½ brick)", "0.5 brick" in pg.inner_text("#sc_list"))
tab(pg, "substrate", "tools"); tap_row(pg, "Spawn ratio", "#view"); pg.fill("#rt_s", "2"); pg.select_option("#rt_r", "3"); pg.wait_for_timeout(100)
check("spawn ratio calculator (2 qt at 1:3 → 6 qt)", "6 qt" in pg.inner_text("#rt_out"))
tab(pg, "substrate", "tools"); tap_row(pg, "BE calculator", "#view"); pg.fill("#be_d", "1000"); pg.fill("#be_w", "800"); pg.wait_for_timeout(100)
check("BE calculator (800 / 1000 → 80%)", "80%" in pg.inner_text("#be_out"))

section("Agar, supplies, equipment, dry stock, settings")
tab(pg, "grows", "plates"); pg.click("#navR .nbtn"); pg.fill("#f_label", "GO-P1"); save_form(pg)
act(pg, "Grain from this"); pg.fill("#f_label", "GO rye #2"); save_form(pg)
check("agar plate → grain jar linked", pg.evaluate("DB.spawn.some(s=>s.label==='GO rye #2'&&s.sourceId===DB.plates[0].id)"))
tab(pg, "inv", "supplies"); pg.click("#view .row:has-text('Isopropyl')"); pg.wait_for_timeout(300)
pg.click("#snr"); pg.fill("#f_qty", "1000"); save_form(pg)
for d in (-20, -10):
    act(pg, "Log use"); pg.fill("#f_amt", "100"); pg.fill("#f_date", pg.evaluate(f"addDays(today(),{d})")); save_form(pg)
check("isopropyl: 1000 − 2×100 = 800 mL", pg.evaluate("DB.supplies[0].qty===800"))
check("weekly usage + days-left shown", "days" in pg.inner_text("#sheet .mts"))
act(pg, "Restock"); pg.fill("#f_amt", "50"); save_form(pg)
check("restock adds (850)", pg.evaluate("DB.supplies[0].qty===850"))
pg.click("#sheet .row:has-text('+50') >> nth=0"); as_pick(pg, "Undo this entry")
check("undo a usage-log entry (back to 800)", pg.evaluate("DB.supplies[0].qty===800&&DB.supplies[0].log.length===2"))
tab(pg, "inv", "equipment"); pg.click("#view .row:has-text('Laminar')"); pg.wait_for_timeout(300); act(pg, "Cleaned today")
check("equipment cleaned date", pg.evaluate("DB.equipment.find(e=>e.type==='Laminar flow hood').serviced===today()"))
tab(pg, "inv", "dry"); pg.click("#navR .nbtn"); pg.select_option("#f_speciesId", label="Golden oyster"); pg.fill("#f_delta", "-10"); save_form(pg)
check("kitchen stock adjustment → 40 g", pg.evaluate("Math.round(totalStock())===40"))
settings(pg)
pg.fill("input[data-set=shakeAt]", "25"); pg.dispatch_event("input[data-set=shakeAt]", "change")
check("settings saved", pg.evaluate("DB.settings.shakeAt===25"))
check("settings shows version + 4 backup layers", "v1.1.0" in pg.inner_text("#sheet") and all(t in pg.inner_text("#sheet") for t in ["Mirror copy", "Snapshots", "PC backup", "Export backup file"]))
pg.evaluate("DB.settings.shakeAt=30;save()")

section("Past grows + CSV import → stats")
tab(pg, "stats", "history"); tap_row(pg, "Add a past grow", "#view")
pg.select_option("#f_speciesId", label="Lion's mane"); pg.fill("#f_spawned", "2025-03-01"); pg.fill("#f_finished", "2025-04-15")
pg.fill("[data-fl='0:wet']", "500"); pg.fill("[data-fl='0:dry']", "50")
tap_row(pg, "Add another flush")
check("flush values survive adding a flush", pg.input_value("[data-fl='0:wet']") == "500" and pg.input_value("#f_spawned") == "2025-03-01")
pg.fill("[data-fl='1:wet']", "300"); pg.fill("[data-fl='1:dry']", "30"); save_form(pg)
check("past grow saved with 2 harvests", pg.evaluate("(t=>t&&t.past&&t.status==='Done'&&DB.harvests.filter(h=>h.tubId===t.id).length===2)(DB.tubs.find(t=>t.past))"))
check("past grow counts in lifetime stats (50 + 80 = 130 g dry)", pg.evaluate("sum(DB.harvests,'dry')===130"))
check("…but not in current kitchen stock (still 40 g)", pg.evaluate("Math.round(totalStock())===40"))
csvp = W / "old.csv"
csvp.write_text('date,species,tub,flush,wet_g,dry_g,notes\n2024-08-02,Pink oyster,Shoebox 1,1,410,38,"first try, worked"\n8/20/2024,Pink oyster,Shoebox 1,2,220,20,\n')
tab(pg, "stats", "history"); pg.set_input_files("#impcsv", str(csvp))
check("CSV import adds harvests, species and a past tub", wait(lambda: pg.evaluate("DB.harvests.length===5&&DB.species.some(s=>s.name==='Pink oyster')&&DB.tubs.some(t=>t.name==='Shoebox 1'&&t.past&&t.spawned==='2024-08-02'&&t.finished==='2024-08-20')"), 5))
tab(pg, "stats", "overview")
check("overview totals include everything (188 g dry, 5 harvests)", "188 g" in pg.inner_text("#view") and pg.evaluate("DB.harvests.length") == 5)

section("Everything is tappable")
views = [("home", None), ("grows", "spawn"), ("grows", "tubs"), ("grows", "plates"), ("substrate", "batches"), ("substrate", "recipes"), ("substrate", "tools"),
         ("inv", "supplies"), ("inv", "equipment"), ("inv", "dry"), ("stats", "overview"), ("stats", "history"), ("stats", "species")]
PROMPT["answer"] = ""
total = 0
for t, s in views:
    total += tap_everything(pg, f"closeAS();sheetClose();UI.tab='{t}';{f'UI.sub.{t}={chr(39)}{s}{chr(39)};' if s else ''}render();scrollTo(0,0)", "#nav [data-fn], #view [data-fn]", f"{t}{' / ' + s if s else ''} screen")
for c in ["spawn", "tubs", "plates", "substrates", "recipes", "species", "supplies", "equipment", "harvests"]:
    xid = pg.evaluate(f"DB.{c}.length?DB.{c}[0].id:null")
    if xid:
        total += tap_everything(pg, f"closeAS();sheetOpen(detailFn('{c}','{xid}'))", "#sheet [data-fn]", f"{c} detail page")
total += tap_everything(pg, "closeAS();sheetOpen(settingsFn)", "#sheet [data-fn]", "settings")
check(f"tapped {total} controls in total", total > 250, total)
pg.evaluate("closeAS();sheetClose();UI.tab='home';render()")

section("Dark mode")
pg.emulate_media(color_scheme="dark"); pg.wait_for_timeout(200)
check("dark mode follows the iPhone setting", pg.evaluate("getComputedStyle(document.body).backgroundColor") == "rgb(0, 0, 0)")
pg.evaluate("sheetOpen(detailFn('tubs',DB.tubs[0].id))"); pg.wait_for_timeout(400)
check("dark sheet cards are raised (#2C2C2E)", pg.evaluate("getComputedStyle(document.querySelector('#sheet .mt')).backgroundColor") == "rgb(44, 44, 46)")
pg.emulate_media(color_scheme="light"); closesheet(pg)

section("Backups: file, snapshots, PC")
COUNT = "JSON.stringify([DB.spawn.length,DB.tubs.length,DB.harvests.length,DB.journal.length,DB.supplies[0].qty,DB.substrates.length])"
pg.evaluate("render()"); baseline = pg.evaluate(COUNT)
settings(pg); DLS.clear(); tap_row(pg, "Export backup file"); wait(lambda: DLS, 5)
bk = W / "backup.json"
check("export backup file downloads", DLS and (DLS[0].save_as(bk) or True) and len(json.loads(bk.read_text())["harvests"]) == 5)
settings(pg); DLS.clear(); tap_row(pg, "Export harvests (CSV)"); wait(lambda: DLS, 5)
check("harvest CSV exports", DLS and "wet_g" in Path(DLS[0].path()).read_text())
n_before = status()["backups"]
settings(pg); tap_row(pg, "Back up to PC now")
check("'Back up to PC now' works", wait(lambda: status()["backups"] > n_before, 10))
settings(pg); PROMPT["answer"] = "ERASE"; tap_row(pg, "Erase all data")
check("erase all data", wait(lambda: pg.evaluate("DB.harvests.length===0"), 5))
PROMPT["answer"] = ""
settings(pg); tap_row(pg, "Snapshots"); wait(lambda: pg.is_visible("#sheet .row[data-k=snap]"), 5)
pg.click("#sheet .row[data-k=snap]:has-text('pre-wipe') >> nth=0"); as_pick(pg, "Restore")
check("undo erase from a snapshot", wait(lambda: pg.evaluate(COUNT) == baseline, 5))
pg.evaluate("replaceData(seed(),'pre-wipe')"); pg.wait_for_timeout(300)
pg.set_input_files("#imp", str(bk))
check("restore from exported file", wait(lambda: pg.evaluate(COUNT) == baseline, 5))
pg.evaluate("replaceData(seed(),'pre-wipe')"); pg.wait_for_timeout(300)
settings(pg); tap_row(pg, "Restore from a PC backup"); wait(lambda: pg.is_visible("#sheet .row[data-k=hb]"), 6)
pg.click("#sheet .row[data-k=hb] >> nth=0"); as_pick(pg, "Restore")
check("restore from PC backup", wait(lambda: pg.evaluate(COUNT) == baseline, 8))
closesheet(pg)

section("Update shipped from 'here' → installs itself")
release("1.2.0", "Test update: new label", mutate=lambda a: edit(a, "Nothing needs you right now", "Nothing needs you right now."))
check("server picked up v1.2.0", wait(lambda: status()["version"] == "1.2.0", 20))
check("phone auto-installed v1.2.0", update_to(pg, "1.2.0"))
check("data identical after update", pg.evaluate(COUNT) == baseline)
check("pre-update snapshot made", "pre-update" in snaps(pg))
check("'Updated to v1.2.0' notice shown", wait(lambda: "Updated to v1.2.0" in pg.inner_text("#toast"), 5))
st = sw_state(pg)
check("previous version kept as fallback", st["previous"] == "1.1.0" and st["confirmed"], st)

section("Tampered release is refused by the server")
release("1.2.1", "tampered", tamper=lambda a: (a / "index.html").write_text((a / "index.html").read_text() + "<!-- evil -->"))
check("server rejects checksum mismatch", wait(lambda: "checksum" in (status()["lastError"] or ""), 15), status())
check("server still serves v1.2.0", status()["version"] == "1.2.0")

section("Corrupted download is refused by the phone")
cur = json.loads((data / "current.json").read_text())
fake = data / "releases" / "9.9.9-fake"
shutil.copytree(data / "releases" / cur["name"], fake)
(fake / "sw.js").write_text(re.sub(r"const VERSION = '[^']*'", "const VERSION = '9.9.9'", (fake / "sw.js").read_text()))
vj = json.loads((fake / "version.json").read_text()); vj["version"] = "9.9.9"; (fake / "version.json").write_text(json.dumps(vj))
(fake / "index.html").write_text((fake / "index.html").read_text().replace("APP_VERSION='1.2.0'", "APP_VERSION='9.9.9'") + "<!--corrupt-->")
(data / "current.json").write_text(json.dumps(dict(cur, name="9.9.9-fake", version="9.9.9")))
closesheet(pg); pg.evaluate("checkUpdates(false)"); pg.wait_for_timeout(4000)
check("phone rejected corrupted files, stayed on v1.2.0", ver(pg) == "1.2.0" and not pg.evaluate("!!(REG.waiting)"))
(data / "current.json").write_text(json.dumps(cur)); shutil.rmtree(fake)

section("Broken update → automatic rollback")
release("1.3.0", "broken on purpose", mutate=lambda a: edit(a, "  render();\n  window.__booted=true;", "  render();throw new Error('simulated crash');\n  window.__booted=true;"))
wait(lambda: status()["version"] == "1.3.0", 20)
closesheet(pg); pg.evaluate("checkUpdates(false)")
check("broken version shows rescue screen (not a blank app)", wait(lambda: pg.is_visible("#rescue"), 30))
for _ in range(5):
    if ver(pg) == "1.2.0":
        break
    pg.reload(); pg.wait_for_timeout(1500)
check("auto-rolled back to v1.2.0 after failed starts", wait(lambda: ver(pg) == "1.2.0", 15))
check("rollback notice shown", wait(lambda: "failed to start" in pg.inner_text("#toast"), 8))
check("data intact after rollback", pg.evaluate(COUNT) == baseline)

section("Fixed update after a rollback")
release("1.3.1", "fix", mutate=lambda a: edit(a, "render();throw new Error('simulated crash');", "render();"))
wait(lambda: status()["version"] == "1.3.1", 20)
check("v1.3.1 installs cleanly", update_to(pg, "1.3.1"))

section("Broken update → manual 'go back' button")
release("1.3.2", "syntax error on purpose", mutate=lambda a: edit(a, "'use strict';", "'use strict';const const broken;"))
wait(lambda: status()["version"] == "1.3.2", 20)
closesheet(pg); pg.evaluate("checkUpdates(false)")
check("rescue screen appears", wait(lambda: pg.is_visible("#rescue"), 30))
DLS.clear(); pg.click("#rb2"); wait(lambda: DLS, 5)
check("rescue 'Export my data' works even while broken", DLS and json.loads(Path(DLS[0].path()).read_text())["harvests"][0]["dry"] == 50)
pg.click("#rb1")
check("'Go back' restores v1.3.1", wait(lambda: ver(pg) == "1.3.1", 15))
check("data intact", pg.evaluate(COUNT) == baseline)
release("1.3.3", "fix", mutate=lambda a: edit(a, "'use strict';const const broken;", "'use strict';"))
wait(lambda: status()["version"] == "1.3.3", 20)
check("v1.3.3 installs", update_to(pg, "1.3.3"))

section("Phone away for several releases → jumps to latest")
ctx.close()
release("1.4.0", "four"); release("1.5.0", "five")
wait(lambda: status()["version"] == "1.5.0", 20)
ctx, pg, errs = open_phone(); pg.goto(BASE)
check("reopened app catches up straight to v1.5.0", wait(lambda: ver(pg) == "1.5.0", 40))
check("data intact", pg.evaluate(COUNT) == baseline)

section("Offline / server off")
stop_server(); ctx.set_offline(True)
pg.reload()
check("works fully offline with server off", booted(pg) and ver(pg) == "1.5.0" and pg.evaluate(COUNT) == baseline)
closesheet(pg); pg.evaluate("checkUpdates(false)")
check("update check offline fails gracefully", booted(pg) and ver(pg) == "1.5.0")
ctx.set_offline(False); start_server()

section("Storage damage recovery")
pg.evaluate("localStorage.removeItem('cultivate.v1')"); pg.reload()
check("main storage wiped → recovered from mirror", booted(pg) and pg.evaluate(COUNT) == baseline)
check("recovery notice shown", "recovered" in pg.inner_text("#toast"))
pg.evaluate("localStorage.setItem('cultivate.v1','{corrupt')"); pg.reload()
check("main storage corrupted → recovered", booted(pg) and pg.evaluate(COUNT) == baseline)
pg.evaluate("(async()=>{localStorage.removeItem('cultivate.v1');await IDB.put('db','garbage')})()"); pg.wait_for_timeout(300); pg.reload()
check("main + mirror both gone → recovered from newest snapshot with data", booted(pg) and pg.evaluate("DB.harvests.length") == 5)
pg.evaluate("(()=>{const d=JSON.parse(JSON.stringify(DB));d.v=1;delete d.settings.hostBackup;localStorage.setItem('cultivate.v1',JSON.stringify(d))})()"); pg.reload()
check("old-format data migrates (v1 → v3)", booted(pg) and pg.evaluate("DB.v===3&&DB.settings.hostBackup===true&&DB.tubs.every(t=>t.container)"))
check("pre-migration snapshot made", "pre-migration" in snaps(pg))

section("Server robustness")
stop_server(); start_server()
check("server restart keeps serving v1.5.0", status()["version"] == "1.5.0")
sh("git", "commit", "-q", "--allow-empty", "-m", "docs only", cwd=dev); (dev / "README.md").write_text("docs change\n")
sh("git", "add", "-A", cwd=dev); sh("git", "commit", "-qm", "readme", cwd=dev); sh("git", "push", "-q", "origin", "main", cwd=dev)
time.sleep(3)
check("docs-only commit: no redeploy, no error", status()["version"] == "1.5.0" and not status()["lastError"], status())
stop_server()
out = sh(sys.executable, SERVER, "--repo", srv_repo, "--data", data, "--rollback")
rb_to = re.search(r"rolled back to (\d+\.\d+\.\d+)", out)
srv_status = lambda: json.loads(sh(sys.executable, SERVER, "--repo", srv_repo, "--data", data, "--status"))["version"]
check("server CLI rollback to previous deployed release", rb_to and rb_to.group(1) != "1.5.0" and srv_status() == rb_to.group(1), out)
sh(sys.executable, SERVER, "--repo", srv_repo, "--data", data, "--check-once")
check("rollback stays pinned (not auto-redeployed)", rb_to and srv_status() == rb_to.group(1))
start_server()
release("1.5.1", "after rollback")
check("next real release deploys normally", wait(lambda: status()["version"] == "1.5.1", 20))
check("path traversal blocked", http("..%2Fcurrent.json")[0] == 404 and http("api/backups/..%2F..%2Fcurrent.json")[0] == 404)
check("backup POST without app header refused", http("api/backup", b"{}", {"Content-Type": "application/json"})[0] == 403)
check("junk backup refused", http("api/backup", b'{"data":1}', {"Content-Type": "application/json", "X-Cultivate": "1"})[0] == 400)
bdir = data / "backups"
for name, age in [("cultivate-20250105-100000.json", 400), ("cultivate-20250120-100000.json", 385), ("cultivate-20250210-100000.json", 360)]:
    f = bdir / name; f.write_text('{"data":{"species":[]}}'); os.utime(f, (time.time() - age * 86400,) * 2)
http("api/backup", json.dumps({"app": "x", "data": {"species": [], "journal": []}}).encode(), {"Content-Type": "application/json", "X-Cultivate": "1"})
kept = sorted(p.name for p in bdir.glob("cultivate-2025*.json"))
check("PC keeps one backup per month after 30 days", kept == ["cultivate-20250120-100000.json", "cultivate-20250210-100000.json"], kept)
rels = status()["releases"]
check("old releases pruned (≤ 6 kept)", len(rels) <= 6, rels)
check("no JS errors on healthy versions", not [e for e in errs if "simulated" not in e and "const" not in e], errs)
ctx.close()

section("Windows installer (static checks — Windows can't run here)")
ps = (dev / "server" / "install-windows.ps1").read_bytes()
check("saved as UTF-8 with BOM + CRLF (Windows PowerShell 5.1 safe)", ps.startswith(b"\xef\xbb\xbf") and b"\r\n" in ps and b"\n" not in ps.replace(b"\r\n", b""))
t = ps.decode("utf-8-sig")
check("balanced braces / parens / quotes", t.count("{") == t.count("}") and t.count("(") == t.count(")") and t.count('"') % 2 == 0)
check("read-only deploy key + tailnet-only HTTPS on 8443", "Allow write access" in t and "--https=$HttpsPort" in t and "$HttpsPort = 8443" in t and "127.0.0.1" in t)
check("native commands guarded against PS 5.1 stderr errors", all(f"Native {{ {c}" in t for c in ["git ls-remote", "git clone", "& $Ts serve", "& $Py $Server"]))
check("startup fallback if Task Scheduler refuses", "GetFolderPath('Startup')" in t)
check("no old Pi-server references left anywhere", not [str(p) for p in dev.rglob("*") if p.is_file() and ".git" not in p.parts and ("gor" + "do") in p.read_text(errors="ignore").lower()])
stop_server(); pw.stop()

ok = sum(1 for _, c in RESULTS if c)
print(f"\n{'='*40}\n{ok}/{len(RESULTS)} checks passed")
sys.exit(0 if ok == len(RESULTS) else 1)
