# WhatsApp gateway update: changes, deployment and test results

*1 December 2026. **Released to iStage at 10:36 (version `dbea45b`), with Kedar's approval.** Sections 1 to 5 were written before the release; section 7 has the release results. Sending is off. No WhatsApp message was sent for this work. The WhatsApp integration is not complete: see "Still open".*

**Later the same day:** incoming messages and a WhatsApp Logs page were released to iStage at 12:44 (`0686a60`): see [WhatsApp messages and logs](whatsapp-logs.md). It adds one table, so the "no database change" notes below are only about `dbea45b`.

## 1. What was asked and what was done

| # | Asked for | Result |
|---|---|---|
| 1 | `.env` | Local `.env` is complete (names below). The key was already there, entered by Kedar. iStage has everything except the API key, `WHATSAPP_WEBHOOK_URL` and `PUBLIC_BASE_URL` (section 4) |
| 2 | Gateway and outgoing messages | Requests now have the same structure as the provider's 14 samples. A wrong number of values, or a missing or extra picture, is refused before anything is sent. **Test mode** (agreed numbers only) can now be used. **Live is still refused** |
| 3 | 14 templates | Names, IDs, value counts, wording, buttons, category and status come from the provider's own list. **What each value means is not in that list, so no message is matched yet.** REACH has to decide (section 3) |
| 4 | `evouchers` picture | Tested from voucher to QR picture, with made-up replies and a test-only choice of values. The picture link works for one voucher and for one hour |
| 5 | POST and `X-Webhook-Token` | Valid calls get exactly `{"success": true, "message": "Webhook received successfully"}` (200). A wrong or missing token gets 401 |
| 6 | Route and callback URL | The route is unchanged. A start-up check makes sure `WHATSAPP_WEBHOOK_URL` ends in it and fits `PUBLIC_BASE_URL` |
| 7 | Messages, statuses, logging | Processing was already built and is unchanged. New: one log line for each call that reaches the webhook code, with counts and the reason if refused. No numbers, message IDs, words or secrets. (Calls stopped earlier by a size or rate limit appear only in the access log.) **The text of incoming messages is still not stored or shown to staff.** That needs REACH's privacy decision and a place in the database, which was to stay as it is |
| 8 | Testing | Section 5. **Made-up calls and replies only** |

**A 200 means the call was accepted. It does not always mean something was saved:** calls for another number, or of a kind we do not use, also get 200. The log line shows which. Other answers are unchanged: 422 (unreadable), 503 (not set up), 413 and 429 (limits).

### Setting names

| In the request | In TB Shield |
|---|---|
| `API_KEY` | `WHATSAPP_API_KEY` |
| `API_URL` | `WHATSAPP_API_URL` (full address, ending in `/REST/directApi/message`) |
| `WABA_NUMBER` | `WHATSAPP_WABA_NUMBER` (`919962063000`, no spaces) |
| `WEBHOOK_URL` | `WHATSAPP_WEBHOOK_URL` (new) |
| `WEBHOOK_SECRET` | `WHATSAPP_WEBHOOK_SECRET`, with `WHATSAPP_WEBHOOK_AUTH=token` |
| `VERIFY_TOKEN` | `WHATSAPP_VERIFY_TOKEN` |

The secret and verify token on the Mac are different from those on iStage. iStage's values were not changed.

## 2. Changed files

| File | Change |
|---|---|
| `backend/.env.example` | New setting and notes (no real values) |
| `backend/app/config.py` | `WHATSAPP_WEBHOOK_URL` check; test mode allowed, live refused |
| `backend/app/services/whatsapp.py` | Request format; picture and value checks |
| `backend/app/data/whatsapp_templates.json` | Wording, buttons, category and status for the 14 templates |
| `backend/app/routers/whatsapp.py` | Agreed reply, private log, stricter template matching (wording and number of buttons) |
| `backend/app/main.py` | Writes the webhook log lines |
| `web/templates.html` | Fills in the approved wording and shows the buttons and category |
| `backend/scripts/whatsapp_test_send.py` | Can preview or send any of the 14, and always shows the wording first |
| `backend/scripts/whatsapp_templates_check.py` | New. Compares our list with the provider's (read only) |
| `backend/tests/test_whatsapp.py` | 18 more tests |

**Checked, no change needed:** `services/sender.py` (queue, picture links, statuses), `services/whatsapp_replies.py` (replies and statuses), `models.py`. **There is no database change.** The local `.env` was also changed, but it is private and not in Git. The lab app was not changed.

## 3. Templates: what REACH and the provider need to decide

Read with GET from `getTemplateList`, the address in the provider's first message. All 14 are `APPROVED`, in English. The provider also has `resend3`, which was not in the 14 and is not used.

| Template | Category | Values | Buttons | Wording |
|---|---|---|---|---|
| `xyz` | Utility | 0 | Nausea / vomiting, Fever/flu-like, Rash/itching | Sorry to hear that. Please visit the health facility immediately. |
| `issue` | Utility | 3 | Forgot, Medicine Finished, Side Effect | Thank you for {{1}}. Please take your dose {{2}}if you can, as it is still effective. If you face any difficulty in continuing or have missed the dose, please contact your {{3}}. Do not take a double dose. Is there a reason you could not take it? |
| `call` | Marketing | 1 | CALL ME | We tried to reach you. Reply {{1}} for a call back. |
| `dose` | Utility | 7 | none | Congratulations {{1}} 🎉 You have completed your TB preventive treatment (*{{2}}of {{3}}doses*). Thank you for protecting yourself and your family. If you have a {{4}}for {{5}}, {{6}} at any time, {{7}} without delay. |
| `message` | Utility | 1 | none | Your coordinator {{1}}. will call you shortly. |
| `report` | Marketing | 2 | none | Please take it {{1}} . We have informed your {{2}}so they can help. |
| `thanks` | Marketing | 1 | none | Thanks for {{1}}! Recorded. 👍 |
| `reminders2` | Utility | 5 | none | Thank you, {{1}}! 👏 Dose {{2}} of {{3}} recorded. Your next dose is on {{4}}. TPT works only when the full course is {{5}}. Stopping early leaves you at risk of developing TB later. Please complete every dose. Keep going, you are protecting your family too. |
| `reminders3` | Utility | 3 | Yes, No | Thank you for letting us know. Please take your dose {{1}} if you can, as it is still effective. If you face any difficulty in continuing or have missed the dose, please contact your {{2}} for guidance. Do not take a {{3}} dose. Is there a reason you could not take it? |
| `reminder` | Utility | 3 | none | We understand. We will send a {{1}} reminder at {{2}} {{3}}. ⏰ |
| `text` | Utility | 6 | Ok, understood | Dear {{1}}, as advised by {{2}}, you have started TB preventive treatment {{3}}, once a week for {{4}}. This medicine protects you from developing {{5}}. We will remind you take the required dose on {{6}} day at your preferred time. Please reply after taking your medicine. |
| `tpt` | Utility | 6 | none | 👍 Great. Your {{1}} will come today at {{2}}. Take your TPT medicines exactly as prescribed, at the {{3}} {{4}} as advised. You could develop {{5}} in the first few weeks. Please do not stop the medicines on your own. If you have any {{6}} please contact the doctor immediately. |
| `reach` | Utility | 7 | none | ✅ Your vouchers {{1}} {{2}} and {{3}} {{4}} were used at {{5}} on {{6}} at {{7}}. Your results are now available. Please visit the health facility at the earliest possible. |
| `evouchers` | Utility | 5 + picture | none | "Dear {{1}}, Someone close to you has TB. This means TB germs may be present in your body without making you ill. TB preventive treatment (TPT) can stop these germs from developing into TB disease. Your doctor at {{2}} has advised {{3}} test/tests to make sure you do not active TB and to find out whether TPT can be started. {{4}} Show the QR code attached to this message at the laboratory as advised by the TB care coordinator to get each test done. Depending on the results, your doctor may advise appropriate treatment plan. Valid till:{{5}}" |

1. **No dose reminder.** No template asks whether a dose was taken, and none has Taken and Not taken buttons. Dose replies cannot work until one is approved. **This is the most important gap.** `reminders3` has Yes and No, but they answer "Is there a reason you could not take it?", so they must never be used as dose answers.
2. **Unclear values.** Examples: `issue` "Thank you for {{1}}"; `dose` "If you have a {{4}}for {{5}}, {{6}} at any time, {{7}} without delay"; `tpt`, all six; `report` "Please take it {{1}}"; `evouchers` {{3}} and {{4}}. In `reminders3`, "Do not take a {{3}} dose" is a safety sentence that a wrong value would change. Fixed words such as "double" are better written in the template itself.
3. **`text` says "once a week".** This is wrong for daily treatment. It could be used only for weekly treatment, and the app does not check that yet.
4. **`xyz` gives medical advice** ("Sorry to hear that. Please visit the health facility immediately.") with side-effect buttons. **The three test messages on 30 November used it**, before we knew the wording. Anyone who received one should be told it was only a test.
5. **`evouchers`** has wording to correct ("to make sure you do not active TB" and extra quotation marks) and five values. Its wording covers several tests, but TB Shield makes one voucher and one QR code for each test. Our messages also name the lab, so REACH must decide where the lab goes. Home visits and changed labs need different wording.
6. **`reach`** says that results are available. REACH should check this for shared phones.
7. **Marketing category:** `call`, `report` and `thanks`. Ask the provider whether these can be Utility, because WhatsApp has different rules and prices for Marketing messages.
8. **Missing:** templates for consultations, home visits and changed labs, and for Tamil and Hindi.
9. **Button replies:** confirm with a real sample what comes back when a button is tapped, and that it includes `context.id`.
10. **Replies after a button tap:** templates such as `thanks`, `reminder`, `issue` and `reminders2` look like these, from their wording. TB Shield has no such automatic messages. REACH has to say when each should go out.

On the Templates screen, REACH chooses what each value means, checks the preview and signs off. A message is not sent before that.

## 4. Deployment to iStage (steps 1 to 5 done on 1 December: see section 7)

Sending stays off in all these steps. **The release changes no existing settings, secrets or tables.** Step 3 adds two settings.

1. Check that the branch is committed: `git status --short` shows nothing.
2. Release: `deploy/push_staging.sh`. It makes a backup, checks health and puts the previous app files back if the new version does not start.
3. On iStage, back up `~/tbshield-app/.env`, then add these lines. If a line is already there, correct it instead of adding a second one:
   ```
   WHATSAPP_WEBHOOK_URL=https://istage.indevconsultancy.com/tbshield/api/v1/webhooks/whatsapp
   PUBLIC_BASE_URL=https://istage.indevconsultancy.com/tbshield/api/v1
   ```
   Keep `WHATSAPP_MODE=off`, `WHATSAPP_PROVIDER=none` and `WHATSAPP_WEBHOOK_AUTH=token`. Restart with `systemctl --user restart tbshield-api`, then check the health address.
4. Check the public webhook: 200 with the agreed reply for a valid made-up call about another number (nothing is saved), 401 for a wrong token. Check `logs/api.log` for `WHATSAPP WEBHOOK` lines. Then check that the 428 old messages are still Held.
5. Run `backend/.venv/bin/python deploy/e2e_staging.py` (47 checks; **it adds sample records**) and the staging browser checks.
6. Ask the gateway team to send a test call. The log line shows whether it had `X-Webhook-Token`, a signature or neither.
7. The API key: a person runs `deploy/set_whatsapp_key.sh` and pastes the **replacement** key, then TB Shield is restarted. The key already shared in chat should be cancelled.

**To go back:** put the saved `.env` back, restore the previous app files from the release backup, and restart. There is no database change to undo. Going back also brings back the old webhook reply (counts).

**Switching test mode on is a separate step with its own approval.** It needs at least one signed-off template, test numbers whose owners have agreed, and the new key. Then set `WHATSAPP_PROVIDER=directapi`, `WHATSAPP_TEST_NUMBERS` and `WHATSAPP_MODE=test`, and restart. Everything still waiting at that moment is Held, so old messages are not sent.

## 5. Test results (1 December 2026, on the Mac)

| Test | Result |
|---|---|
| All server tests | **189 passed** (171 before). 14 of the new ones compare each template request with the provider's sample |
| Webhook over HTTP on a local server: incoming text, the same call again, sent, delivered, read, failed, wrong token, no token, unreadable, three address checks | **12 of 12 passed**. No secrets or private words in the log |
| Browser checks, on a throwaway database | **77 passed** |
| Phone app with the server | **62 passed** |
| Our list against the provider's list (real, read only) | **All 14 match**. These reads also show that the key works for reading the list |

**Not tested with real messages:**
- **All 14 templates on a phone.** 13 have values with no agreed meaning, so sending them could give wrong health information. They also need a person who has agreed to receive them. `xyz` was accepted three times on 30 November, but arrival is not confirmed. The request format has changed slightly since then: `xyz` no longer has an empty `components`, and the others use `BODY` and `HEADER` in capitals, as in the samples. No real message has been sent in this exact format.
- **Real incoming messages, statuses and button taps**, the QR picture being fetched by WhatsApp, and error replies.

To preview one message without sending it (the value here is only an example):
`backend/.venv/bin/python backend/scripts/whatsapp_test_send.py --to <10 digits> --template message --value "Asha"`
Adding `--send` sends it. **Only do that with approval and the person's consent.**

### iStage, checked at 10:03 (the version before this work)

**Three POST calls that were not our tests reached the webhook: two just before 08:12 and one just before 08:23. All got 401.** So the address can be reached by POST. The log does not show who made them or which header they had. If they came from the gateway, `X-Webhook-Token` is missing or wrong, or the gateway signs its calls instead. The new log lines will show which header was sent. There were also 8 more plain GET visits (403). Nothing was saved from any of these. Messages: 428 Held, 24 Queued, none handed to a provider.

**Do not turn the token check off to make these calls pass.** Ask the gateway team to add the header and value from the private file, or tell us if they can only sign calls.

## 6. Still open

1. The gateway sends the right header, and a real call is accepted.
2. Real samples: each status, a button tap with `context.id`, a typed reply, and error replies.
3. A dose-reminder template, and REACH's decisions on section 3.
4. A new API key, with the old one cancelled.
5. Test numbers with consent, then approval for test mode.
6. Live sending: after items 1 to 5 and the error replies are built, the live block in `config.py` is removed as a separate change.
7. REACH's decision on storing incoming messages and letting staff reply.

## 7. Release to iStage (1 December 2026)

- **10:36:** `dbea45b` released. Backup: `~/tbshield-app/backups/release-20261201-103639`. The database structure is unchanged (`c93e1d7f5a28`). Right after the release, all the counts we compared were unchanged: 428 Held, 24 Queued, 130 beneficiaries, 198 vouchers and 816 doses.
- **10:37:** `WHATSAPP_WEBHOOK_URL` and `PUBLIC_BASE_URL` added, after saving `~/tbshield-app/backups/env-before-addresses-20261201-103701`. Mode `off`, provider `none`, webhook `token`. No API key on iStage.
- **Webhook:** all 10 checks passed. A valid call gets the agreed reply and a wrong or missing token gets 401. Nothing was saved, each call was logged correctly, and neither secret is in the app log. The right verify token was checked on the server only, to keep it out of the web servers' logs. TB Shield and `/reach/` open. No errors since the restart.
- **Full check:** the first run stopped after 34 passed checks: one request was dropped before it reached the app. This also happened after the last release. The likely cause, **not proven**, is the test reusing a connection that the server was just closing (both use 5 seconds by default; the server's setting was not checked). Only the test script was changed (idle connections are not reused after 1 second). The second run passed **46 of 46**. The 47th check runs only when IGRA home visits are off at L02.
- **Browser checks:** 6 of 8 passed. The other two expect home visits to be off for every lab (see below). Nothing else failed.
- **After the checks:** 428 Held and 41 Queued (the checks added sample records). No message has been handed to a provider, and no template is matched.
- **Gateway:** by 10:39 there was no new call from outside our checks, so we do not know which header the three earlier calls had.

**Home visits are on at four labs, and not because of this release.** The activity log shows that someone signed in as QA Admin changed them between 10:01 and 10:07, before the release. IGRA home visits are still on at L02, L04, L07 and L10. We have not changed them. The agreed rule was to keep home visits off until the client confirms the labs, tests and consent wording, and the labs' phones have app 1.2.0. Kedar needs to say whether to keep them on for testing.
