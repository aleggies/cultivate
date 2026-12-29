#!/usr/bin/env python3
"""Cultivate QA: 30 scenario tests (normal use, invalid input, empty states, edge cases, rapid taps, navigation,
CRUD, reopen/persistence, layouts, network failures, interrupted operations, recovery, cross-feature).
Run:  python3 tests/qa.py        (tests/sim.py is the separate end-to-end release/update simulation)"""
import json, os, re, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from harness import *

ONLY = set(os.environ.get("QA_ONLY", "").split(",")) - {""}
pw = start(); host = Host(int(os.environ.get("QA_PORT", "8472")))
SCEN = []


def scenario(n, title):
    def deco(fn):
        SCEN.append((n, title, fn)); return fn
    return deco


p = None  # main phone, shared by most scenarios


def main_phone():
    global p
    if p is None:
        p = Phone(pw, host, "main"); p.setup()
    return p


def errs_since(ph, n):
    return [e for e in ph.errors[n:] if "simulated" not in e]


# ---------------------------------------------------------------- 1
@scenario(1, "First run: weak-passcode warning, recovery-key confirmation, getting started")
def t1():
    q = Phone(pw, host, "first"); pg = q.pg
    pg.goto(host.base); q.booted(); pg.click("#wlnew")
    q.dialogs.clear(); q.dismiss = True  # decline the weak-passcode warning
    pg.fill("#np1", "123456"); pg.fill("#np2", "123456"); pg.click("#npgo"); pg.wait_for_timeout(400)
    check("weak passcode '123456' triggers a warning", any("easy to guess" in m for m in q.dialogs), q.dialogs)
    check("…declining keeps you on the passcode screen", pg.is_visible("#np1") and not pg.is_visible("#rkey"))
    q.dismiss = False
    pg.fill("#np1", PASS); pg.fill("#np2", PASS); pg.click("#npgo")
    wait(lambda: pg.is_visible("#rkey"), 20)
    rk = pg.inner_text("#rkey").replace("\n", "").strip()
    pg.check("#rksaved"); pg.fill("#rkconfirm", "WRONG")
    check("Continue stays disabled with the wrong confirmation", pg.is_disabled("#rkdone"))
    pg.fill("#rkconfirm", rk[-5:].lower())
    check("…enabled once the last 5 characters match (any case)", not pg.is_disabled("#rkdone"))
    pg.click("#rkdone"); wait(q.unlocked, 15); pg.wait_for_timeout(900); q.ev("closeAS()")
    txt = pg.inner_text("#view")
    check("Dashboard shows the Getting started checklist", "getting started" in txt.lower() and "Add your first grain jar" in txt)
    q.close()


# ---------------------------------------------------------------- 2
@scenario(2, "CRUD: create, edit, delete and undo a grain jar (with its journal)")
def t2():
    q = main_phone(); pg = q.pg
    q.tab("grows", "spawn"); pg.click("#navR .nbtn[aria-label=Add]"); pg.fill("#f_label", "CRUD jar"); q.save_form()
    jid = q.ev("DB.spawn.find(s=>s.label==='CRUD jar').id")
    check("created + detail opened", jid and pg.is_visible("#sheet .hero h2:has-text('CRUD jar')"))
    q.act("Log check"); pg.fill("#f_pct", "10"); pg.fill("#f_note", "smells fine"); q.save_form()
    pg.click("#snr"); pg.fill("#f_label", "CRUD jar edited"); q.save_form()
    check("edit saved", q.ev(f"find('spawn','{jid}').label") == "CRUD jar edited")
    pg.click("#sheet .pbtn.more"); q.as_pick("Delete"); pg.wait_for_timeout(300)
    check("deleted (and its journal)", q.ev(f"!find('spawn','{jid}')&&!DB.journal.some(j=>j.ref==='{jid}')"))
    check("Undo offered", pg.is_visible("#toast .tact"))
    pg.click("#toast .tact"); pg.wait_for_timeout(300)
    check("Undo restores the jar and its journal note", q.ev(f"!!find('spawn','{jid}')&&DB.journal.some(j=>j.ref==='{jid}'&&j.note==='smells fine')"))
    q.close_sheets()


# ---------------------------------------------------------------- 3
@scenario(3, "Invalid input: negative/oversized numbers, dry > wet, %>100, future dates")
def t3():
    q = main_phone(); pg = q.pg; n0 = q.ev("DB.harvests.length")
    q.ev("editItem('harvests')"); pg.fill("#f_wet", "-50"); q.save_form()
    check("negative wet weight refused", q.ev("DB.harvests.length") == n0 and "negative" in q.toast())
    pg.fill("#f_wet", "100"); pg.fill("#f_dry", "300"); q.save_form()
    check("dry weight > wet refused", q.ev("DB.harvests.length") == n0 and "more than wet" in q.toast())
    pg.fill("#f_dry", "10"); pg.fill("#f_wet", "99999999"); q.save_form()
    check("absurdly large value refused", q.ev("DB.harvests.length") == n0 and "too large" in q.toast())
    q.close_sheets()
    q.ev("logCheck('spawn',DB.spawn[0])"); pg.fill("#f_pct", "150"); q.save_form()
    check("colonized % over 100 refused", "more than 100" in q.toast() and pg.is_visible("#f_pct"))
    q.close_sheets()
    q.dialogs.clear(); q.ev("editItem('harvests')"); pg.fill("#f_wet", "100"); pg.fill("#f_date", q.ev("addDays(today(),30)")); q.save_form()
    check("future harvest date asks for confirmation", any("in the future" in m for m in q.dialogs), q.dialogs)
    q.ev("(()=>{const h=DB.harvests.find(h=>h.wet===100&&h.date>today());if(h){DB.harvests=DB.harvests.filter(x=>x!==h);save()}})()")
    q.close_sheets()


# ---------------------------------------------------------------- 4
@scenario(4, "Empty states: brand-new data on every screen, search with nothing to find")
def t4():
    q = Phone(pw, host, "empty"); q.setup(); pg = q.pg; n = len(q.errors)
    q.ev("(()=>{for(const c of ['spawn','tubs','plates','substrates','harvests','stocklog','journal'])DB[c]=[];save();render()})()")
    seen = []
    for t, subs in [("home", [None]), ("grows", ["spawn", "tubs", "plates"]), ("substrate", ["batches", "recipes", "tools"]), ("inv", ["supplies", "equipment", "dry"]), ("stats", ["overview", "history", "species"])]:
        for s in subs:
            q.tab(t, s); seen.append(len(pg.inner_text("#view")) > 20)
    check("all 13 screens render with helpful empty states", all(seen))
    check("empty grain spawn shows an 'Add' call to action", (q.tab("grows", "spawn") or True) and "Add Grain Spawn" in pg.inner_text("#view"))
    q.ev("openSearch()"); pg.fill("#sq", "zz"); pg.wait_for_timeout(150)
    check("search with no matches says so", "No matches" in pg.inner_text("#sres"))
    check("no JS errors on empty screens", not errs_since(q, n), q.errors[n:])
    q.close()


# ---------------------------------------------------------------- 5
@scenario(5, "Required fields: saving without a label is refused")
def t5():
    q = main_phone(); pg = q.pg; n0 = q.ev("DB.spawn.length")
    q.ev("editItem('spawn')"); pg.fill("#f_label", "   "); q.save_form()
    check("blank label refused with a message", q.ev("DB.spawn.length") == n0 and "required" in q.toast() and pg.is_visible("#f_label"))
    q.close_sheets()


# ---------------------------------------------------------------- 6
@scenario(6, "Rapid interactions: triple-tap Save, rapid quick-logs, tab spamming")
def t6():
    q = main_phone(); pg = q.pg; n = len(q.errors)
    q.ev("editItem('spawn')"); pg.fill("#f_label", "Triple tap")
    q.ev("const b=document.getElementById('snr');b.click();b.click();b.click();"); pg.wait_for_timeout(500)
    check("triple-tapping Save creates exactly one item", q.ev("DB.spawn.filter(s=>s.label==='Triple tap').length") == 1)
    q.close_sheets()
    jid = q.ev("DB.spawn.find(s=>s.label==='Triple tap').id"); q.tab("home")
    for _ in range(5):
        pg.fill(f"#q_{jid}", "15"); pg.click(f"[data-quick='spawn:{jid}']")
    check("5 rapid quick-logs → one entry for today", q.ev(f"DB.journal.filter(j=>j.ref==='{jid}'&&j.date===today()).length") == 1)
    for i in range(20):
        pg.click(f"#tabs [data-tab={['home','grows','substrate','inv','stats'][i % 5]}]")
    check("20 rapid tab switches: no errors", not errs_since(q, n), q.errors[n:])


# ---------------------------------------------------------------- 7
@scenario(7, "Quick log: same-day update, invalid values")
def t7():
    q = main_phone(); pg = q.pg; q.tab("home")
    jid = q.ev("DB.spawn.find(s=>s.label==='Triple tap').id")
    pg.fill(f"#q_{jid}", "25"); pg.click(f"[data-quick='spawn:{jid}']"); pg.wait_for_timeout(150)
    check("second log today updates the value (15 → 25), no duplicate", q.ev(f"(e=>e.length===1&&e[0].pct===25)(DB.journal.filter(j=>j.ref==='{jid}'&&j.date===today()))"))
    q.ev(f"document.getElementById('q_{jid}').value='500'"); pg.click(f"[data-quick='spawn:{jid}']"); pg.wait_for_timeout(150)
    check("quick log of 500% refused", "0 to 100" in q.toast() and q.ev(f"DB.journal.find(j=>j.ref==='{jid}'&&j.date===today()).pct") == 25)


# ---------------------------------------------------------------- 8
@scenario(8, "Navigation: nested sheets, back/close, browser Back button")
def t8():
    q = main_phone(); pg = q.pg; url = pg.url
    q.tab("grows", "spawn"); pg.click("#view .row[data-k=spawn] .t1 >> nth=0"); pg.wait_for_timeout(300)
    pg.click("#snr"); pg.wait_for_timeout(200)
    check("detail → edit = 2 sheets deep", q.ev("STACK.length") == 2)
    pg.click("#snl"); pg.wait_for_timeout(200)
    check("Cancel on an unchanged form goes back without asking", q.ev("STACK.length") == 1)
    pg.go_back(); pg.wait_for_timeout(500)
    check("browser Back closes the sheet and stays in the app", q.ev("STACK.length") == 0 and pg.url.split("#")[0] == url.split("#")[0] and q.unlocked())
    q.ev("sheetOpen(settingsFn)"); pg.wait_for_timeout(200); q.ev("closeSheet()"); pg.wait_for_timeout(300)
    q.ev("sheetOpen(settingsFn)"); pg.wait_for_timeout(300); pg.go_back(); pg.wait_for_timeout(500)
    check("after closing a sheet in-app, Back still closes the next sheet (history stays in step)", q.ev("STACK.length") == 0 and q.unlocked() and pg.url.startswith(host.base))


# ---------------------------------------------------------------- 9
@scenario(9, "Unsaved changes: Cancel, backdrop and Back all ask before discarding")
def t9():
    q = main_phone(); pg = q.pg
    q.dialogs.clear(); q.dismiss = True; seen = q.dialogs
    q.ev("editItem('spawn')"); pg.fill("#f_label", "typed text")
    pg.click("#snl"); pg.wait_for_timeout(200)
    check("Cancel with typed text asks first", any("Discard" in m for m in seen) and pg.is_visible("#f_label"))
    check("…and keeps what you typed when you say no", pg.input_value("#f_label") == "typed text")
    q.ev("document.getElementById('ov').click()"); pg.wait_for_timeout(200)
    check("tapping outside the sheet also asks", len(seen) >= 2 and pg.is_visible("#f_label"))
    pg.go_back(); pg.wait_for_timeout(400)
    check("browser Back also asks and keeps the form", len(seen) >= 3 and pg.is_visible("#f_label"))
    q.dismiss = False
    pg.click("#snl"); pg.wait_for_timeout(300)
    check("confirming discards it", q.ev("STACK.length") == 0)


# ---------------------------------------------------------------- 10
@scenario(10, "Auto-lock with a form open keeps an encrypted draft to resume")
def t10():
    q = main_phone(); pg = q.pg
    q.ev("S().lockAfter=0;save()")
    q.ev("editItem('spawn')"); pg.fill("#f_label", "Half-typed jar"); pg.fill("#f_grain", "Oats")
    q.ev("Object.defineProperty(document,'visibilityState',{get:()=>'hidden',configurable:true});document.dispatchEvent(new Event('visibilitychange'))")
    check("app locked", wait(lambda: pg.is_visible("#lkp"), 5) and not q.unlocked())
    q.ev("Object.defineProperty(document,'visibilityState',{get:()=>'visible',configurable:true});document.dispatchEvent(new Event('visibilitychange'))")
    check("draft is stored encrypted (not readable on disk)", "Half-typed jar" not in q.storage_dump())
    q.unlock(); pg.wait_for_timeout(900)
    check("resume offered after unlock", "Half-typed jar" in pg.inner_text("#as"))
    q.as_pick("Resume editing"); pg.wait_for_timeout(300)
    check("form reopened with what you typed", pg.input_value("#f_label") == "Half-typed jar" and pg.input_value("#f_grain") == "Oats")
    q.save_form()
    check("saving it creates the jar; draft cleared", q.ev("DB.spawn.some(s=>s.label==='Half-typed jar')&&!S().draft"))
    q.ev("S().lockAfter=5;save()"); q.close_sheets()


# ---------------------------------------------------------------- 11
@scenario(11, "Deleting something that's in use warns, labels links as deleted, and Undo relinks")
def t11():
    q = main_phone(); pg = q.pg
    q.ev("(()=>{const s={id:'spx',name:'Test species'};DB.species.push(s);DB.spawn.find(j=>j.label==='Half-typed jar').speciesId='spx';save()})()")
    q.dialogs.clear(); q.ev("delItem('species',find('species','spx'))"); pg.wait_for_timeout(300)
    check("confirmation says what uses it", any("Used by 1 grain spawn" in m for m in q.dialogs), q.dialogs)
    check("linked jar now shows 'Deleted species'", q.ev("sp(DB.spawn.find(j=>j.label==='Half-typed jar').speciesId)") == "Deleted species")
    pg.click("#toast .tact"); pg.wait_for_timeout(200)
    check("Undo restores the species and the link", q.ev("sp(DB.spawn.find(j=>j.label==='Half-typed jar').speciesId)") == "Test species")


# ---------------------------------------------------------------- 12
@scenario(12, "Supplies never go below zero (logging use and mixing batches)")
def t12():
    q = main_phone(); pg = q.pg
    q.ev("(()=>{const s=n=>DB.supplies.find(x=>x.name===n);s('Isopropyl alcohol 70%').qty=50;s('Coco coir').qty=1;s('Vermiculite').qty=100;s('Gypsum').qty=1000;save()})()")
    q.ev("adjustSupply(DB.supplies.find(x=>x.name==='Isopropyl alcohol 70%'),-1)"); pg.fill("#f_amt", "200"); q.save_form()
    check("over-use asks, then logs it as used up (0, not −150)", q.ev("DB.supplies.find(x=>x.name==='Isopropyl alcohol 70%').qty") == 0)
    q.close_sheets()
    q.ev("sheetOpen(mixFn(DB.recipes.find(r=>r.name==='CVG').id))"); pg.fill("#mx_amt", "36"); q.save_form()
    coir = q.ev("DB.supplies.find(x=>x.name==='Coco coir')")
    check("mixing 3 bricks with 1 on hand → 0 left, noted 'ran out'", coir["qty"] == 0 and "ran out" in coir["log"][-1]["note"], coir)
    q.close_sheets()


# ---------------------------------------------------------------- 13
@scenario(13, "Refresh and reopen: data identical after reload and after closing the app")
def t13():
    global p
    q = main_phone(); pg = q.pg
    sig = "JSON.stringify(COLS.map(c=>DB[c].length))+DB.journal.length"
    before = q.ev(sig)
    pg.reload(); q.booted()
    check("reload lands on the lock screen", pg.is_visible("#lkp") and not q.unlocked())
    q.unlock()
    check("data identical after reload", q.ev(sig) == before)
    q.close(); p = Phone(pw, host, "main"); p.reopen()
    check("data identical after closing and reopening the app", p.ev(sig) == before)


# ---------------------------------------------------------------- 14
@scenario(14, "Interrupted saves: main storage failing (full) loses nothing")
def t14():
    q = main_phone(); pg = q.pg
    q.ev("(()=>{const o=Storage.prototype.setItem;window.__o=o;Storage.prototype.setItem=function(k,v){if(k==='cultivate.data')throw new DOMException('full','QuotaExceededError');return o.call(this,k,v)}})()")
    q.ev("(()=>{DB.species.push({id:'qf',name:'Saved while storage full'});changed()})()"); q.ev("flushSave()"); pg.wait_for_timeout(500)
    check("user is warned main storage is failing", "full or failing" in q.toast())
    check("no stale copy left in main storage", q.ev("localStorage.getItem('cultivate.data')") is None)
    pg.reload(); q.booted(); q.unlock()
    check("edit made while storage was full survives a restart", q.ev("DB.species.some(s=>s.id==='qf')"))
    q.ev("(()=>{DB.species.push({id:'fast2',name:'Closed instantly'});save()})()")
    q.close(); globals()["p"] = Phone(pw, host, "main"); p.reopen()
    check("edit made right before closing the app survives", p.ev("DB.species.some(s=>s.id==='fast2')"))


# ---------------------------------------------------------------- 15
@scenario(15, "Two copies disagree: the newer one wins")
def t15():
    q = main_phone(); pg = q.pg
    old = q.ev("localStorage.getItem('cultivate.data')")
    q.ev("(()=>{DB.species.push({id:'newer',name:'Only in newer copy'});save()})()"); q.ev("flushSave()"); pg.wait_for_timeout(300)
    q.ev("(s=>localStorage.setItem('cultivate.data',s))", old)  # main storage rolled back to an older copy
    pg.reload(); q.booted(); q.unlock()
    check("newer mirror copy chosen over stale main copy", q.ev("DB.species.some(s=>s.id==='newer')"))


# ---------------------------------------------------------------- 16
@scenario(16, "Network failure: GitHub down / phone offline")
def t16():
    q = main_phone(); pg = q.pg; n = len(q.errors)
    host.offline = True
    q.ev("checkUpdates(true)"); pg.wait_for_timeout(1500)
    check("update check while GitHub is down → friendly message", "offline" in q.toast().lower() or "latest" in q.toast().lower(), q.toast())
    q.ev("sheetOpen(settingsFn)"); pg.wait_for_timeout(1500)
    check("Settings shows 'Offline' for latest version", "Offline" in pg.inner_text("#appStatus"))
    q.close_sheets()
    q.ctx.set_offline(True); pg.reload(); q.booted()
    check("app opens with no network at all", pg.is_visible("#lkp") and q.unlock())
    q.ev("(()=>{DB.species.push({id:'off',name:'Made offline'});changed()})()"); q.ev("flushSave()")
    q.ctx.set_offline(False); host.offline = False; pg.reload(); q.booted(); q.unlock()
    check("data made offline is still there back online", q.ev("DB.species.some(s=>s.id==='off')"))
    check("no JS errors during network failures", not errs_since(q, n), q.errors[n:])


# ---------------------------------------------------------------- 17
@scenario(17, "Interrupted restore: corrupted / wrong backup files leave data untouched")
def t17():
    q = main_phone(); pg = q.pg
    sig = "JSON.stringify(COLS.map(c=>DB[c].length))"; before = q.ev(sig)
    q.downloads.clear(); q.settings(); q.tap_row("Export encrypted backup"); wait(lambda: q.downloads, 5)
    full = Path(q.downloads[0].path()).read_text()
    Path(host.dir / "cut.json").write_text(full[: len(full) // 2])
    Path(host.dir / "notbackup.json").write_text('{"hello":"world"}')
    for f in ("cut.json", "notbackup.json"):
        q.ev("$('#imp').dataset.mode='replace'"); pg.set_input_files("#imp", str(host.dir / f)); pg.wait_for_timeout(800)
    check("half-written and unrelated files are refused with a message", "isn’t a Cultivate backup" in q.toast() or "doesn’t look" in q.toast() or "JSON" in q.toast(), q.toast())
    check("data untouched", q.ev(sig) == before)
    Path(host.dir / "good.json").write_text(full); q.dialogs.clear()
    q.ev("$('#imp').dataset.mode='replace'"); pg.set_input_files("#imp", str(host.dir / "good.json")); pg.wait_for_timeout(1200)
    check("valid backup shows a preview (date, version, counts) before replacing", any("Backup from" in m and "harvests" in m for m in q.dialogs), q.dialogs[-1:])
    check("valid restore keeps data identical", q.ev(sig) == before)
    q.close_sheets()


# ---------------------------------------------------------------- 18
@scenario(18, "CSV import edge cases: BOM, semicolons, units, decimal commas, bad rows, duplicates")
def t18():
    q = main_phone(); pg = q.pg; n0 = q.ev("DB.harvests.length")
    Path(host.dir / "a.csv").write_text("﻿date;species;tub;flush;wet_g;dry_g;notes\n2024-05-01;Pearl oyster;Bucket 9;1;500 g;45,5 g;semi\n;Pearl oyster;Bucket 9;2;300;30;no date\n2024-05-20;Pearl oyster;Bucket 9;2;;;no weights\n", encoding="utf-8")
    pg.set_input_files("#impcsv", str(host.dir / "a.csv")); pg.wait_for_timeout(800)
    h = q.ev("DB.harvests.find(h=>h.notes==='semi')")
    check("semicolon CSV with BOM imports", h is not None)
    check("'500 g' → 500 and '45,5 g' → 45.5", h and h["wet"] == 500 and h["dry"] == 45.5, h)
    check("rows without a date or weight are skipped and reported", q.ev("DB.harvests.length") == n0 + 1 and "2 rows skipped" in q.toast(), q.toast())
    pg.set_input_files("#impcsv", str(host.dir / "a.csv")); pg.wait_for_timeout(800)
    check("importing the same file again skips duplicates", q.ev("DB.harvests.length") == n0 + 1 and ("duplicate" in q.toast() or "No usable" in q.toast()), q.toast())
    Path(host.dir / "junk.csv").write_bytes(b"\x00\x01garbage")
    pg.set_input_files("#impcsv", str(host.dir / "junk.csv")); pg.wait_for_timeout(600)
    check("garbage file → friendly message, nothing imported", q.ev("DB.harvests.length") == n0 + 1 and len(q.toast()) > 5)


# ---------------------------------------------------------------- 19
@scenario(19, "CSV export: Excel-friendly and safe from formula injection")
def t19():
    q = main_phone(); pg = q.pg
    q.ev("(()=>{DB.harvests.push({id:'inj',date:'2024-06-01',wet:10,dry:1,notes:'=HYPERLINK(\"http://evil\")'});save()})()")
    q.downloads.clear(); q.settings(); q.tap_row("Export harvests (CSV)"); wait(lambda: q.downloads, 5)
    raw = Path(q.downloads[0].path()).read_bytes(); txt = raw.decode("utf-8")
    check("starts with a UTF-8 byte-order mark (Excel shows names correctly)", raw.startswith(b"\xef\xbb\xbf"))
    check("formula cells neutralised", "\"'=HYPERLINK" in txt and '"=HYPERLINK' not in txt)
    check("Pearl oyster harvest exported with its numbers", "Pearl oyster" in txt and '"500"' in txt and '"45.5"' in txt)
    q.close_sheets()


# ---------------------------------------------------------------- 20
@scenario(20, "Backup reminder counts changes and resets after export")
def t20():
    q = main_phone(); pg = q.pg
    q.ev("(()=>{S().changes=59;S().lastBackup=today();save()})()")
    q.ev("changed()"); q.tab("home")
    check("60 changes since today's backup → reminder", "Export an encrypted backup" in pg.inner_text("#view"))
    q.downloads.clear(); q.ev("DO.export()"); wait(lambda: q.downloads, 5); pg.wait_for_timeout(300)
    check("exporting resets the counter and clears the reminder", q.ev("S().changes") == 0 and "Export an encrypted backup" not in pg.inner_text("#view"))


# ---------------------------------------------------------------- 21
@scenario(21, "Passcode guessing is throttled and survives a relaunch")
def t21():
    q = main_phone(); pg = q.pg
    q.ev("lock()")
    for i in range(5):
        pg.fill("#lkp", f"nope-{i}x"); pg.click("#lkgo")
        wait(lambda: not pg.is_disabled("#lkgo") or q.ev("waitLeft()>0"), 15)
    check("after 5 wrong tries the button waits", pg.is_disabled("#lkgo") and "Try again in" in pg.inner_text("#lkgo"))
    pg.reload(); q.booted()
    check("the wait survives closing and reopening", pg.is_disabled("#lkgo") and q.ev("waitLeft()") > 0)
    pg.fill("#lkp", PASS); q.ev("document.getElementById('lkf').requestSubmit()"); pg.wait_for_timeout(800)
    check("even the right passcode is held until the wait ends", not q.unlocked())
    q.ev("(()=>{const f=JSON.parse(localStorage.getItem('cultivate.lockfail'));f.until=Date.now()-1;localStorage.setItem('cultivate.lockfail',JSON.stringify(f))})()")
    pg.reload(); q.booted()
    check("after the wait, the right passcode unlocks and clears the counter", q.unlock() and q.ev("localStorage.getItem('cultivate.lockfail')") is None)


# ---------------------------------------------------------------- 22
@scenario(22, "Changing to a weak passcode warns; recovery key still unlocks")
def t22():
    q = main_phone(); pg = q.pg
    q.dialogs.clear(); q.dismiss = True; seen = q.dialogs
    q.settings(); q.tap_row("Change passcode")
    for v in (PASS, "111111"):
        wait(lambda: pg.is_visible("#sec_in"), 5); pg.fill("#sec_in", v); pg.click("#snr"); pg.wait_for_timeout(300)
    pg.wait_for_timeout(500)
    check("weak new passcode warned about and not applied", any("easy to guess" in m for m in seen) and q.ev("unwrapAny(VAULT,'" + PASS + "').then(r=>!!r)"))
    q.dismiss = False; q.close_sheets()


# ---------------------------------------------------------------- 23
@scenario(23, "Search finds jars, species and journal notes; '/' opens it")
def t23():
    q = main_phone(); pg = q.pg
    q.ev("(()=>{const j=DB.spawn.find(s=>s.label==='Half-typed jar');DB.journal.push({id:'jn',ref:j.id,refCol:'spawn',date:today(),note:'faint sour smell near lid'});save()})()")
    q.close_sheets(); pg.keyboard.press("/"); pg.wait_for_timeout(300)
    check("'/' opens search", pg.is_visible("#sq"))
    pg.fill("#sq", "sour smell"); pg.wait_for_timeout(150)
    check("finds a journal note", "Half-typed jar" in pg.inner_text("#sres") and "Journal" in pg.inner_text("#sres"))
    pg.fill("#sq", "pearl"); pg.wait_for_timeout(150)
    check("finds by species name", "Pearl oyster" in pg.inner_text("#sres"))
    pg.fill("#sq", "half-typed"); pg.wait_for_timeout(150); pg.click("#sres .row >> nth=0"); pg.wait_for_timeout(300)
    check("tapping a result opens it", pg.is_visible("#sheet .hero h2:has-text('Half-typed jar')"))
    q.close_sheets()


# ---------------------------------------------------------------- 24
@scenario(24, "Long lists collapse and expand")
def t24():
    q = main_phone(); pg = q.pg
    q.ev("(()=>{for(let i=0;i<12;i++)DB.spawn.push({id:'old'+i,label:'Old jar '+i,status:'Spawned',inoculated:addDays(today(),-100-i)});save()})()")
    q.tab("grows", "spawn")
    fin = q.ev("[...document.querySelectorAll('#view .sec')].find(s=>s.innerText.includes('FINISHED')||s.innerText.includes('Finished'))?.querySelectorAll('.row[data-k=spawn]').length")
    check("Finished shows the 8 most recent", fin == 8, fin)
    q.tap_row("Show all", "#view")
    fin2 = q.ev("document.querySelectorAll('#view .row[data-k=spawn]').length")
    check("'Show all' expands the list", fin2 >= 12, fin2)


# ---------------------------------------------------------------- 25
@scenario(25, "Check & repair data fixes broken links and impossible values")
def t25():
    q = main_phone(); pg = q.pg
    q.ev("(()=>{DB.tubs.push({id:'orph',name:'Orphan tub',substrateId:'gone',spawnId:'gone2',status:'Done'});DB.journal.push({id:'jj',ref:'nothing',refCol:'spawn',date:today(),note:'x'});DB.supplies[1].qty=-5;DB.species.push({id:'dup',name:'A'},{id:'dup',name:'B'});save()})()")
    q.settings(); q.tap_row("Check & repair data")
    txt = pg.inner_text("#sheet")
    check("finds the broken links, orphan entry, negative amount and duplicate id", all(t in txt for t in ["deleted substrate batch", "deleted grain spawn", "deleted item", "below zero", "duplicate ID"]), txt[:400])
    pg.click("#sheet .row.btn:has-text('Repair')"); pg.wait_for_timeout(600)
    check("repair fixes everything and snapshots first", q.ev("scanData().filter(i=>!i.warnOnly).length") == 0 and "pre-repair" in q.ev("IDB.snaps().then(a=>a.map(s=>s.reason))"))
    q.close_sheets()


# ---------------------------------------------------------------- 26
@scenario(26, "Errors after startup are caught, shown kindly, and logged locally without grow data")
def t26():
    q = main_phone(); pg = q.pg
    q.ev("setTimeout(()=>{throw new Error('simulated glitch')},0)"); pg.wait_for_timeout(400)
    check("friendly 'your data is safe' message", "data is safe" in q.toast())
    q.settings(); pg.wait_for_timeout(800)
    check("Settings shows storage health", "used" in pg.inner_text("#sthealth"))
    q.tap_row("Diagnostics")
    check("error logged in Diagnostics", "simulated glitch" in pg.inner_text("#sheet"))
    diag = q.ev("localStorage.getItem('cultivate.diag')")
    check("diagnostics contain no grow data", not any(s in diag for s in ["Pearl oyster", "Half-typed", "Bucket 9"]))
    q.close_sheets()


# ---------------------------------------------------------------- 27
@scenario(27, "Accessibility: keyboard / VoiceOver access, live announcements, touch targets")
def t27():
    q = main_phone(); pg = q.pg; q.tab("grows", "spawn")
    check("tappable rows are buttons reachable by keyboard", q.ev("[...document.querySelectorAll('#view .row[data-fn]')].every(r=>r.getAttribute('role')==='button'&&r.tabIndex===0)"))
    q.ev("document.querySelector('#view .row[data-k=spawn]').focus()"); pg.keyboard.press("Enter"); pg.wait_for_timeout(300)
    check("Enter on a focused row opens it", q.ev("STACK.length") == 1)
    pg.keyboard.press("Escape"); pg.wait_for_timeout(300)
    check("Escape closes it", q.ev("STACK.length") == 0)
    check("toasts are announced (aria-live)", q.ev("document.getElementById('toast').getAttribute('aria-live')") == "polite")
    q.ev("sheetOpen(settingsFn)"); pg.wait_for_timeout(300)
    sz = q.ev("(b=>{const r=b.getBoundingClientRect();return [r.width,r.height]})(document.querySelector('#sheet .ib'))")
    check("small info buttons have ≥44pt touch targets", sz[0] >= 44 and sz[1] >= 44, sz)
    q.close_sheets()


# ---------------------------------------------------------------- 28
@scenario(28, "Layouts: iPhone SE, iPhone 17 Pro, iPad, desktop, dark mode")
def t28():
    bad = []
    for name, vp, mob, scheme in [("se", (375, 667), True, "light"), ("pro", (402, 874), True, "dark"), ("ipad", (820, 1180), True, "light"), ("desk", (1280, 800), False, "dark")]:
        q = Phone(pw, host, "lay-" + name, viewport=vp, mobile=mob, scheme=scheme); q.setup(); pg = q.pg
        for t in ["home", "grows", "substrate", "inv", "stats"]:
            q.tab(t)
            o = q.ev("document.documentElement.scrollWidth-innerWidth")
            if o > 0: bad.append((name, t, o))
        q.ev("sheetOpen(detailFn('recipes',DB.recipes[0].id))"); pg.wait_for_timeout(400)
        if q.ev("document.getElementById('sbody').scrollWidth-document.getElementById('sbody').clientWidth") > 0: bad.append((name, "sheet"))
        tb = q.ev("(r=>[r.top,r.bottom])(document.getElementById('tabs').getBoundingClientRect())")
        if tb[1] > vp[1] + 1: bad.append((name, "tabbar", tb))
        if q.errors: bad.append((name, "errors", q.errors[:2]))
        q.close()
    check("no horizontal overflow, tab bar on screen, no errors on 4 devices", not bad, bad)


# ---------------------------------------------------------------- 29
@scenario(29, "Privacy: app-switcher cover, nothing readable on disk")
def t29():
    q = main_phone(); pg = q.pg
    q.ev("Object.defineProperty(document,'visibilityState',{get:()=>'hidden',configurable:true});document.dispatchEvent(new Event('visibilitychange'))")
    check("content is covered when you leave the app", q.ev("document.body.classList.contains('veil')"))
    q.ev("Object.defineProperty(document,'visibilityState',{get:()=>'visible',configurable:true});document.dispatchEvent(new Event('visibilitychange'))")
    check("…and uncovered when you come back", not q.ev("document.body.classList.contains('veil')"))
    q.ev("flushSave()"); dump = q.storage_dump()
    leaks = [s for s in ["Pearl oyster", "Half-typed jar", "faint sour smell", "Bucket 9", "Test species"] if s in dump]
    check("no readable grow data anywhere in storage", not leaks, leaks)


# ---------------------------------------------------------------- 30
@scenario(30, "Cross-feature: jar → tub (substrate) → harvest → stock → stats → delete/undo → badge")
def t30():
    q = main_phone(); pg = q.pg
    q.ev("(()=>{window.__badge=[];navigator.setAppBadge=n=>{__badge.push(n);return Promise.resolve()};navigator.clearAppBadge=()=>{__badge.push(0);return Promise.resolve()}})()")
    q.ev("(()=>{DB.substrates.push({id:'sb',name:'CVG X',qty:20,unit:'qt',status:'Ready',treatment:'Pasteurized',treated:today()});DB.spawn.push({id:'jx',label:'Flow jar',status:'Fully colonized',inoculated:addDays(today(),-14)});save()})()")
    q.ev("editItem('tubs',null,{spawnId:'jx',substrateId:'sb'})"); pg.fill("#f_name", "Flow tub"); pg.fill("#f_subQty", "8"); q.save_form()
    check("tub uses 8 qt → batch 12 qt Partly used; jar Spawned", q.ev("find('substrates','sb').qty===12&&find('substrates','sb').status==='Partly used'&&find('spawn','jx').status==='Spawned'"))
    tid = q.ev("DB.tubs.find(t=>t.name==='Flow tub').id")
    stock0, dry0 = q.ev("totalStock()"), q.ev("sum(DB.harvests,'dry')")
    q.act("Harvest"); pg.fill("#f_wet", "400"); pg.fill("#f_dry", "40"); q.save_form()
    hid = q.ev(f"DB.harvests.find(h=>h.tubId==='{tid}').id")
    check("harvest adds to kitchen stock and lifetime stats", q.ev("totalStock()") == stock0 + 40 and q.ev("sum(DB.harvests,'dry')") == dry0 + 40)
    q.close_sheets(); q.ev(f"delItem('harvests',find('harvests','{hid}'))"); pg.wait_for_timeout(200)
    check("deleting the harvest updates stock and stats", q.ev("totalStock()") == stock0 and q.ev("sum(DB.harvests,'dry')") == dry0)
    pg.click("#toast .tact"); pg.wait_for_timeout(200)
    check("Undo brings both back", q.ev("totalStock()") == stock0 + 40)
    q.ev("(()=>{DB.equipment[0].status='Needs attention';changed()})()")
    check("app icon badge shows how many things need attention", q.ev("__badge.length>0&&__badge[__badge.length-1]===alerts().length&&alerts().length>0"))


# ---------------------------------------------------------------- run
failed = []
for n, t, fn in SCEN:
    if ONLY and str(n) not in ONLY:
        continue
    section(f"Test {n}: {t}")
    before = len(RESULTS)
    try:
        fn()
    except Exception as e:
        check(f"test {n} ran to completion", False, repr(e)[:400])
        try:
            if p: p.close_sheets()
        except Exception:
            pass
    for ph in [p]:
        if ph: ph.dismiss = False
    if not all(c for _, c in RESULTS[before:]):
        failed.append(n)
try:
    if p: p.close()
except Exception:
    pass
host.stop(); pw.stop()
ok = summary()
print(f"Scenarios: {len(SCEN) - len(failed) if not ONLY else len(ONLY) - len(failed)} passed, failed: {failed}")
sys.exit(0 if ok else 1)
