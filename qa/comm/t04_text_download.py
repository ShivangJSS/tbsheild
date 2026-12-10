"""3 (text content) and 4 (sync download, change-lab, cancel)."""
import sys
import time
import uuid

from common import Phone, Web, act, show
from t03_sync_upload import iso, up, vouchers

coord, p1, p2 = Web.get("coord"), Phone.get("lab1"), Phone.get("lab2")
which = sys.argv[1] if len(sys.argv) > 1 else "all"

if which in ("all", "text"):
    t = vouchers("text")
    V = t["CXR"]
    print("== text in remarks / reason", V)
    r = up("submit with plain remarks", p1, [act("submit_result", V, {"option_id": 1, "remarks": "plain"})])
    rid = p1.call("POST", "/lab/vouchers/verify", json={"code": V})
    rid = (rid.json().get("errors") or [{}])[0]
    hist = {x["voucher_id"]: x for x in p1.call("GET", "/lab/history").json()}
    rid = hist[V]["result"]["result_id"]
    print("result id", rid)
    texts = {
        "emoji": "Lungs clear \U0001F600\U0001FAC1 ok",
        "tamil": "நுரையீரல் இயல்பு – हिंदी",
        "sql": "'; DROP TABLE lab_result; -- \" OR 1=1",
        "html": "<script>alert(1)</script><img src=x onerror=alert(2)> & <b>bold</b>",
        "long 5000": "L" * 5000,
        "long 300 emoji": "\U0001F600" * 300,
        "nul char": "before\u0000after",
        "controls": "line1\nline2\ttab\r‮rtl​",
        "only spaces": "     ",
        "template braces": "{{name}} {{ben_id}} %s %(x)s ${x}",
    }
    opt = 1
    for label, text in texts.items():
        opt = 2 if opt != 2 else 3
        r = up(f"correct with remarks+reason: {label}", p1, [act("correct_result", V, {"option_id": opt, "reason": text, "remarks": text})])
        got = coord.call("GET", f"/results/{rid}")
        if got.status_code != 200:
            print("      MIS GET /results ->", got.status_code, got.text[:200]); continue
        j = got.json()
        same = j["remarks"] == text
        print(f"      MIS remarks same={same} len={len(j['remarks'] or '')} value={ascii(j['remarks'])[:110]} | last reason={ascii(j['corrections'][-1]['reason'])[:70] if j['corrections'] else None}")
        pdf = coord.call("GET", f"/results/{rid}/report.pdf")
        print(f"      report.pdf -> {pdf.status_code} {pdf.headers.get('content-type')} {len(pdf.content)} bytes {'' if pdf.status_code == 200 else pdf.text[:200]}")
    bad = ('{"actions":[{"client_uuid":"%s","action":"correct_result","ref_id":"%s","payload":{"option_id":1,"reason":"lone \\ud83d surrogate","remarks":"lone \\ud83d surrogate"}}]}' % (uuid.uuid4(), V)).encode()
    up("lone UTF-16 surrogate in remarks", p1, None, raw_body=bad)
    up("invalid UTF-8 bytes in body", p1, None, raw_body=b'{"actions":[{"client_uuid":"%s","action":"correct_result","ref_id":"%s","payload":{"option_id":1,"reason":"\xff\xfe","remarks":"\xff"}}]}' % (str(uuid.uuid4()).encode(), V.encode()))
    j = coord.call("GET", f"/results/{rid}").json()
    print("final MIS result:", j["status"], j["result"], ascii(j["remarks"])[:80], "corrections:", len(j["corrections"]))
    msgs = coord.call("GET", f"/messages?beneficiary={t['ben']}&size=200").json()
    print("messages for this beneficiary:", msgs["total"], sorted({m["template_id"] for m in msgs["items"]}))
    leak = [m["body"][:160] for m in msgs["items"] if "script" in m["body"] or "DROP" in m["body"]]
    print("message bodies carrying remarks text:", leak[:2])
    tl = coord.call("GET", f"/beneficiaries/{t['ben']}/timeline")
    print("timeline ->", tl.status_code, tl.text[:300])
    live = p1.call("POST", f"/lab/results/{rid}/correct", json={"option_id": 1, "reason": "live \U0001F600 <i>x</i>", "remarks": "நன்று \U0001F600"})
    show("live correct with emoji", live, 80)

if which in ("all", "down"):
    print("== download: since formats")
    for s in ("", "yesterday", "0", "-1", "1e10", "99999999999999999999", "2026-11-24", "2026-11-24T10:00:00Z", "2026-11-24T10:00:00+05:30", "2026-11-24 10:00:00", "0001-01-01T00:00:00", "0000-00-00T00:00:00",
              "9999-12-31T23:59:59.999999", "9999-12-31T23:59:59-14:00", "0001-01-01T00:00:00+14:00", "1900-01-01T00:00:00", "2026-13-45T00:00:00", "2026-11-24T10:00:00.123456789", "' OR 1=1 --", "null", "2099-01-01T00:00:00"):
        r = p1.call("GET", "/lab/sync", params={"since": s})
        j = r.json() if r.status_code == 200 else None
        print(f"   since={s!r:<36} -> {r.status_code} " + (f"full={j['full']} vouchers={len(j['vouchers'])} removed={len(j['removed_voucher_ids'])}" if j else r.text[:230]))
    r = p1.call("GET", "/lab/sync?since=2099-01-01T00:00:00&since=2000-01-01T00:00:00")
    print("   since given twice ->", r.status_code, len(r.json()["vouchers"]) if r.status_code == 200 else r.text[:100])
    r = p1.call("GET", "/lab/sync?junk=1&limit=999999")
    print("   unknown params ->", r.status_code)

    print("== download: coordinator changes")
    d = vouchers("down")
    c1, c2 = p1.call("GET", "/lab/sync").json(), p2.call("GET", "/lab/sync").json()
    cur1, cur2 = c1["cursor"], c2["cursor"]
    print("vouchers on phones at start:", d["CXR"] in [v["voucher_id"] for v in c1["vouchers"]], d["IGRA"] in [v["voucher_id"] for v in c2["vouchers"]], "cursor", cur1)
    for test in ("CXR", "IGRA", "TST"):
        av = coord.call("GET", f"/labs/available?test={test}&facility=F01")
        print("   labs available for", test, "->", av.status_code, [(x.get("lab_id"), x.get("name")) for x in av.json()] if av.status_code == 200 else av.text[:200])
    time.sleep(3)
    show("coordinator cancels the CXR voucher", coord.call("POST", f"/vouchers/{d['CXR']}/cancel", json={"reason": "QA cancel test"}), 120)
    inc = p1.call("GET", "/lab/sync", params={"since": cur1}).json()
    print("   incremental sync shows it as:", [(v["voucher_id"], v["status"]) for v in inc["vouchers"] if v["voucher_id"] == d["CXR"]], "removed:", inc["removed_voucher_ids"])
    full = p1.call("GET", "/lab/sync").json()
    print("   full sync contains the cancelled voucher:", d["CXR"] in [v["voucher_id"] for v in full["vouchers"]])
    up("phone uploads test_done for the cancelled voucher", p1, [act("test_done", d["CXR"], {})])
    up("... backdated test_done_on + submit_result", p1, [act("test_done", d["CXR"], {"test_done_on": iso(0)}), act("submit_result", d["CXR"], {"option_id": 1})])
    show("live verify of the cancelled voucher", p1.call("POST", "/lab/vouchers/verify", json={"code": d["CXR"]}))
    show("live test-done of the cancelled voucher", p1.call("POST", f"/lab/vouchers/{d['CXR']}/test-done", json={}))
    show("live result of the cancelled voucher", p1.call("POST", f"/lab/vouchers/{d['CXR']}/result", json={"option_id": 1}))
    print("   MIS voucher status:", coord.call("GET", f"/vouchers/{d['CXR']}").json().get("status"))

    others = [x["lab_id"] for x in coord.call("GET", "/labs/available?test=IGRA&facility=F01").json() if x["lab_id"] != "L02"]
    if others:
        to = others[0]
        show(f"coordinator moves the IGRA voucher L02 -> {to}", coord.call("POST", f"/vouchers/{d['IGRA']}/change-lab", json={"lab_id": to, "reason": "QA move"}), 120)
        inc = p2.call("GET", "/lab/sync", params={"since": cur2}).json()
        print("   L02 incremental: in vouchers:", d["IGRA"] in [v["voucher_id"] for v in inc["vouchers"]], "removed_voucher_ids:", inc["removed_voucher_ids"])
        up("old lab uploads test_done done offline before the move", p2, [act("test_done", d["IGRA"], {})])
        show("old lab live verify", p2.call("POST", "/lab/vouchers/verify", json={"code": d["IGRA"]}))
        cur2b = p2.call("GET", "/lab/sync", params={"since": cur2}).json()["cursor"]
        time.sleep(3)
        show(f"coordinator moves it back {to} -> L02", coord.call("POST", f"/vouchers/{d['IGRA']}/change-lab", json={"lab_id": "L02", "reason": "QA move back"}), 120)
        inc = p2.call("GET", "/lab/sync", params={"since": cur2b}).json()
        print("   L02 incremental after move back: in vouchers:", d["IGRA"] in [v["voucher_id"] for v in inc["vouchers"]], "removed:", inc["removed_voucher_ids"])
        inc = p2.call("GET", "/lab/sync", params={"since": cur2}).json()
        print("   L02 incremental from the OLD cursor (covers both moves): in vouchers:", d["IGRA"] in [v["voucher_id"] for v in inc["vouchers"]], "removed:", inc["removed_voucher_ids"])
    else:
        print("   no other lab does IGRA for F01: change-lab not testable")
    show("coordinator tries to cancel a voucher already used", coord.call("POST", f"/vouchers/{vouchers('order')['CXR']}/cancel", json={"reason": "QA cancel used"}))
