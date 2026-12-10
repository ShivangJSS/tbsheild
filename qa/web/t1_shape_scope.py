"""B + D (read-only): shape of /web/data for the three accounts, and what each account can see."""
import json, sys
from common import *

T = {"str": str, "int": int, "bool": bool, "list": list, "dict": dict, "num": (int, float)}
SHAPE = {  # field: type ("?" suffix = may be null)
 "beneficiaries": {"id": "str", "name": "str", "age": "int", "sex": "str", "mobile": "str", "whatsapp": "str", "lang": "str", "type": "str", "index": "dict?", "relation": "str", "conditions": "list", "facility": "str", "enrolled": "str", "status": "str", "symptoms": "str", "nikshay": "str?"},
 "vouchers": {"id": "str", "ben": "str", "test": "str", "issued": "str", "validTill": "str", "status": "str", "lab": "str", "channel": "str", "used": "str?", "result": "str?", "resultDate": "str?", "resultId": "int?", "readingMm": "num?", "remarks": "str?", "files": "list", "corrected": "dict?"},
 "tpt": {"id": "int", "ben": "str", "regimen": "str", "start": "str", "doctor": "str", "status": "str", "missed": "list", "pendingToday": "bool", "doses": "list"},
 "consults": {"id": "str", "ben": "str", "reason": "str", "doctor": "str", "coordinator": "str", "status": "str", "slotMins": "int", "slots": "list", "when": "str", "meet": "str", "duration": "str", "summary": "str", "rx": "dict?", "timeline": "list"},
 "calls": {"id": "str", "ben": "str", "by": "str", "kind": "str", "reason": "str", "when": "str", "secs": "int", "outcome": "str", "recorded": "bool", "notes": "str", "followUp": "str?"},
 "templates": {"id": "str", "name": "str", "category": "str", "status": "str", "lang": "str", "body": "str", "buttons": "list"},
 "users": {"id": "int", "username": "str", "name": "str", "role": "str", "scope": "str", "mobile": "str", "org": "str", "status": "str", "last": "str"},
 "activity": {"at": "str", "user": "str", "role": "str", "app": "str", "ip": "str", "action": "str", "detail": "str", "ref": "str"},
 "facilities": {"id": "str", "name": "str", "type": "str", "district": "str", "doctor": "str", "coordinator": "str", "active": "bool"},
 "doctors": {"id": "str", "name": "str", "facility": "str", "active": "bool"},
 "labs": {"id": "str", "name": "str", "kind": "str", "district": "str", "phone": "str", "active": "bool", "tests": "list"},
 "tests": {"id": "str", "name": "str", "short": "str", "kind": "str", "color": "str", "results": "list"},
 "regimens": {"id": "str", "name": "str", "freq": "str", "duration": "str", "doses": "int", "step": "int", "complete": "str", "ltfu": "str"},
 "districts": {"id": "str", "name": "str", "state": "str"}, "states": {"id": "str", "name": "str"},
}
SETTINGS = ["voucherValidityDays", "escalateAfterMissed", "reminderTime", "recordConsults", "consultSlotMins", "meetAccount", "consultTimesAsked", "consultEscalateHours", "whatsappNumber", "displayName",
            "smsFallback", "oneTimeUse", "oneActivePerTest", "followUpAfterHours", "consultDoctorNudgeHours"]
out = {}
for user in ("qa.admin", "qa.coord", "qa.delhi"):
    w = Web(user); d = w.data(); out[user] = d
    bad = []
    for part, fields in SHAPE.items():
        for i, row in enumerate(d.get(part, [])):
            for f, t in fields.items():
                opt = t.endswith("?"); v = row.get(f, "<missing>")
                if v == "<missing>" or (v is None and not opt) or (v is not None and not isinstance(v, T[t.rstrip("?")])) or (isinstance(v, bool) and t.rstrip("?") in ("int", "num")):
                    bad.append(f"{part}[{row.get('id', i)}].{f}={v!r}")
    check(f"{user}: every DATA field the pages read has the expected type", not bad, f"{len(bad)} problems: {bad[:12]}")
    ids = {k: {x["id"] for x in d[k]} for k in ("beneficiaries", "facilities", "labs", "tests", "regimens", "districts", "states")}
    ref = []
    ref += [f"ben {b['id']} facility {b['facility']}" for b in d["beneficiaries"] if b["facility"] not in ids["facilities"]]
    ref += [f"voucher {v['id']} ben/test/lab" for v in d["vouchers"] if v["ben"] not in ids["beneficiaries"] or v["test"] not in ids["tests"] or v["lab"] not in ids["labs"]]
    ref += [f"tpt {t['id']} regimen {t['regimen']}" for t in d["tpt"] if t["regimen"] not in ids["regimens"] or t["ben"] not in ids["beneficiaries"] or not t["doses"]]
    ref += [f"consult {c['id']} empty timeline" for c in d["consults"] if not c["timeline"] or c["ben"] not in ids["beneficiaries"]]
    ref += [f"call {c['id']} ben" for c in d["calls"] if c["ben"] not in ids["beneficiaries"]]
    ref += [f"facility {f['id']} district" for f in d["facilities"] if f["district"] not in ids["districts"]]
    ref += [f"lab {l['id']} district/tests" for l in d["labs"] if l["district"] not in ids["districts"] or any(t not in ids["tests"] for t in l["tests"])]
    check(f"{user}: every reference the pages follow (facility, lab, test, regimen, ben) resolves", not ref, ref[:10])
    check(f"{user}: settings the pages read are all present", all(k in d["settings"] for k in SETTINGS), [k for k in SETTINGS if k not in d["settings"]])
    note(user, "counts", {k: len(v) for k, v in d.items() if isinstance(v, list)}, "regimens", sorted(ids["regimens"]), "me", {k: d["me"][k] for k in ("key", "scope", "facility")})
    if user == "qa.admin":
        note("settings", {k: d["settings"].get(k) for k in SETTINGS})
        note("tpt statuses", sorted({t["status"] for t in d["tpt"]}), "ben statuses", sorted({b["status"] for b in d["beneficiaries"]}), "voucher statuses", sorted({v["status"] for v in d["vouchers"]}))
        multi = [b for b in ids["beneficiaries"] if sum(t["ben"] == b for t in d["tpt"]) > 1]
        note("beneficiaries with more than one TPT course:", multi[:5])
        note("recorded calls:", sum(c["recorded"] for c in d["calls"]), "of", len(d["calls"]), "| tasks:", len(d["tasks"]), "kinds", sorted({t["kind"] for t in d["tasks"]}))
        note("consult rx sample keys:", next((sorted(c["rx"]) for c in d["consults"] if c["rx"]), None), "| timeline sample:", d["consults"][-1]["timeline"][:2] if d["consults"] else None)
        note("activity newest/oldest", d["activity"][0]["at"] if d["activity"] else None, d["activity"][-1]["at"] if d["activity"] else None, "today", d["today"])
        bad_tpl = [t["id"] for t in d["templates"] if not isinstance(t["buttons"], list)]
        note("templates with non-list buttons:", bad_tpl)

adm, tn, dl = out["qa.admin"], out["qa.coord"], out["qa.delhi"]
st = lambda d, fid: next(x["state"] for x in d["districts"] if x["id"] == next(f["district"] for f in d["facilities"] if f["id"] == fid))
for user, d, state in (("qa.coord", tn, "TN"), ("qa.delhi", dl, "DL")):
    check(f"{user}: scope is {state}", d["me"]["scope"] == state, d["me"])
    check(f"{user}: only own-state beneficiaries in /web/data", all(st(d, b["facility"]) == state for b in d["beneficiaries"]))
    bens = {b["id"] for b in d["beneficiaries"]}
    for part in ("vouchers", "tpt", "consults", "calls"):
        check(f"{user}: {part} only for own-state beneficiaries", all(x["ben"] in bens for x in d[part]))
    check(f"{user}: tasks only for own-state facilities or own", all((t["facility"] is None or st(d, t["facility"]) == state or t["mine"]) for t in d["tasks"]), [t for t in d["tasks"] if t["facility"] and st(d, t["facility"]) != state][:3])
    check(f"{user}: no users list and no activity log in /web/data", "users" not in d and "activity" not in d)
    other_docs = [x for x in d["doctors"] if st(d, x["facility"]) != state]
    check(f"{user}: master lists hold no other state's doctors (with mobile numbers)", not other_docs, f"{len(other_docs)} doctors of other states, e.g. {other_docs[0]['id']} mobile present={bool(other_docs[0].get('mobile'))}" if other_docs else "")
    other_fac = [f for f in d["facilities"] if st(d, f["facility"] if False else f["id"]) != state]
    check(f"{user}: master lists hold no other state's facilities (with coordinator names)", not other_fac, f"{len(other_fac)} facilities, coordinator e.g. {other_fac[0]['coordinator']!r}" if other_fac else "")
json.dump(out, open(str(JAR.parent / "qa_data.json"), "w"))
summary()
