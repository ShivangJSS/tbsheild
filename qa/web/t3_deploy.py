"""G (deployment) plus a few follow-ups. Read-only except one QA call record and one lab reminder (audit entry)."""
import hashlib, json, re
from common import *

anon = httpx.Client(timeout=30, follow_redirects=False)
WEBDIR = ROOT / "web"
pages = sorted(p.name for p in WEBDIR.glob("*.html"))
diff, ext, hdr = [], [], {}
for p in pages + ["assets/api.js", "assets/app.js", "assets/consult.js", "assets/calls.js", "assets/brand.js", "assets/tailwind.css"]:
    r = anon.get(f"{SITE}/{p}")
    local = (WEBDIR / p).read_bytes()
    if r.status_code != 200 or hashlib.sha256(r.content).hexdigest() != hashlib.sha256(local).hexdigest(): diff.append((p, r.status_code, len(r.content), len(local)))
    ext += [(p, u) for u in re.findall(r'''(?:src|href|action)\s*=\s*["'](https?:)?//[^"']+''', r.text)] + [(p, u) for u in re.findall(r'''(?:url\(|@import\s+|fetch\(|import\()["']?(https?://[^"')]+)''', r.text)]
    hdr[p] = {k: r.headers.get(k) for k in ("content-security-policy", "x-content-type-options", "x-frame-options", "referrer-policy", "strict-transport-security", "permissions-policy", "cache-control", "content-type", "server", "x-powered-by", "etag", "expires")}
check("deployed pages and scripts are byte-identical to web/ in the repository (so the static review applies to staging)", not diff, diff)
check("no page or script loads anything from another domain", not ext, ext[:5])
h = hdr["dashboard.html"]; note("page headers:", h)
check("pages: CSP, nosniff, frame DENY, referrer policy, HSTS present", all(h[k] for k in ("content-security-policy", "x-content-type-options", "x-frame-options", "referrer-policy", "strict-transport-security")))
check("pages: CSP does not allow inline script", "'unsafe-inline'" not in (h["content-security-policy"] or "").split("script-src")[-1].split(";")[0], (h["content-security-policy"] or "")[:200])
check("pages: HSTS includes subdomains (API sends it, pages do not?)", "includeSubDomains" in (h["strict-transport-security"] or ""), h["strict-transport-security"])
check("HTML is revalidated (no-cache)", "no-cache" in (h["cache-control"] or ""), h["cache-control"])
a = hdr["assets/app.js"]; note("script headers:", {k: a[k] for k in ("cache-control", "etag", "expires", "content-type")})
check("scripts carry a cache rule (they are linked as ?v=1, which never changes)", bool(a["cache-control"] or a["expires"]), a)
check("server software is not advertised on pages", not h["server"] or not re.search(r"\d", h["server"] or ""), (h["server"], h["x-powered-by"]))
r = anon.get(BASE + "/health"); ah = dict(r.headers); note("API headers:", {k: ah.get(k) for k in ("content-security-policy", "cache-control", "strict-transport-security", "x-frame-options", "x-content-type-options", "server", "cross-origin-resource-policy", "x-powered-by")})
check("API: no-store, CSP default-src none, nosniff, HSTS", "no-store" in ah.get("cache-control", "") and "default-src 'none'" in ah.get("content-security-policy", "") and ah.get("x-content-type-options") == "nosniff" and ah.get("strict-transport-security"))
check("API: duplicate security headers are not sent twice (proxy + app)", all(len(r.headers.get_list(k)) <= 1 for k in ("x-frame-options", "x-content-type-options", "strict-transport-security", "referrer-policy")), {k: r.headers.get_list(k) for k in ("x-frame-options", "strict-transport-security", "referrer-policy") if len(r.headers.get_list(k)) > 1})
r = anon.get(SITE.replace("https://", "http://") + "/login.html"); check("http:// redirects to https://", r.status_code in (301, 302, 307, 308) and r.headers.get("location", "").startswith("https://"), (r.status_code, r.headers.get("location")))
r = anon.options(BASE + "/beneficiaries", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}); check("CORS: a foreign origin is not allowed", "access-control-allow-origin" not in r.headers, dict(r.headers).get("access-control-allow-origin"))
probe = [".env", ".git/config", ".git/HEAD", ".htaccess", "backend/app/main.py", "backend/.env", "app/main.py", "main.py", "schema.sql", "db.sql", "backend/", "deploy/staging-access.local.md", "deploy/e2e_staging.py", "staging-access.local.md", "README.md", "docs/security.md",
         "assets/", "assets/logos/", "assets/vendor/", "api/docs", "api/openapi.json", "api/redoc", "api/v1/docs", "api/v1/openapi.json", "tbshield.db", "backend/tbshield.db", "requirements.txt", "package.json", "tailwind.config.js", "assets/api.js.map", ".DS_Store", "qa/web/common.py", "push_staging.sh", "error_log", "api/v1/../../.env", "uploads/", "api/v1/attachments/1", "prototype_data.json", "data.js", "assets/data.js", "web/", "index.html~", "login.html.bak"]
got = {p: anon.get(f"{SITE}/{p}").status_code for p in probe}
open_ = {p: s for p, s in got.items() if s == 200}
check("nothing private is served under /tbshield/ (.env, .git, .py, .sql, .md, backend, API docs, directory listings)", not open_, open_); note("probe statuses:", got)
r = anon.get(f"{SITE}/assets/logos/"); note("directory request ->", r.status_code, "listing" if "Index of" in r.text else "")
r = anon.get(f"{SITE}/"); check("site root opens the app (index.html)", r.status_code == 200, r.status_code)
r1, r2 = anon.get(f"{SITE}/assets/logos/reach.png"), anon.get(SITE.rsplit("/", 1)[0] + "/assets/logos/reach.png")
check("the logo path used in the e-prescription view (consult.js:375 '../assets/logos/reach.png') exists on staging", r2.status_code == 200, f"/tbshield/assets/logos/reach.png -> {r1.status_code}; ../assets/logos/reach.png (outside /tbshield/) -> {r2.status_code}")
r = anon.get(f"{SITE}/nope-{'x'*5}.html"); note("missing page ->", r.status_code, r.headers.get("content-type"), "body mentions server:", bool(re.search(r"Apache|nginx|LiteSpeed|PHP", r.text)))

# cookies: one extra sign-in is avoided; flags are read from the Set-Cookie of a refresh
w = Web("qa.coord"); r = w.c.post("/auth/refresh", json={}); w.save()
sc = r.headers.get_list("set-cookie"); flags = {c.split("=")[0]: [f.strip().split("=")[0].lower() + ("=" + f.split("=")[1] if f.strip().lower().startswith(("path", "samesite", "max-age")) else "") for f in c.split(";")[1:]] for c in sc}
note("cookie flags:", flags)
check("session cookies: HttpOnly + Secure + SameSite=strict + path limited to /tbshield", all("httponly" in flags[k] and "secure" in flags[k] and "samesite=strict" in [x.lower() for x in flags[k]] and any(x.lower().startswith("path=/tbshield") for x in flags[k]) for k in ("tbs_access", "tbs_refresh")), flags)
check("CSRF cookie is readable by the page (not HttpOnly) but Secure + SameSite=strict", "httponly" not in flags["tbs_csrf"] and "secure" in flags["tbs_csrf"], flags.get("tbs_csrf"))
r = w.call("GET", "/web/data?parts=beneficiaries"); check("data replies are not cacheable", "no-store" in r.headers.get("cache-control", ""), r.headers.get("cache-control"))
ids = json.load(open(str(JAR.parent / "qa_ids.json")))
r = w.call("POST", "/calls", json={"beneficiary_id": ids["hr"], "reason": "Follow-up", "outcome": "No answer", "duration_secs": 0, "notes": "QA: latest call, no follow-up", "follow_up_on": None}); note("superseding QA call ->", r.status_code)
d = w.data("beneficiaries,vouchers,calls")
pend = next((v for v in d["vouchers"] if v["status"].startswith("Test done") and v["resultId"]), None)
if pend:
    r = w.call("POST", f"/results/{pend['resultId']}/remind-lab", json={}); check("POST /results/{id}/remind-lab works (results.html never calls it; its 'Remind lab' button only shows a toast)", r.status_code == 200 and r.json().get("reminded"), r.text[:100])
done = next((v for v in d["vouchers"] if v["result"] and v["resultId"]), None)
if done:
    r = w.call("GET", f"/results/{done['resultId']}/report.pdf"); check("report PDF for a result (viewReport link)", r.status_code == 200 and r.content.startswith(b"%PDF"), r.status_code)
    f = next((f for v in d["vouchers"] for f in v["files"]), None)
    if f: r = w.call("GET", f"/attachments/{f['id']}"); check("attachment opens with its own type, nosniff, not cacheable", r.status_code == 200 and r.headers["content-type"].startswith(f["mime"]) and "no-store" in r.headers.get("cache-control", ""), (r.status_code, r.headers.get("content-type"), r.headers.get("cache-control"), r.headers.get("content-disposition")))
r = w.raw("POST", "/beneficiaries", content=b"{not json"); check("broken JSON -> 422", r.status_code == 422, r.status_code)
r = w.raw("POST", "/calls", content=b"x" * (300 * 1024)); check("body over 256 KB -> 413", r.status_code == 413, r.status_code)
m = w.call("GET", f"/messages?beneficiary={ids['ben']}&size=50").json()
note("messages queued for the QA beneficiary:", [(x["template_id"], x["channel"], x["delivery_status"]) for x in m["items"]][:12])
check("every message is still 'Queued' (nothing is sent), while beneficiary.html 'WhatsApp log' prints '✓✓ Read' for the same messages", all(x["delivery_status"] == "Queued" for x in m["items"]), "")
summary()
