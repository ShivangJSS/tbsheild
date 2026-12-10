"""5. Two phones of the same lab (qa.lab1, qa.lab1b) acting on one voucher at the same moment. A handful of requests, not a load test."""
import collections
import sys
import threading
import uuid

from common import Phone, Web, act
from t03_sync_upload import vouchers

coord, p1, p1b = Web.get("coord"), Phone.get("lab1"), Phone.get("lab1b")
p1.call("GET", "/lab/pending"); p1b.call("GET", "/lab/pending")          # connections open before the race


def together(*jobs):
    gate, out = threading.Barrier(len(jobs)), [None] * len(jobs)

    def run(i, job):
        gate.wait()
        try:
            out[i] = job()
        except Exception as e:            # noqa: BLE001
            out[i] = e
    ts = [threading.Thread(target=run, args=(i, j)) for i, j in enumerate(jobs)]
    [t.start() for t in ts]; [t.join() for t in ts]
    return out


def brief(r):
    if isinstance(r, Exception): return f"EXC {type(r).__name__}"
    try:
        j = r.json()
    except Exception:                     # noqa: BLE001
        return f"{r.status_code} {r.text[:80]}"
    if isinstance(j, dict) and "results" in j:
        return f"{r.status_code} " + ",".join(f"{x['outcome']}/{x.get('code') or x.get('first_outcome')}" for x in j["results"])
    if r.status_code >= 400: return f"{r.status_code} {j.get('code')}: {j.get('detail', '')[:70]}"
    res = j.get("result") or {}
    return f"{r.status_code} voucher={j.get('status')} result={res.get('status')} opt={res.get('option_id')}"


def state(v, ben):
    one = coord.call("GET", f"/vouchers/{v}").json()
    rs = coord.call("GET", "/results?size=200").json()["items"]
    mine = [x for x in rs if x["voucher_id"] == v]
    msgs = coord.call("GET", f"/messages?beneficiary={ben}&size=200").json()["items"]
    kinds = collections.Counter(m["template_id"] for m in msgs if m["ref_id"] == v)
    tasks = coord.call("GET", f"/tasks?size=200").json()["items"]
    tk = [t for t in tasks if t.get("ref_id") == v or t.get("beneficiary_id") == ben]
    full = coord.call("GET", f"/results/{mine[0]['result_id']}").json() if mine else {}
    print(f"      => voucher={one.get('status')} result rows={len(mine)} {[(x['status'], x['result']) for x in mine]} corrections={len(full.get('corrections', []))} messages={dict(kinds)} tasks={len(tk)}")


which = (sys.argv[1] if len(sys.argv) > 1 else "all") if __name__ == "__main__" else "none"   # importing this file runs nothing
N = 3

if which in ("all", "done"):
    for i in range(N):
        a = vouchers(f"racea{chr(97 + i)}")
        V = a["CXR"]
        out = together(lambda: p1.call("POST", f"/lab/vouchers/{V}/test-done", json={"client_uuid": str(uuid.uuid4())}), lambda: p1b.call("POST", f"/lab/vouchers/{V}/test-done", json={"client_uuid": str(uuid.uuid4())}))
        print(f"R1 live test-done x2 on {V}: ", [brief(r) for r in out]); state(V, a["ben"])
        # R3: the result is Pending; both phones submit a different report
        out = together(lambda: p1.sync([act("submit_result", V, {"option_id": 1, "remarks": "phone A"})]), lambda: p1b.sync([act("submit_result", V, {"option_id": 2, "remarks": "phone B"})]))
        print(f"R3 submit_result x2 (different outcomes) on pending {V}: ", [brief(r) for r in out]); state(V, a["ben"])
        out = together(lambda: p1.sync([act("correct_result", V, {"option_id": 3, "reason": "A fix"})]), lambda: p1b.sync([act("correct_result", V, {"option_id": 3, "reason": "B fix"})]))
        print(f"R5 correct_result x2 (same new outcome) on {V}: ", [brief(r) for r in out]); state(V, a["ben"])

if which in ("all", "submit"):
    for i in range(N):
        a = vouchers(f"raceb{chr(97 + i)}")
        V = a["CXR"]
        out = together(lambda: p1.sync([act("submit_result", V, {"option_id": 1, "remarks": "phone A"})]), lambda: p1b.sync([act("submit_result", V, {"option_id": 2, "remarks": "phone B"})]))
        print(f"R2 sync submit_result x2 on unused {V}: ", [brief(r) for r in out]); state(V, a["ben"])

if which in ("all", "retry"):
    a = vouchers("racec")
    V = a["CXR"]
    batch = [act("test_done", V, {}), act("submit_result", V, {"option_id": 1})]
    batch[1]["payload"]["result_uuid"] = batch[0]["client_uuid"]
    out = together(lambda: p1.sync(batch), lambda: p1.raw("POST", "/lab/sync", json={"actions": batch}), lambda: p1.raw("POST", "/lab/sync", json={"actions": batch}))
    print(f"R4 the SAME batch sent 3 times at once by one phone ({V}): ", [brief(r) for r in out]); state(V, a["ben"])
    out = [p1.sync(batch)]
    print("   and once more afterwards:", [brief(r) for r in out])

if which in ("all", "cancel"):
    for i in range(2):
        a = vouchers(f"raced{chr(97 + i)}")
        V = a["CXR"]
        out = together(lambda: coord.call("POST", f"/vouchers/{V}/cancel", json={"reason": "QA race cancel"}), lambda: p1.sync([act("submit_result", V, {"option_id": 1})]))
        print(f"R6 coordinator cancel vs phone submit_result on {V}: ", [brief(r) for r in out]); state(V, a["ben"])
        I = a["IGRA"]
        p2 = Phone.get("lab2")
        p2.call("GET", "/lab/pending")
        out = together(lambda: coord.call("POST", f"/vouchers/{I}/change-lab", json={"lab_id": "L10", "reason": "QA race move"}), lambda: p2.sync([act("submit_result", I, {"option_id": 4})]))
        print(f"R7 coordinator change-lab vs phone submit_result on {I}: ", [brief(r) for r in out])
        one = coord.call("GET", f"/vouchers/{I}").json()
        rs = [x for x in coord.call("GET", "/results?size=200").json()["items"] if x["voucher_id"] == I]
        print(f"      => voucher status={one.get('status')} voucher lab={one.get('lab_id') or one.get('lab')} results={[(x['status'], x['result'], x['lab']['lab_id']) for x in rs]}")
