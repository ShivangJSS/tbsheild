# WhatsApp messages and logs: what was built and how to release it

*1 December 2026. **Released to iStage at 12:44 (version `0686a60`), with Kedar's approval.** Sending and saving of text are off there. No WhatsApp message was sent. The results are in the last section; the sections before it were written before the release. No real gateway message has been confirmed, so the WhatsApp integration is not complete.*

## The eight points

| # | Asked for | Result |
|---|---|---|
| 1 | `.env` | The webhook address and header name match iStage. The first and last four characters and the length of both private values match too. Nothing was changed there. The file is private (mode 600). The Mac keeps its own, different values. New setting: `WHATSAPP_SAVE_TEXT` (no secret) |
| 2 | Gateway configuration | TB Shield's side was already set (`app/config.py`, `token` mode). **The gateway's own settings are in the gateway, not in this project: its team must add the header there** |
| 3 | GET and POST routes | Already there (`app/routers/whatsapp.py`). Unchanged |
| 4 | Verification, authentication, incoming messages | Checks unchanged. New: each incoming message is saved once, in the same step as its result (`app/services/whatsapp_replies.py`, `app/services/whatsapp.py`) |
| 5 | Database models | Outgoing messages (`message_log`) and status updates (`webhook_event`) were already stored. New: `whatsapp_incoming` |
| 6 | Migration | `d4a8f1c26e93` adds that one table. No existing table or record changes |
| 7 | Sending and API replies | Already built: the gateway's message ID, acceptance time, status and error code are saved. Unchanged. Live sending is still refused |
| 8 | WhatsApp Logs | New `GET /api/v1/whatsapp/logs` and `web/whatsapp.html`, with a menu link (`web/assets/app.js`) |

Also changed: `app/db.py` (database errors no longer show the values being saved, so message text cannot reach the app log that way), `.env.example`, `tests/test_whatsapp.py`, `tests/test_schema.py`.

## Rules

- **Text is not saved by default.** With `WHATSAPP_SAVE_TEXT=false`, only the time, number, kind and our result are kept, along with WhatsApp's message ID and links to our message and the person, if known. Text from before it is switched on cannot be recovered. Switching it on needs REACH's decision on privacy, how long to keep the text, and shared phones. **Nothing deletes saved messages automatically.** When it is on, text is saved from every sender to our number, including people not registered.
- Pictures, voice messages and files are never fetched. Captions and button words count as text.
- **A person is linked only if the message answers one we sent them, and comes from that number** (or WhatsApp hides the number). The phone number alone is never enough. Dose rules are unchanged.
- Staff limited to a state see only messages linked to people there. Messages not linked to anyone are for staff without that limit. Numbers show only their last four digits. Message IDs are never shown. Lab users have no access.
- Staff cannot write back from the page.
- Only calls accepted from now on are saved. **Calls refused with 401 are not saved**, so they cannot appear in the logs. The app log has one line for each.

## Tests (Mac, made-up calls only)

204 server tests (15 new), 92 browser checks (77 existing, 15 new, including a phone-size screen), 62 phone tests, 12 local webhook checks: all pass. The migration was run forward, back and forward again on a test database. The comparison with the models showed nothing for the new table, only two differences in older tables. No message text, test numbers or secrets were found in the local webhook check's app log, and no test text or test number in the browser test's app log. **Not tested: a real gateway call, on iStage, or with many calls at once.**

## iStage log, read on 1 December at 12:25

Our last check was at 10:48. After it:
- 11:40:42: **one POST with the right token was accepted (200). There was nothing to save:** it was for another number or of a kind we do not use. The documented sample call gives this result too. It was not our check; who sent it is not known.
- 10:54, 11:40:37 and six from 12:13:17 to 12:14:30: POST calls with **no `X-Webhook-Token` and no signature**, refused (401). Who sent them is not known. If they came from the gateway, the header is not being added to its calls.
- Several GET visits without `hub.` values (403), as when the address is opened in a browser.

## Release steps

1. Commit, then `deploy/push_staging.sh` (backup, migration, health check). `WHATSAPP_MODE` stays `off`. Leave `WHATSAPP_SAVE_TEXT` out (off), unless it has been agreed.
2. Run the iStage checks (`deploy/e2e_staging.py`, which adds sample records) and the browser checks.
3. The gateway adds `X-Webhook-Token`. Send a test message to the business number and look for it in WhatsApp Logs.

**Going back:** restore the previous app files. The older version does not use the new table, so leave it in place. Never downgrade the staging database. To stop saving text, set `WHATSAPP_SAVE_TEXT=false` and restart; text already saved stays.

## Release results (iStage, 1 December 2026, 12:44)

- Backup on the server: `~/tbshield-app/backups/release-20261201-124437`. Database now at `d4a8f1c26e93` (44 tables).
- The non-secret WhatsApp and address settings checked are unchanged: mode `off`, provider `none`, `token` check, no API key. `WHATSAPP_SAVE_TEXT` is not set, so text saving is off. Right after the release the counts were the same as before it: 428 Held, 43 Queued, 135 beneficiaries, 205 vouchers, 816 doses, 1 webhook event.
- Webhook: all 9 checks with made-up calls passed and saved nothing. TB Shield, the new page and `/reach/` open. The logs API refuses anyone not signed in (401).
- **Saving, tested with one made-up message** (number not valid, sent twice): saved once, without text, with no person and no task. Its text is not in the app log. The record remains (incoming message 1, ID `test-release-0686a60`).
- Full check: 46 of 46. It added its usual sample records. There were 53 Queued messages after all the checks, with nothing handed to a provider.
- WhatsApp Logs in the browser: 11 of 11 (Super Admin, and a coordinator on a phone-size screen). On the first run one check read the page while it was still loading; the test now waits. On the second run most page requests took under 0.7 seconds, and three took 1.4 to 2 seconds. The reason was not checked.
- Earlier iStage browser checks: 6 of 8. The same two fail because they expect home visits to be off at every lab.
- The page shows 425 Held messages and the database 428: the other three are SMS.
- No new error traces in the app log. From the release until the last look at the log (about 12:47), the only webhook calls were our tests.
