"""6. Attachments."""
import sys
import uuid

from common import Phone, Web, act, show
from t03_sync_upload import up, vouchers
from t05_races import together  # noqa: F401  (guarded: importing runs nothing, see bottom of that file)

coord, p1, p2 = Web.get("coord"), Phone.get("lab1"), Phone.get("lab2")
JPG = b"\xff\xd8\xff\xe0" + b"qa-comm" * 300
PNG = b"\x89PNG\r\n\x1a\n" + b"qa-comm" * 300
PDF = b"%PDF-1.4\n" + b"qa-comm" * 300


def rid_of(phone, voucher):
    return {x["voucher_id"]: x for x in phone.call("GET", "/lab/history").json()}[voucher]["result"]["result_id"]


def post(phone, rid, kind, name, data, cu="new", ctype="image/jpeg", **more):
    form = {} if kind is None else {"kind": kind}
    if cu == "new": cu = str(uuid.uuid4())
    if cu: form["client_uuid"] = cu
    return phone.call("POST", f"/lab/results/{rid}/attachments", data=form, files={"file": (name, data, ctype)}, **more)



def main():
    t = vouchers("text")
    rid = rid_of(p1, t["CXR"])
    a = vouchers("attach")
    if not any(x["voucher_id"] == a["IGRA"] for x in p2.call("GET", "/lab/history").json()):
        up("setup: L02 IGRA result (complete), TST pending, L01 CXR pending", p2, [act("submit_result", a["IGRA"], {"option_id": 5}), act("test_done", a["TST"], {})])
        up("setup", p1, [act("test_done", a["CXR"], {})])
    rid2, rid_pending = rid_of(p2, a["IGRA"]), rid_of(p1, a["CXR"])
    print("L01 result", rid, "L01 pending result", rid_pending, "L02 result", rid2)

    ok = show("valid JPG as X-ray image", post(p1, rid, "X-ray image", "xray.jpg", JPG))
    show("valid PNG as X-ray image", post(p1, rid, "X-ray image", "xray.png", PNG, ctype="image/png"), 120)
    show("valid PDF as Report PDF", post(p1, rid, "Report PDF", "r.pdf", PDF, ctype="application/pdf"), 120)
    show("PDF bytes sent as X-ray image", post(p1, rid, "X-ray image", "xray.jpg", PDF))
    show("JPG bytes sent as Report PDF", post(p1, rid, "Report PDF", "r.pdf", JPG, ctype="application/pdf"))
    show("EXE bytes named .jpg", post(p1, rid, "X-ray image", "x.jpg", b"MZ\x90\x00" + b"0" * 500))
    show("kind unknown", post(p1, rid, "Selfie", "x.jpg", JPG))
    show("kind missing", post(p1, rid, None, "x.jpg", JPG))
    show("0-byte file", post(p1, rid, "X-ray image", "empty.jpg", b""))
    show("3-byte file (magic only)", post(p1, rid, "X-ray image", "tiny.jpg", b"\xff\xd8\xff"), 200)
    show("client_uuid not a UUID", post(p1, rid, "X-ray image", "x.jpg", JPG, cu="abc"))
    show("file field is plain text, not a file", p1.call("POST", f"/lab/results/{rid}/attachments", data={"kind": "X-ray image", "file": "hello"}))
    show("JSON body instead of multipart", p1.call("POST", f"/lab/results/{rid}/attachments", json={"kind": "X-ray image"}))
    show("broken multipart", p1.call("POST", f"/lab/results/{rid}/attachments", content=b"--x\r\nContent-Disposition: form-data; name=\"kind\"\r\n\r\nX-ray image\r\n--x", headers={"Content-Type": "multipart/form-data; boundary=x"}))
    show("multipart with no boundary", p1.call("POST", f"/lab/results/{rid}/attachments", content=b"abc", headers={"Content-Type": "multipart/form-data"}))
    show("another lab's result (L02) from qa.lab1", post(p1, rid2, "X-ray image", "x.jpg", JPG))
    show("result that does not exist", post(p1, 99999999, "X-ray image", "x.jpg", JPG))
    show("result id not a number", post(p1, "abc", "X-ray image", "x.jpg", JPG))
    show("result id negative / huge", post(p1, -1, "X-ray image", "x.jpg", JPG), 120)
    show("result id 10**30", post(p1, 10 ** 30, "X-ray image", "x.jpg", JPG), 200)
    show("attachment on a PENDING result (no report yet)", post(p1, rid_pending, "X-ray image", "x.jpg", JPG), 120)
    show("X-ray image attached to an IGRA (blood test) result", post(p2, rid2, "X-ray image", "x.jpg", JPG), 120)

    cu = str(uuid.uuid4())
    first = show("client_uuid first time", post(p1, rid, "X-ray image", "a.jpg", JPG + b"1", cu=cu), 200)
    show("same client_uuid again, same file", post(p1, rid, "X-ray image", "a.jpg", JPG + b"1", cu=cu))
    show("same client_uuid, DIFFERENT file and kind", post(p1, rid, "Report PDF", "b.pdf", PDF, cu=cu, ctype="application/pdf"))
    show("same client_uuid, garbage file (never validated)", post(p1, rid, "X-ray image", "b.exe", b"MZ", cu=cu))
    show("lab2 sends lab1's client_uuid on ITS OWN result", post(p2, rid2, "X-ray image", "a.jpg", JPG, cu=cu))
    show("lab2 sends lab1's client_uuid on lab1's result", post(p2, rid, "X-ray image", "a.jpg", JPG, cu=cu))
    n1 = show("no client_uuid, first", post(p1, rid, "X-ray image", "n.jpg", JPG + b"n", cu=None), 80)
    n2 = show("no client_uuid, identical retry (stored twice?)", post(p1, rid, "X-ray image", "n.jpg", JPG + b"n", cu=None), 80)

    trav = show("filename ../../../../etc/passwd", post(p1, rid, "X-ray image", "../../../../etc/passwd", JPG + b"t"), 200)
    show("filename with NUL, CRLF and quotes", post(p1, rid, "X-ray image", 'a"\r\nX-Evil: 1\r\n\x00.jpg', JPG + b"u"), 200)
    show("filename 5000 chars", post(p1, rid, "X-ray image", "f" * 5000 + ".jpg", JPG + b"v"), 200)
    html = show("JPG magic followed by HTML/script", post(p1, rid, "X-ray image", "x.html", b"\xff\xd8\xff<html><script>alert(1)</script>", ctype="text/html"), 200)

    r2 = [post(p1, rid, "X-ray image", "race.jpg", JPG + b"r", cu=(c := str(uuid.uuid4()))) for _ in range(0)]
    c = str(uuid.uuid4())
    out = together(lambda: post(p1, rid, "X-ray image", "race.jpg", JPG + b"r", cu=c), lambda: p1.raw("POST", f"/lab/results/{rid}/attachments", data={"kind": "X-ray image", "client_uuid": c}, files={"file": ("race.jpg", JPG + b"r", "image/jpeg")}))
    print("same client_uuid uploaded twice at the same moment ->", [f"{r.status_code} {r.text[:150]}" for r in out])

    if "big" in sys.argv:
        big = b"\xff\xd8\xff\xe0" + b"\0" * (10 * 1024 * 1024 - 3)           # 10 MB + 1 byte
        try:
            r = post(p1, rid, "X-ray image", "big.jpg", big)
            print("file of 10 MB + 1 byte ->", r.status_code, r.headers.get("content-type"), r.text[:300])
        except Exception as e:                # noqa: BLE001
            print("file of 10 MB + 1 byte -> client error", type(e).__name__, str(e)[:200])

    # --- what the coordinator sees
    j = coord.call("GET", f"/results/{rid}").json()
    print("attachments on the result in the MIS:", len(j["attachments"]), [(x["attachment_id"], x["kind"], x["mime_type"], x["size_bytes"]) for x in j["attachments"]][-6:])
    for label, r in (("first", ok), ("traversal", trav), ("html-in-jpg", html)):
        if r.status_code == 201:
            g = coord.call("GET", f"/attachments/{r.json()['attachment_id']}")
            print(f"   MIS download {label}: {g.status_code} type={g.headers.get('content-type')} disp={g.headers.get('content-disposition')} nosniff={g.headers.get('x-content-type-options')} csp={g.headers.get('content-security-policy')} bytes={len(g.content)}")
    aid = ok.json()["attachment_id"]
    show("lab token GET /attachments/{id} (unsigned)", p1.call("GET", f"/attachments/{aid}", signed=False))
    show("lab token GET /attachments/{id} (signed)", p1.call("GET", f"/attachments/{aid}"))
    show("Delhi-less check: attachment id that does not exist", coord.call("GET", "/attachments/99999999"))


if __name__ == "__main__":      # importing this file runs nothing
    main()
