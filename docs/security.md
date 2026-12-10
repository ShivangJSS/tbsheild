# TB Shield API – security status

As of 24 Nov 2026, local build. "Tested" means an automated test in `backend/tests/` proves it.

## What was checked, and the result

| Check | Tool | Result |
|---|---|---|
| Automated tests | pytest | 76 passing, including the security tests (`test_security.py`) and the sign-in and lab signing tests |
| Phone ↔ server tests | `backend/scripts/app_live_test.sh` | 56 passing: the app's data layer against a running API (sign-in, signing, offline queue, lost replies, token renewal, attachments, shared phone) |
| Independent testing | 4 testing agents (data layer, communication, web MIS, Android emulator) | Defects found were fixed; see the handover note |
| Static code scan | Bandit 1.8 | 0 findings in 3,200 lines (1 low finding fixed) |
| Known vulnerabilities in packages | pip-audit | 0 after upgrading FastAPI/Starlette (8 found before the upgrade) |
| Fuzz test of the MIS endpoints | Schemathesis 4.34 | 2 runs, 5,230 and 7,957 generated requests, 0 server errors (11 found and fixed first) |

### Not done yet

| Item | Why | When |
|---|---|---|
| OWASP ZAP scan | Not run yet; staging is now available over HTTPS | Before production |
| Fuzzing the `/lab` endpoints | The fuzz tool cannot sign requests as a registered phone; these endpoints are covered by hand-written and phone-to-server tests only | Before production |
| Independent penetration test | Should be done by someone other than the builder | Before production |
| Certificate pinning | Not implemented in the app (the phone database is encrypted with SQLCipher and keys are in the platform's secure storage) | Before production |
| HTTPS, HSTS at the server | In place on staging (Apache in front; the API adds HSTS outside local) | Done for staging |

## Controls in place

| Area | Control | Tested |
|---|---|---|
| Passwords | Argon2id; at least 10 characters with a letter and a number; not the username; common patterns refused | Yes |
| Sign-in | Same answer for unknown user and wrong password; lock for 15 minutes after 5 wrong attempts; 10 attempts a minute per address | Yes |
| First sign-in | Password change forced; nothing else works until done | Yes |
| Sessions | Access token 15 minutes; refresh token rotates; reuse of an old one ends the session (the token just replaced is accepted once more for 60 seconds, for lost replies); switching a user off ends their sessions | Yes |
| Web MIS tokens | Only in HttpOnly, SameSite=Strict cookies (Secure outside local); CSRF header needed to change data | Yes |
| Web MIS session end | Browser-session cookies (closing the browser signs out); opening the sign-in page ends any earlier session; pages are sent `no-store` and a page restored by Back/Forward is reloaded, so the dashboard cannot be reopened without the password; sign-out works with the refresh cookie alone | Yes |
| Forgotten password | `POST /auth/forgot-password` (username + mobile on the account, 5 per 10 minutes per address) makes one "Password reset" task for a Super Admin; the reply is the same whether or not the details match. No e-mail/SMS is sent until a provider is connected | Yes |
| Other websites | CORS allows only the MIS origin | Yes |
| Roles | Super Admin, Program User, Lab User checked on the server for every request | Yes |
| Scope | Program User limited to their state; Lab User to their lab; out-of-scope records answer "not found" | Yes |
| Lab app | Ed25519 signature on every `/lab` request (method, path, time, nonce, body); 5-minute window; each nonce once; phone can be blocked; registration only within 10 minutes of a password sign-in and a registered key is never replaced; one identity per user on a shared phone | Yes |
| Wrong application | Lab tokens never open MIS data; MIS users cannot sign in to the lab app | Yes |
| Input | Every field validated (types, lengths, patterns); queries are parameterised; search text is never SQL | Yes |
| Uploads | Type judged by content; 10 MB limit; stored under server-made names outside the web root; downloads are scope-checked | Yes |
| Request size | 256 KB for JSON; larger only for uploads, import and sync; requests without a length refused | Yes |
| Rate limits | Per address, by endpoint group; 429 with Retry-After | Yes |
| Errors | RFC 9457 format; database refusals and unexpected errors never show internals | Yes |
| Response headers | nosniff, frame deny, no-referrer, no-store, CSP `default-src 'none'`, Permissions-Policy; HSTS outside local | Yes |
| Start-up | Service refuses to start with a weak secret, placeholder password, or unsafe production settings | Yes |
| Audit | Sign-ins, failures, changes, exports and file views written to `activity_log` | Partly (key events) |
| Secrets | In `backend/.env`, not in Git; passwords and refresh tokens stored only as hashes | By review |
| Home visit details | A lab gets the address and full mobile number only for its own home visits: until the test is done or the voucher ends, and for skin tests until the result is submitted. The app then removes its copy, also offline. The address is never written in messages or the activity log | Yes |
| Existing reports (documents) | JPG, PNG or PDF, recognised by content; 10 MB each, 10 per person; random stored names outside the web folder; state scope checked; opening and removing are recorded; removed documents are hidden, not erased; the same upload is stored once | Yes |
| WhatsApp webhook | Each call needs an HMAC-SHA256 signature, or a secret header if that is chosen instead (never either one). The address check has its own token, hidden in our app log. Reads our own format and Meta's, for our business number only; refuses everything until its secret (32+ characters) is set. Each event is handled once. No message text or phone number is stored with events | Yes |
| Incoming WhatsApp messages (on staging, text saving off) | Saved in their own table, with the number. The words are saved only if `WHATSAPP_SAVE_TEXT` is on (off by default; needs REACH's decision). A person is linked only by the message answered. State scope checked; unlinked messages only for staff without a state limit; the page shows only the last four digits. Database errors never show the values. Nothing deletes saved messages automatically | Yes |
| WhatsApp sending (local build, not on staging) | Off by default. Test mode reaches only listed numbers; live mode starts only in production; the fake provider only on a development computer. Consent, number, timing and sign-off are checked just before sending. Test results are never sent | Yes |
| WhatsApp replies (local build) | A dose changes only if the reply answers our message and comes from the same number. The phone number alone is never enough | Yes |
| QR picture links (local build) | No sign-in: a random 256-bit link to one unused voucher's picture, for 60 minutes. Only its hash is stored, and the app's access log hides it. Apache and the office front server keep their own logs: check both before sending is switched on | App: yes. Other logs: not checked |
| CSV exports | Cells starting with `= + - @` are neutralised (formula injection) | By review |
| API docs page | Served only in local | By review |

## Known limits

1. **"Only the app talks to the API" is strong, not absolute.** A caller needs a valid account, the right role and the registered phone's private key. Someone with full control of a signed-in phone can still act as that lab user. App attestation (Play Integrity) would raise the bar but is closed source and was left out by decision.
2. **Rate-limit and replay counters are per process.** With more than one API process they must move to a shared store (Redis or Valkey).
3. **Account lock can be used to annoy a known user** (5 wrong passwords lock them for 15 minutes). The per-address limit reduces this; a Super Admin reset clears the lock.
4. **Data at rest on the server is not encrypted by the application.** Use MySQL or disk encryption on the server, and encrypted backups.
5. **No second factor.** Username and password only, as specified. Worth considering for Super Admins.

## How to repeat the checks

```bash
cd backend && .venv/bin/python -m pytest -q
```

```bash
cd backend && .venv/bin/bandit -q -r app
```

```bash
cd backend && .venv/bin/pip-audit -r requirements.txt
```

```bash
cd backend && scripts/fuzz.sh
```

## Page gate (5 December 2026, phase 1 of the access review)

**Why:** an assessment on 5 December found that the data was protected (all 102 non-public API routes refused a missing or forged session and every wrong role), but the 19 page files were sent to anyone, and the five admin pages were limited only by the page's own script.

**What changed**

- Every page except `login.html` and `index.html` is sent by the API after a check (`backend/app/routers/pages.py`): a valid web session, the first password change done, and for `masters`, `users`, `templates`, `settings` and `activity` the Super Admin role.
- The web server passes each page request to that check and serves no other `.html` file directly (`deploy/htaccess`).
- Without a session the reply is status 401 with a small neutral page: no menu, label, script file or data. That page tries once to renew the session (the access part lasts 15 minutes) and otherwise opens the sign-in page.
- A Program User who opens an admin page gets status 403 and a short notice, not the page.
- After signing in, the user lands on the page that was asked for. Only this site's own page names are accepted as the landing page.
- The API needs `WEB_DIR` (the folder with the pages). The release script adds it once and treats a gate that cannot send the sign-in page as a failed release, so the previous files are put back.

**Checked locally:** 268 server tests (6 new for the gate); the real web server rules with a private local Apache (no session, Super Admin, Program User, odd addresses, headers sent once); and a browser run: bookmark without a session → sign-in → the bookmarked page; admin page as Program User refused; sign-out, then Back and a bookmark → sign-in.

**Not changed in this phase:** how long a session lasts (up to a day without use), which items a Program User may open, the state limits, and the prototype at `/reach/`.
