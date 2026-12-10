# Lab app ↔ API contract (for the Flutter work)

Base: `/api/v1`. Full reference at `/api/docs` when the API runs locally.

## 1. Sign in and register the phone

1. `POST /auth/login` with `{"username", "password", "app": "Lab app"}` → `access_token` (15 minutes), `refresh_token` (30 days, rotates on every use).
2. If `user.must_change_password` is true, call `POST /auth/change-password` first; nothing else works until then.
3. Once per user on a phone: generate a key pair and a device id. From app 1.3.0 the key is **ECDSA P-256**, made inside the Android key store and never exportable (see `docs/lab-app-security.md`); the server also still accepts **Ed25519**, which app 1.2 and the tests use. In short: generate the pair and a device id (the app keeps one pair per username, so two lab users can share a phone). Keep the private key in Android Keystore / iOS Keychain. Call
   `POST /devices/register` with `{device_id (UUID made on the phone), public_key (base64: the 32 raw bytes of an Ed25519 key, or the X.509 SubjectPublicKeyInfo of a P-256 key), platform, model, app_version}`.
   The server accepts this only within 10 minutes of a password sign-in, once per session, and never replaces the key of a device id it already knows (`409 device_refused` for another user's device id).
4. `POST /auth/refresh` with `{"refresh_token"}` when the access token expires. Store the **new** refresh token each time. The token just replaced is accepted once more for 60 seconds (a lost reply on a bad connection); after that, using an old one ends the session. When the session has ended the app keeps its queued work and asks for the password again (sign in, register, sync).

## 2. Sign every `/lab/...` request

Headers:

| Header | Value |
|---|---|
| `Authorization` | `Bearer <access_token>` |
| `X-Device-Id` | the registered device id |
| `X-Timestamp` | Unix seconds, UTC (must be within 5 minutes of the server) |
| `X-Nonce` | a fresh random value for every request (16 to 64 characters); the server accepts each one once |
| `X-Signature` | base64 signature of the text below: Ed25519, or ECDSA with SHA-256 (DER) for a P-256 key |
| `X-App-Version` | the app's version, for example `1.3.0`. Sent on every request. Below the server's `LAB_MIN_APP_VERSION` (when set) the answer is `426 app_update_required` |

Text to sign (five lines joined with `\n`):

```
METHOD
/api/v1/lab/sync?since=...        (path and query exactly as sent)
TIMESTAMP
NONCE
hex SHA-256 of the request body   (of the empty string when there is no body)
```

A request without a valid signature gets `401` with code `device_not_verified`.

## 3. Download (`GET /lab/sync`)

- First call without `since`: the lab profile, its tests and result options, the on/off switches, and vouchers (unused and valid, report pending, and the last 90 days of history).
- Keep `cursor` from the reply and send it as `since` next time: only changed vouchers come back.
- `removed_voucher_ids`: vouchers moved to another lab; delete them locally.
- Each voucher carries its `result` (with `client_uuid`, `status` Pending / Complete / Edited and `corrections`).
- Home visits (app 1.2.0): each voucher has `visit_mode` (`Lab` or `Home`) and `visit_on` (preferred date, may be empty). `visit_address` and `contact_mobile` are sent only while this lab still has to visit: the voucher is unused and valid, or a skin test is waiting for its reading. Otherwise they are `null`, and the app must remove its copy. The app applies the same rule itself, so it also works offline.
- After an app update that adds columns, the app does a normal sync first and then one full download. Only the normal sync lists vouchers that were cancelled or moved to another lab.

## 4. Upload (`POST /lab/sync`)

Send the outbox in order: `{"actions": [{client_uuid, action, ref_id, payload, client_time}]}` (up to 200).

| action | ref_id | payload |
|---|---|---|
| `test_done` | voucher_id | `test_done_on` (optional, ISO date) |
| `submit_result` | voucher_id | `option_id`, `reported_on`, `reading_mm`, `remarks`, `test_done_on`, `result_uuid` (the result's client_uuid) |
| `correct_result` | voucher_id | `option_id`, `reason`, `reading_mm`, `remarks` |
| `set_test` | test_id | `doing_now` |

Reply per action: `outcome` = `Applied`, `Duplicate` (already received; the reply repeats the first answer in `first_outcome`, `code`, `message` and `voucher`: treat `first_outcome` = `Rejected` as a refusal, otherwise drop it from the outbox) or `Rejected` (with `code` and a `message` to show). Voucher actions also return the server's `voucher`; overwrite the local row with it.

Codes the app should handle: `invalid_voucher`, `other_lab`, `already_used`, `already_reported`, `expired`, `cancelled`, `test_switched_off`, `reading_needed`, `bad_result`, `report_date`, `future_date`, `no_change`, `bad_action`, `reading_mismatch`.

Readings: `reading_mm` is accepted only for skin tests, with at most one decimal, and must agree with the chosen result (at or above the test's cut-off = positive).

A test done offline counts if the voucher was valid on `test_done_on`, even if it has expired by the time the phone syncs.

## 5. Attachments

`POST /lab/results/{result_id}/attachments`, multipart: `kind` (`X-ray image` or `Report PDF`), `file`, `client_uuid`. JPG or PNG for an X-ray, PDF for a report, 10 MB at most; the file must be complete (a cut-off image is refused). On `429` or a `5xx` answer the app tries again at the next sync, up to five times. Each voucher's `result.files` gives the number of files the server holds. Sending the same `client_uuid` again returns `duplicate: true`.

## 6. Live calls (when online)

`POST /lab/vouchers/verify`, `POST /lab/vouchers/{id}/test-done`, `POST /lab/vouchers/{id}/result`, `POST /lab/results/{id}/correct`, `PUT /lab/tests/{test_id}`, `GET /lab/pending`, `GET /lab/history`. They apply the same rules as the upload.
