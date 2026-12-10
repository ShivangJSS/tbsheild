"""3. Sync upload (POST /lab/sync): order, duplicates, malformed payloads, dates, readings, text content."""
import datetime as dt
import json
import sys
import uuid

from common import Phone, Web, act, kv, new_beneficiary, show

coord, p1, p2 = Web.get("coord"), Phone.get("lab1"), Phone.get("lab2")
ITEMS = [{"test_id": "CXR", "lab_id": "L01"}, {"test_id": "IGRA", "lab_id": "L02"}, {"test_id": "TST", "lab_id": "L02"}]
today = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
iso = lambda d: (today + dt.timedelta(days=d)).isoformat()


def vouchers(tag):
    """One beneficiary with a CXR (L01), IGRA (L02) and TST (L02) voucher; remembered so a re-run does not create more."""
    got = kv("v_" + tag)
    if not got:
        ben, vs = new_beneficiary(coord, tag, ITEMS)
        got = {"ben": ben, **{v["test_id"]: v["voucher_id"] for v in vs}, "qr": {v["test_id"]: v["qr_payload"] for v in vs}}
        kv("v_" + tag, got)
    return got


def up(label, phone, actions, raw_body=None):
    r = phone.call("POST", "/lab/sync", content=raw_body, headers={"Content-Type": "application/json"}) if raw_body is not None else phone.sync(actions)
    if r.status_code != 200:
        print(f"{label:<58} -> HTTP {r.status_code} {r.text[:300]}")
        return r
    j = r.json()
    print(f"{label:<58} -> 200 applied={j['applied']} rejected={j['rejected']} dup={j['duplicates']}")
    for x in j["results"][:6]:
        v = x.get("voucher")
        res = (v or {}).get("result") or {}
        print(f"      {x['outcome']:<9} code={x.get('code')} first={x.get('first_outcome')} msg={(x.get('message') or '')[:90]!r} | voucher={'-' if not v else v['status']} result={res.get('status')} opt={res.get('option_id')} mm={res.get('reading_mm')} done={res.get('test_done_on')} rep={res.get('reported_on')} keys={sorted(x.keys())}")
    return r


which = (sys.argv[1] if len(sys.argv) > 1 else "all") if __name__ == "__main__" else "none"   # importing this file runs nothing

if which in ("all", "order"):
    a = vouchers("order")
    print("== A. out of order / duplicates", a["CXR"])
    u_sub, u_done = str(uuid.uuid4()), str(uuid.uuid4())
    up("correct_result before anything exists", p1, [act("correct_result", a["CXR"], {"option_id": 2, "reason": "early"})])
    up("submit_result BEFORE test_done, then test_done", p1, [act("submit_result", a["CXR"], {"option_id": 1, "remarks": "first"}, cu=u_sub), act("test_done", a["CXR"], {}, cu=u_done)])
    up("same client_uuid, DIFFERENT content (option 2, other remarks)", p1, [act("submit_result", a["CXR"], {"option_id": 2, "remarks": "changed content"}, cu=u_sub)])
    up("same client_uuid reused for a different action+voucher", p1, [act("set_test", "CXR", {"doing_now": True}, cu=u_sub)])
    up("lab2 re-sends lab1's client_uuid (receipt of another lab)", p2, [act("test_done", a["IGRA"], {}, cu=u_sub)])
    up("second submit_result with a new uuid", p1, [act("submit_result", a["CXR"], {"option_id": 2})])
    up("same client_uuid twice inside ONE batch", p2, [act("test_done", a["TST"], {}, cu=(d := str(uuid.uuid4()))), act("test_done", a["TST"], {}, cu=d)])
    # a rejected action re-sent (the phone lost the first reply): what does the phone get back?
    r_cu = str(uuid.uuid4())
    up("rejected action, first time", p1, [act("test_done", a["CXR"], {}, cu=r_cu)])
    up("the same rejected action re-sent", p1, [act("test_done", a["CXR"], {}, cu=r_cu)])

if which in ("all", "malformed"):
    b = vouchers("malformed")
    print("== B. malformed payloads (voucher should stay Issued)", b["CXR"])
    V = b["CXR"]
    cases = {
        "payload missing option_id": act("submit_result", V, {}),
        "option_id unknown (99999)": act("submit_result", V, {"option_id": 99999}),
        "option_id of another test (IGRA 4 on CXR)": act("submit_result", V, {"option_id": 4}),
        "option_id as string '1x'": act("submit_result", V, {"option_id": "1x"}),
        "option_id null": act("submit_result", V, {"option_id": None}),
        "option_id list": act("submit_result", V, {"option_id": [1]}),
        "option_id huge 10**40": act("submit_result", V, {"option_id": 10 ** 40}),
        "option_id negative": act("submit_result", V, {"option_id": -1}),
        "reading_mm 'abc' on CXR": act("submit_result", V, {"option_id": 1, "reading_mm": "abc"}),
        "reading_mm NaN string": act("submit_result", V, {"option_id": 1, "reading_mm": "NaN"}),
        "reading_mm Infinity string": act("submit_result", V, {"option_id": 1, "reading_mm": "Infinity"}),
        "reading_mm -1": act("submit_result", V, {"option_id": 1, "reading_mm": -1}),
        "reading_mm 1e30": act("submit_result", V, {"option_id": 1, "reading_mm": 1e30}),
        "reading_mm object": act("submit_result", V, {"option_id": 1, "reading_mm": {"a": 1}}),
        "reported_on not a date": act("submit_result", V, {"option_id": 1, "reported_on": "tomorrow"}),
        "reported_on number": act("submit_result", V, {"option_id": 1, "reported_on": 20261124}),
        "reported_on future": act("submit_result", V, {"option_id": 1, "reported_on": iso(1)}),
        "test_done_on future": act("test_done", V, {"test_done_on": iso(1)}),
        "test_done_on before issue (yesterday)": act("test_done", V, {"test_done_on": iso(-1)}),
        "test_done_on year 0001": act("test_done", V, {"test_done_on": "0001-01-01"}),
        "test_done_on datetime string": act("test_done", V, {"test_done_on": iso(0) + "T10:00:00"}),
        "test_done_on list": act("test_done", V, {"test_done_on": [2026, 11, 24]}),
        "unknown voucher": act("test_done", "VCH-99-9999", {}),
        "ref_id empty": act("test_done", "", {}),
        "ref_id SQL-looking": act("test_done", "x' OR '1'='1", {}),
        "voucher of another lab: test_done": act("test_done", b["IGRA"], {}),
        "voucher of another lab: submit_result": act("submit_result", b["IGRA"], {"option_id": 4}),
        "voucher of another lab: correct_result": act("correct_result", b["IGRA"], {"option_id": 4, "reason": "x"}),
        "set_test for a test this lab does not have": act("set_test", "IGRA", {"doing_now": False}),
        "set_test missing doing_now": act("set_test", "CXR", {}),
    }
    for label, a_ in cases.items():
        up(label, p1, [a_])
    print("-- whole-request problems")
    up("remarks as a number (not text)", p1, [act("submit_result", V, {"option_id": 1, "remarks": 12345})])
    up("remarks as an object", p1, [act("submit_result", V, {"option_id": 1, "remarks": {"a": 1}})])
    up("good action + remarks-object action in ONE batch", p1, [act("set_test", "CXR", {"doing_now": True}), act("submit_result", V, {"option_id": 1, "remarks": ["x"]})])
    up("payload null", p1, None, raw_body=json.dumps({"actions": [{"client_uuid": str(uuid.uuid4()), "action": "test_done", "ref_id": V, "payload": None}]}).encode())
    up("payload a list", p1, None, raw_body=json.dumps({"actions": [{"client_uuid": str(uuid.uuid4()), "action": "test_done", "ref_id": V, "payload": [1]}]}).encode())
    up("unknown action name", p1, [act("delete_everything", V, {})])
    up("client_uuid not a UUID", p1, [act("test_done", V, {}, cu="1234")])
    up("ref_id 41 chars", p1, [act("test_done", "V" * 41, {})])
    up("client_time nonsense", p1, [act("test_done", "VCH-99-9999", {}, client_time="not a time")])
    up("client_time year 9999 +14:00", p1, [act("test_done", "VCH-99-9999", {}, client_time="9999-12-31T23:59:59+14:00")])
    up("actions missing", p1, None, raw_body=b"{}")
    up("actions not a list", p1, None, raw_body=b'{"actions": "x"}')
    up("body not JSON", p1, None, raw_body=b"{actions: [")
    up("body is JSON null", p1, None, raw_body=b"null")
    up("empty actions list", p1, [])
    up("deeply nested payload (2000 levels)", p1, None, raw_body=('{"actions":[{"client_uuid":"%s","action":"test_done","ref_id":"VCH-99-9999","payload":{"a":' % uuid.uuid4() + "[" * 2000 + "]" * 2000 + "}}]}").encode())
    r = p1.call("POST", "/lab/sync", content=b'{"actions": []}', headers={"Content-Type": "text/plain"})
    print("content-type text/plain ->", r.status_code, r.text[:160])
    st = coord.call("GET", f"/vouchers/{V}").json()
    print("voucher after all the malformed actions:", st.get("status"))
    print("-- batch size")
    up("200 actions (unknown voucher each)", p1, [act("test_done", "VCH-99-9999", {}) for _ in range(200)])
    up("201 actions", p1, [act("test_done", "VCH-99-9999", {}) for _ in range(201)])
    print("-- set_test truthiness (expect a refusal or 'off'; then put it back on)")
    up("set_test doing_now = 'false' (string)", p1, [act("set_test", "CXR", {"doing_now": "false"})])
    print("   CXR doing_now on server now:", [x for x in p1.call("GET", "/lab/sync?since=2099-01-01T00:00:00").json()["lab_tests"]])
    up("set_test doing_now = True (restore)", p1, [act("set_test", "CXR", {"doing_now": True})])
    print("   CXR doing_now on server now:", [x for x in p1.call("GET", "/lab/sync?since=2099-01-01T00:00:00").json()["lab_tests"]])

if which in ("all", "dates"):
    c = vouchers("dates")
    print("== C. correct on pending, dates, TST readings", c)
    up("test_done today", p1, [act("test_done", c["CXR"], {"test_done_on": iso(0)})])
    up("correct_result on a PENDING result", p1, [act("correct_result", c["CXR"], {"option_id": 2, "reason": "too early"})])
    up("submit: reported_on before test date", p1, [act("submit_result", c["CXR"], {"option_id": 1, "reported_on": iso(-1)})])
    up("submit: reported_on future", p1, [act("submit_result", c["CXR"], {"option_id": 1, "reported_on": iso(2)})])
    up("submit: option float 1.9 + reading on an X-ray", p1, [act("submit_result", c["CXR"], {"option_id": 1.9, "reading_mm": 55})])
    up("correct: empty reason", p1, [act("correct_result", c["CXR"], {"option_id": 2, "reason": "   "})])
    up("correct: no reason key", p1, [act("correct_result", c["CXR"], {"option_id": 2})])
    up("correct: same values (no change)", p1, [act("correct_result", c["CXR"], {"option_id": 1, "reason": "same"})])
    up("correct: reason 5000 chars", p1, [act("correct_result", c["CXR"], {"option_id": 2, "reason": "R" * 5000})])
    up("correct: reason is a number", p1, [act("correct_result", c["CXR"], {"option_id": 3, "reason": 0})])
    up("correct: remarks a number", p1, [act("correct_result", c["CXR"], {"option_id": 1, "reason": "x", "remarks": 5})])
    T = c["TST"]
    up("TST submit without a reading", p2, [act("submit_result", T, {"option_id": 7})])
    up("TST reading '12' (string)", p2, [act("submit_result", T, {"option_id": 7, "reading_mm": "abc"}), act("submit_result", T, {"option_id": 7, "reading_mm": -3}), act("submit_result", T, {"option_id": 7, "reading_mm": 99.5}), act("submit_result", T, {"option_id": 7, "reading_mm": 1e308})])
    up("TST Positive (>=10 mm) with reading 2.26 mm as string", p2, [act("submit_result", T, {"option_id": 7, "reading_mm": "2.26"})])
    up("TST correct to 'Not read' keeping no reading, then precision 12.3456789", p2, [act("correct_result", T, {"option_id": 8, "reason": "precision", "reading_mm": 12.3456789})])
    up("TST correct reading True (boolean)", p2, [act("correct_result", T, {"option_id": 8, "reason": "bool", "reading_mm": True})])
    print("-- backdating: IGRA test_done_on = today-0 on live endpoint with past/future dates")
    I = c["IGRA"]
    show("live test-done future date", p2.call("POST", f"/lab/vouchers/{I}/test-done", json={"test_done_on": iso(3)}))
    show("live test-done 1999-01-01", p2.call("POST", f"/lab/vouchers/{I}/test-done", json={"test_done_on": "1999-01-01"}))
    show("live result reading 100", p2.call("POST", f"/lab/vouchers/{T}/result", json={"option_id": 7, "reading_mm": 100}))
    show("live result remarks 301 chars", p2.call("POST", f"/lab/vouchers/{I}/result", json={"option_id": 4, "remarks": "x" * 301}))
    show("live result option of another test", p2.call("POST", f"/lab/vouchers/{I}/result", json={"option_id": 1}))
    show("live result reading on IGRA (not a skin test)", p2.call("POST", f"/lab/vouchers/{I}/result", json={"option_id": 4, "reading_mm": 42}), 400)
