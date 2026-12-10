# WhatsApp journey: the 8 points

*1 December 2026. **Released to iStage at 22:50 (version `6c41ae1`), with Kedar's approval. Sending, automatic replies, report PDFs and text saving are off.** No WhatsApp message was sent. Tested only with made-up calls and a fake gateway. The WhatsApp integration is not complete. The sections below were written before the release; the last section has the release results.*

## What stops WhatsApp today (iStage, 1 December, 22:17)

1. **Incoming:** calls reach the webhook, but none of the calls refused since 12:54 had `X-Webhook-Token` or a signature, so they got 401. The header has to be added **on the gateway**. Nothing in our `.env` can do that, and the check must not be turned off. The sender of these calls is not proven, because every call comes through the office front server.
2. **Outgoing:** sending is off and there is no API key on iStage. 425 WhatsApp messages are Held and 55 are Queued.
3. **Templates:** none of our messages is matched to an approved template. There is no approved template with Taken and Not taken buttons, or with a PDF.

## How messages can go out

| Way | When WhatsApp allows it | Used for |
|---|---|---|
| **Approved template** | At any time | Everything we start: welcome, voucher, reminders, report |
| **Ordinary message** (text, up to 3 buttons, picture or PDF; formats from the provider's own file) | Only for 24 hours after that number last wrote to us | Automatic replies, and any message while the 24 hours last |

Ordinary messages need `WHATSAPP_SESSION_MESSAGES=true`, and reports need `WHATSAPP_SEND_REPORTS=true`. **Both are off by default and need REACH's agreement** (wording, and results on shared phones). Test mode still reaches only the agreed numbers. Live is still refused.

## Rules that do not change

- A dose changes only when someone taps a button on that exact dose message, from the number we sent it to. Typed words never change a dose.
- A number alone never links a message to a person. Automatic replies to typed words are general and contain no personal details.
- The result itself is never written in a message. It is only in the PDF, if reports are switched on.
- Consent, the present number, language, time limit and "is it still true?" are checked just before sending.

## The 8 points

| # | Plan |
|---|---|
| 1 | Profile tab reads messages both ways and refreshes itself. "Sent" only if the gateway accepted it, "Received" for incoming messages, otherwise "Not sent" or "Waiting" with the reason |
| 2 | Already made when a voucher is created. It can now also go as an ordinary message with its QR picture |
| 3 | When the lab submits or corrects a report, a message is made with the PDF, using a private link that lasts one hour. It waits 2 minutes so the lab's files can be uploaded |
| 4 | Reminder, one repeat the same day, answers for Taken, Not taken and unwell, and a live view of doses on the profile |
| 5 | Name and picture are set in the WhatsApp business profile, not by messages. We prepare the picture and the steps, and change the name shown in the MIS |
| 6 | Automatic replies by topic, once for each message and at most 10 a day for each number. The webhook log says more about refused calls, but never shows secrets |
| 7 | Only labs named in a Settings list (**City Lab, Cell Lab**) can do home visits. Checked by the server. Vouchers already issued do not change |
| 8 | New: welcome, test done, voucher or home-visit reminder, appointments and follow-up calls (booked, changed, cancelled, reminder), visit confirmed, dose answers, repeat reminder and health check-in |

## Database

One new table (`appointment`), one new column (`whatsapp_incoming.written_at`, the time WhatsApp gives), wider lists of allowed values in two columns, new message texts and three new settings. The corrected-result text no longer includes the result. No records are deleted.

## Every message, and what starts it

| Step | Messages | Starts when |
|---|---|---|
| Registration | `welcome` | Someone is registered, including by bulk import |
| E-voucher | `voucher_issued` and the messages for changes | A voucher is created, sent again, or its lab or visit changes |
| Voucher or home-visit reminder | `voucher_reminder`, `voucher_reminder_home` | From 09:00: 2 days before a lab voucher ends, or the day before the preferred home-visit date |
| Clinic visit or follow-up call | `appointment_booked`, `_changed`, `_cancelled`, `_reminder` | Staff book, move or cancel it. Reminders go 1 day and 2 hours before, but not within 3 hours of the booking or change |
| Visit confirmed | `visit_confirmed` | Staff press **Visited** |
| Test done | `test_done` | The lab marks the test done (not if the result comes at the same time) |
| Report | `result_shared`, `result_corrected` | The lab submits or corrects a result, after 2 minutes. The PDF includes X-ray and reading photos uploaded by then, but **not a PDF uploaded by the lab** |
| Treatment start and end | `tpt_start`, `tpt_complete` | Treatment starts, or the last dose is recorded. **Not if staff record "Completed" themselves** (an earlier gap) |
| Doses | `dose_reminder`, `dose_repeat`, `missed_dose` | The chosen time; then once more 3 hours after the first reminder was sent with no answer, or after "Not taken" (from 08:00 until 21:00); then the next day if the reminder arrived but there was no answer |
| Answers to buttons | `dose_taken_reply`, `dose_not_taken_reply`, `dose_side_effect`, `checkin_well_reply`, `call_me_reply` | A button is tapped. Unwell and Call me also make a task |
| Health check-in | `health_checkin` | Every 14 days of treatment, at 11:00 |
| Typed messages | `reply_*` (10 texts) | Someone writes. Fixed English keywords, not AI: unwell, call, voucher, report, dose, visit, thanks; anything else gets a short menu. Voice, pictures and files get a request to type. "STOP" gets no reply and makes a task if the number is registered |

Super Admins can change 3 hours, 14 days and the home-visit list in Settings. **REACH must agree these numbers and all the new texts.** The 14 days and 3 hours are our starting values.

**Not changed:** video-consultation and e-prescription messages. They are still held because Meet and prescription files are not connected.

## Privacy choices that need an answer

1. **Reports on shared phones.** The PDF shows the person's name and result. The earlier rule was never to send a result on WhatsApp. The PDF is built but off, and **REACH must agree before it is switched on**. If REACH agrees, check that the consent text covers it.
2. **Typed messages on the profile.** A typed message appears on a profile only if the person replies to one of our messages (swipe, or tap a button). Other messages are in WhatsApp Logs, "Not linked to a person". Linking them by number could show one family member's message on another's profile.
3. **Text saving** is still off on iStage. Automatic replies work without it, because the words are read once and not kept. The page then says "The text is not saved".
4. **STOP** makes a task, but messages continue until staff act. REACH needs to decide how people can stop messages.

## Home visits: check the lab names

**iStage has no lab called City Lab or Cell Lab** (its 11 labs are all sample or test labs). After the release:
- Home visits cannot be chosen for any lab until a lab with one of those exact names is added. Capital letters and extra spaces do not matter. If the real names differ, change the list in **Settings > Home visits**.
- Each test still has to be switched on for the lab in Master Tables. The lab's agreement, its phones (app 1.2.0) and the consent text must be ready first.
- The four labs where home visits were switched on (L02, L04, L07 and L10) can no longer be chosen for them. Their saved switches are not changed. **Six home-visit vouchers at L02 stay as they are** (1 unused, 5 waiting for a report). The unused one will show that it needs a change of lab or visit.

## Point 5: the name and picture people see

Our messages cannot set these. Someone with access to the WhatsApp business account (Meta Business Manager, or the gateway team) must do it:

1. **Display name:** ask Meta to change it to **REACH Support** for 99620 63000. Meta must approve it, and may ask how the name is linked to the registered organisation. Ask the gateway team whether the number has to be registered again after approval.
2. **Profile picture:** upload [`whatsapp-profile/reach-support-640.png`](whatsapp-profile/reach-support-640.png) (640 × 640, official REACH logo, kept inside the round frame).
3. **What people see:** WhatsApp decides whether the name or the number is at the top of the chat. It can depend on the account's status and whether the number is saved on their phone. If their phone has saved the number under another name, they see that name. Check this on a test phone.

The MIS now says "REACH Support" in Settings, unless someone had already changed it. That is only for reference.

## Point 6: what the gateway team must do

The webhook, its address and its settings on iStage are right. Calls that have the right header are accepted. The gateway has to add this to **every POST**:

- **Header name:** `X-Webhook-Token`
- **Header value:** the private value already shared. It is not the verify token, which is only for the one-time GET check.

After the release, the log also says whether a refused call has our token in another known header (such as `Authorization`) and whether it looks like a WhatsApp call. It never shows a value or an unknown header name. To see it: `grep "WHATSAPP WEBHOOK" ~/tbshield-app/logs/api.log`. If the gateway cannot add headers, ask whether it can **sign** calls (`X-Hub-Signature-256`); that is already built but needs approval and their signing secret.

## Settings needed for a first test with real phones (each needs approval)

1. The gateway adds the header, and one real "Test" shows in WhatsApp Logs.
2. A **new** API key, entered by a person with `deploy/set_whatsapp_key.sh`. The old key has been shared in chat and must be cancelled.
3. In iStage's `.env`:
   ```
   WHATSAPP_PROVIDER=directapi
   WHATSAPP_TEST_NUMBERS=<3 to 5 numbers whose owners have agreed>
   WHATSAPP_MODE=test
   WHATSAPP_SESSION_MESSAGES=true   # after REACH agrees to the texts
   WHATSAPP_SEND_REPORTS=true       # only if REACH agrees to send reports
   ```
   Restart with `systemctl --user restart tbshield-api`. Everything waiting at that moment is Held, so no old message goes out.
4. Register a test person whose language is **English** (or REACH agrees to `WHATSAPP_ENGLISH_FOR_ALL=true`), with a test number. **That phone must first send us a message**, which starts the 24 hours. Then go through each step.
5. For real use, every message we start needs its own approved and signed-off template. **The most important is a dose reminder with Taken and Not taken buttons.** The report needs a Utility template with a document header. Outside the 24 hours, WhatsApp accepts only templates.
6. Live stays refused until real calls and error replies have been tested.

## Tests (on the Mac)

| Test | Result |
|---|---|
| All server tests | **244 passed** (204 before; 40 new). Seven older tests were updated for the new messages and the new corrected-report text. The result-safety checks were kept |
| Browser checks, on throwaway databases | **111 passed** (92 before; 19 new), including live updates and phone size. Four older checks were updated |
| Phone app with the server | **62 passed**. The app was not changed. The home-visit test now names its sample labs |
| Database change on a copy of the local database | Up, down and up again. Record counts did not change. `alembic check` shows only the two older differences |

**Not tested:** a real gateway call, reply or report; messages arriving on a phone; whether the gateway passes button taps on with our button IDs and `context.id`; ordinary messages with the real gateway (the formats are from its file, with `messaging_product` added as in the accepted template tests); Tamil and Hindi; load.

`deploy/e2e_staging.py` was updated for the home-visit rule. It runs only on iStage and adds sample records (results in the last section).

## Release steps

`deploy/push_staging.sh` makes a backup, then applies `e6c1b7a93d52` (45 tables). Sending, ordinary messages, reports and text saving stay off. Then run `deploy/e2e_staging.py` (**it adds sample records**) and the browser checks. While sending is off, reminders that are due are only saved as Queued; they are Held when the mode changes. To go back, restore the app files from the release backup. **Never downgrade the staging database.** The earlier version keeps working with the new table and column, and its home-visit switches work as before. If any Held or Queued message has the new recipient type or texts, the earlier version still shows it.

## Changed files

- **New:** `routers/appointments.py`, `services/whatsapp_auto.py`, migration `e6c1b7a93d52`, `tests/test_whatsapp_journey.py`, the profile picture and this file.
- **Server:** `config.py`, `jobs.py`, `main.py`, `models.py`; routers `beneficiaries`, `consults`, `masters`, `tpt`, `users`, `vouchers`, `web`, `whatsapp`; services `common`, `lab`, `sender`, `whatsapp`, `whatsapp_replies`; `seed/prototype_data.json`, `.env.example`.
- **Web:** `beneficiary`, `masters`, `settings`, `templates` and `whatsapp` pages.
- **Scripts and tests:** `deploy/e2e_staging.py`, `scripts/review_setup.py`, the older tests named above and the phone app's `home_visit_test.dart`.

## Release to iStage (1 December 2026, 22:50)

- **Backup:** `~/tbshield-app/backups/release-20261201-225031`. Database `e6c1b7a93d52` (45 tables).
- **Right after the release, before the checks:** `.env` was the same (compared by checksum). Sending `off`, provider `none`, webhook `token`, no API key; text saving, ordinary messages and reports are not set, so they are off. Message, person, voucher, dose, course, result, webhook and incoming-message counts did not change (428 Held, including 3 SMS; 55 Queued). Saved home-visit switches and the six home-visit vouchers did not change.
- **Changed as planned:** 25 new message texts, three settings, the display name in the MIS (REACH Support) and the corrected-report text.
- **Webhook:** all 9 checks passed and saved nothing. A call with a dummy value in `X-API-Key` got 401. The log named the header but not its value. Neither webhook secret is in the app log.
- **Full check: 41 of 41.** It had 46 checks while L02 could do home visits. No lab can do them now, so the checks that need a working home visit were replaced by two that confirm they are refused. **The home-visit process itself was not tested on iStage.** It passed on the Mac.
- **Browser:** new pages **13 of 13** (admin, and a coordinator at phone size), WhatsApp Logs **11 of 11**. Older checks: **7 of 8** at first. The other expected "off" switches, but the page now says "Not a home-visit lab". That check was corrected, and it passed when run on its own.
- **After the checks:** 141 people, 212 vouchers, 78 results and 68 Queued. All 13 new messages are from the checks and are Queued. The appointment made by the checks was cancelled. Nothing was handed to a provider, and there are no automatic replies. There are no new error traces, and `/reach/` opens.
- **Gateway:** the last call before the release that was not our test was at 13:41:59. From the release until 22:54, only our tests called the webhook. **No real gateway message is confirmed.**
- **Not seen on iStage:** the new timed reminders (it was after their hours or nothing was due) and the PDF link (reports are off). Both passed on the Mac.

## Update, 2 December 2026: voucher QR messages on iStage

**Why vouchers did not reach people:** the messages were saved (shown as Waiting) but never handed to WhatsApp. Sending was off on iStage, the approved `evouchers` template was not matched to our voucher message, and the people registered had chosen Tamil while the template is English.

**What changed (version `111a8cb`, released 08:06, with Kedar's decisions):**

- Voucher messages carry one combined line, `voucher_details` (test, lab, phone, voucher number), for the template's single free value.
- `voucher_issued` (English) is matched to `evouchers`: name, clinic, test, `voucher_details`, valid-till date, with the QR picture. Signed off as "Kedar Dash (InDev), staging trial". REACH has not confirmed the wording.
- iStage runs in **test mode** (`WHATSAPP_MODE=test`, `directapi`) for two agreed numbers only, with `WHATSAPP_ENGLISH_FOR_ALL=true`. Everyone else is held as "not a test number". Settings backup on the server: `backups/env-before-test-mode-20261202-081948`.
- All 514 older waiting messages were held at the switch, as designed.

**Result:** one voucher was sent again at 08:20. The provider accepted it and fetched the QR picture. Nine seconds later one POST call reached the webhook with no `X-Webhook-Token` and was refused (401); it looked like a WhatsApp call. So the gateway is calling us, but without the header, and the message stays "Sent" instead of "Delivered" until the gateway adds it.

**Still held:** the welcome message, changed-lab and home-visit vouchers, reminders and reports (no approved template), and every number not on the test list. Live mode is still refused by the code.

**Later on 2 December (versions `adf5b4b` and `988040c`):** the first five voucher sends were accepted by the provider but did not reach the phone. A refused webhook call now also logs the status and error code it claims (fixed words and numbers only; nothing is done with them). That showed `failed`, error 131053 (media upload error). The QR picture was a 1-bit black-and-white PNG and its link had no file ending. The picture is now an 8-bit RGB PNG and links end in `.png` or `.pdf`; both were changed together, so which one mattered is not known. The next send (08:54) was reported `sent` and then `delivered` at 08:55. Those reports are unproved, because the gateway still sends no `X-Webhook-Token`: our pages still show "Sent". 246 server tests pass.

**2 December, 10:39 (version `d228aae`):** a Super Admin can add test numbers on the Settings page ("Extra test numbers", 15 at most). In test mode a message goes to the numbers set on the server and to these. Other staff do not see the list. iStage has three numbers set on the server and none added in Settings yet. Database version `f7d2c8b41a60`. Sending to every number (live mode) is still refused: iStage holds about 140 sample people whose numbers nobody agreed to use, and the release checks create people with made-up numbers.

**2 December, 10:45 (version `7bbdc3a`, database `a8e3d5f92b71`):** at Kedar's instruction, sending on iStage is open to every person registered from 10:45:58 India time (setting `whatsappOpenFrom`, a switch on the Settings page). No number has to be listed for them. Still left out: people registered before that moment (the sample records) and records made by `qa.coord`, the one account the release checks register people with (corrected at 10:58, version `ec03b86`; at first every `qa.` account was left out, which held a real registration made as `qa.admin`). Listed test numbers always get messages. Only the e-voucher message has an approved template, and the English template goes to every language.

**2 December, 23:20 (version `d987b7e`, database `b9f4e6a03c82`): the provider's sheet `apv-template1.xlsx`.** The sheet lists seven templates with their send format, IDs and wording. Six rows agree with the provider's earlier list. One row contradicts itself: it names `issue` (3 values) but shows the 5-value wording of `reminders2`; at Kedar's decision `reminders2` is used, with the ID from the earlier list. **The provider should confirm this row.**

| Our message | Provider template | Values, in order |
|---|---|---|
| TPT started (`tpt_start`) | `text` | name, doctor, treatment, duration, "TB", "every dose" |
| Answer to Taken (`dose_taken_reply`) | `reminders2` | name, dose number, total, next dose date, "completed" |
| Answer to Not taken (`dose_not_taken_reply`) | `reminders3` | "today", "coordinator", "double" |
| Answer to Taken, the day after (`followup_taken_reply`, new) | `thanks` | "confirming" |
| Answer to Not taken, the day after (`followup_not_taken_reply`, new) | `report` | "today", "coordinator " |

- The words in quotes are the open words of the templates. They come from the agreed prototype and are fixed in the code (`sender.FIXED`); nobody types them in. Signed off as "Kedar Dash (InDev), staging trial", not by REACH.
- `text` says "once a week", so it is used only for weekly treatment (3HP). For daily treatment the start message is held ("A value is missing").
- `reminders2` names the next dose date, so after the last dose this answer is held.
- The day-after "Not taken" answer says "please take it today" and "we have informed your coordinator". It is used only for weekly treatment, and it makes a task "Dose not taken" for the coordinator. With a dose every day the ordinary "Not taken" answer is used, which says not to take a double dose.
- The Yes/No buttons of `reminders3` and the Ok/understood buttons of `text` have no meaning set. A tap makes a task to call and changes no dose.
- `thanks` and `report` are Marketing templates at WhatsApp, which has stricter rules for those.
- **Not used:** `reminder` ("We will send a second reminder at …") and `call` ("We tried to reach you …"). TB Shield has no message for either. REACH has to say when each goes out.
- **Still missing:** a dose-reminder template with Taken and Not taken buttons, and the gateway's `X-Webhook-Token`. Until both exist, the four answers above cannot be triggered from a phone. They were tested on the Mac with a fake provider (253 server tests pass).
- **On iStage:** 41 of 41 release checks passed. TPT was started for the test person whose number ends 3499, and the "TPT started" message was accepted by the provider at 23:20. No delivery report had reached the webhook two minutes later.

**4 December 2026 (local only, not on iStage): the provider's approved list.** The provider's list now has 80 templates: 64 approved, 15 pending, 1 rejected, all in English. Kedar's sheet `REACH_TPT_Adherence_Approved_Templates.xlsx` names 21 of them by stage. TB Shield's list (`backend/app/data/whatsapp_templates.json`) now holds 36; the check script confirms all 36 against the provider's list. The agreed matches are in `backend/app/data/whatsapp_matches.json`:

| Our message | Provider template | Buttons and their meaning |
|---|---|---|
| Welcome | `welcome` | |
| TPT started | `started` (replaces `text`; has the frequency as a value, so it also fits daily treatment) | Ok, Understood: nothing to do |
| Dose reminder | `doestakennottaken` | Taken, Not Taken |
| Second reminder the same day | `tptdose` | none; the first reminder's buttons still work |
| Answer to Taken | `dosetake` (replaces `reminders2`) | |
| Answer to Not taken | `dosenottaken` (replaces `reminders3`) | Forgot, Medicine Finished, Side Effects |
| Answer to Forgot (new) | `forgetreminder` | |
| Answer to Medicine finished (new) | `informforfinisheddose` | |
| Missed-dose follow-up | `misseddosefollowup` | Taken, Missed, Call me |
| Answer to Taken, the day after | `takenreply` (replaces `thanks`) | |
| Answer to Not taken, the day after | `misseddose` (replaces `report`) | |
| Feeling unwell | `dosesideeffect` | |
| Answer to Call me | `callme` | |
| Health check-in | `doses` | none, so a typed answer becomes a task to call |
| Answer to I am well | `well` | cannot be reached yet: the check-in has no buttons |
| Treatment completed | `completinon` | |
| Test done | `done` (says "at lab", not the lab's name) | |
| Clinic visit confirmed | `visit` | |

- **New behaviour:** "Forgot" is answered with the time of the second reminder only if one will really go out that day; otherwise it becomes a task to call. "Medicine finished" makes a task "Medicine finished" for the coordinator and answers with the coordinator's name. Neither changes the dose. Database `c2a7d9e15f40` adds the two answers.
- **Missing spaces:** `started` ("as advised by{{2}}") and `visit` ("visiting{{2}}") have no space before a value. TB Shield puts the space into the value. Whether WhatsApp keeps a leading space has not been seen on a phone.
- **Must not be used:** `doseremind` and `startingtpt` have a person's name ("Kavitha") written into the wording; `dosetaken` ends with the word "next"; `feeling` starts with "TODAY". `coordinatoralert`, `changecorrectedrepost` and `upload` contain or carry a test result.
- **Not matched:** `tpt` (medicine delivery), `call`, `message`, `xyz` (symptom buttons), the consultation templates (Google Meet is not connected; most are still pending), report templates (sending reports is off), and the templates for automatic replies (`thanking`, `templating`, `general` and others: automatic replies go out only as ordinary messages, which are off).
- **Marketing category:** `doestakennottaken`, `dosetake`, `dosenottaken`, `misseddosefollowup`, `misseddose`, `takenreply`, `dosesideeffect`, `forgetreminder`, `informforfinisheddose` and `completinon` are Marketing templates at WhatsApp. People can block marketing messages and WhatsApp limits how many a person gets, so a dose reminder may not arrive. The provider should move these to Utility.
- **Tests:** 257 server tests pass, with a fake provider.
- **Still needed before any of this works on a phone:** the WhatsApp key on iStage (lost in the deletion of 3 December), a release, the matches switched on, and the gateway's `X-Webhook-Token` (without it no button tap reaches TB Shield).

**4 December 2026, 10:49: released to iStage (version `336fd28`, database `c2a7d9e15f40`).** The 18 matches above are switched on, signed off as "Kedar Dash (InDev), staging trial", not by REACH; with the e-voucher that makes 19. 41 of 41 release checks passed. **Sending is still off** (`WHATSAPP_MODE=off`, `WHATSAPP_PROVIDER=none`) because the API key was lost on 3 December. After Kedar enters it with `deploy/set_whatsapp_key.sh`: set `WHATSAPP_PROVIDER=directapi` and `WHATSAPP_MODE=test` in `~/tbshield-app/.env` and restart `tbshield-api`. From then on, people registered since 2 December 10:45 and on treatment get dose reminders at their chosen time.

**4 December 2026, 10:53: sending is on again at iStage.** Kedar entered the API key with `deploy/set_whatsapp_key.sh`; the mode is back to `test` with `directapi` (settings backup: `backups/env-before-test-mode-20261204-*`). One e-voucher was sent again to the test number ending 3499: accepted by the provider, and the gateway's (still unproved, 401) call reported it delivered. The key was also typed into a chat and a terminal on that day, so it should be replaced by the provider and entered again with the same script.

## 4 December 2026: the gateway's callback dialog and a Bearer token (prepared, not released)

- The gateway portal's "Whatsapp Callbackurl" dialog has three choices: "No Selected", "Clever Tap" and "Web Engage". With "Web Engage" it shows a field "Enter Bearer Token". It has no field for a custom header such as `X-Webhook-Token`.
- **Prepared locally only:** in `token` mode the webhook accepts the same secret either in `X-Webhook-Token` or as `Authorization: Bearer <secret>`. Signature mode is unchanged, and a call with neither is still refused. 257 tests pass.
- **Not known yet:** whether "Web Engage" really sends the token as `Authorization: Bearer`, and whether it changes the format of the calls. The refused-call line in the server log answers both ("Our token is in: …", "Looks like a WhatsApp call: …").
- **Not released.** iStage still accepts `X-Webhook-Token` only.

## 4 December 2026: a key in the callback address (built locally, not released)

**Why:** the gateway team cannot be reached, and the portal's "Whatsapp Callbackurl" dialog is the only thing we control. Tried on iStage the same morning:

- **"No Selected":** calls come in the normal WhatsApp format (incoming messages and sent, delivered and read statuses), with no token and no signature. All are refused (401).
- **"Web Engage" with a Bearer token (11:12 to 11:13):** calls carried an `Authorization` header, but its value did not match our token, and the calls were no longer in the WhatsApp format. Set back to "No Selected" afterwards.

**Kedar's decision (4 Dec):** go ahead with a secret key at the end of the address, keeping "No Selected".

**What was built:**

- A new setting `WHATSAPP_WEBHOOK_PATH_KEY` (40 to 128 letters, digits, `-` or `_`; different from the secret and the verify token; refused in production). Empty means the new address does not exist.
- `POST` and `GET …/webhooks/whatsapp/<key>`: a call with the right key is handled exactly like a proved call on the old address. A wrong key, or no key set, gets 404.
- The old address `…/webhooks/whatsapp` is unchanged and still needs its header or signature.
- The key is masked in the access log (`/webhooks/whatsapp/***`) and never written in the webhook log.
- `deploy/set_webhook_address_key.sh` makes a random key, saves it on iStage, restarts the API and writes the full address into `deploy/whatsapp-webhook.local.md` (not in Git). It never shows the key.

**Known weakness:** an address is visible in the gateway portal and in the front web server's access log (run by IT). Anyone who can read either could forge calls. A header or signature is safer and should replace this when the gateway can send one.

**Checked:** 261 server tests pass; one try on a temporary local server (right key 200, wrong key 404, old address without proof 401, key not in the log).

**Not done:** not released to iStage, no key set there, the portal address not changed. No real gateway call has been accepted yet.

**Released to iStage on 4 December 2026 at 11:31 (version `fceda19`), with Kedar's approval.** 41 of 41 staging checks passed afterwards. No key is set yet, so the new address answers 404 and the old one still answers 401 without proof; the access log shows the address as `/webhooks/whatsapp/***`. Sending is unchanged (test mode). Still to do by Kedar: run `deploy/set_webhook_address_key.sh`, then paste the new address into the gateway portal. No real gateway call has been accepted yet.

**First gateway call accepted: 4 December 2026, 11:33:16.** Kedar ran `deploy/set_webhook_address_key.sh` (11:32), pasted the new address into the portal with "No Selected", and sent a WhatsApp message to the business number. The call arrived on the keyed address, was accepted (200) and stored as one incoming text, which made a task for staff. **Not seen yet through this address:** a delivery status for a message sent by TB Shield, and a button tap. The dose reminder template still gets an unclear reply from the provider when sent ("Not certain"); that is a separate, open problem.

## 4 December 2026: dose reminders show "Not certain"

- All four dose reminders sent on 4 Dec (template `doestakennottaken`, to the numbers ending 9089 and 8804) got a reply from the provider that was not the known "accepted" reply, so they are "Not certain" and are not sent again automatically. Welcome, treatment-start, e-voucher and test-done messages sent in the same minutes were accepted.
- The three values sent match the approved template. The template is in the Marketing category; whether that is the cause is not known.
- **Built locally (Kedar: "Yes, add it"), not released:** an unclear reply is described in the server log (`unclear reply from the provider: …`): the HTTP status, the names of the reply's fields, and its status and error words, with every long number and message ID removed. Never the whole reply. 262 tests pass.
- **Released to iStage on 4 December 2026 at 11:36 (version `2dcbaf0`), with Kedar's approval.** 41 of 41 staging checks passed. No dose reminder has been sent since, so the reason for "Not certain" is still not known.
- **Cause found (4 Dec, 11:55):** Kedar's phone screenshots show the reminders do arrive, with the Taken and Not Taken buttons. The log description of the reply is: HTTP 200, `text/plain`, fields `messaging_product`, `contacts[1]{input, wa_id}`, `messages[1]{id}`, with **no `message_status`**. For the Utility templates the gateway adds `message_status: accepted`; for this Marketing template it does not. TB Shield required the word, so it marked the message "Not certain" and did not save its ID. Without the ID, the button taps that came in (through the keyed address, accepted) could not be linked to a dose, so no reply was sent.
- **Fix, built locally, not released:** a reply with HTTP 200 and exactly one message with an ID counts as taken when `message_status` is `accepted` or is absent. Any other status word, or a malformed reply, is still unclear. 262 tests pass.
- **Released to iStage on 4 December 2026 at 12:04 (version `d8bcc2b`), with Kedar's approval.** 41 of 41 staging checks passed. Not yet seen after this release: a dose reminder shown as "Sent", and a reply to a tap on Taken or Not Taken. The three reminders sent before it stay "Not certain", and taps on them are not answered (their IDs were never saved).
- **Since the keyed address (11:33):** delivery statuses are applied (a welcome and a treatment-start message show as read); 6 button taps and 1 typed message were received and each made a task for staff.

## 4 December 2026, 12:07 to 12:10: the two-way dose flow seen working on iStage

After version `d8bcc2b`, with real sends by Kedar to two test phones (numbers ending 9089 and 8804), read from the staging database:

- **Dose reminders** were accepted with their IDs saved and reached "Delivered" (no more "Not certain").
- **Not Taken** (ending 9089): the dose became "Missed" and the reply with the three reason buttons was sent and read.
- **Medicine Finished:** a "Medicine finished" task was made and the refill reply was sent and read.
- **Side Effects:** a "Side effect" task was made and the side-effect reply was sent and read.
- **Forgot:** the reply about a second reminder was sent and read.
- **Taken** (ending 8804): the dose became "Taken" and the thank-you reply was sent and delivered.
- **A later "taken" tap on the dose already recorded as missed** did not change it; it made a task for staff to check.
- Delivery statuses (sent, delivered, read) were applied to every one of these messages through the keyed callback address.

**Not shown by this:** the next-day follow-up, the second reminder actually going out, the health check-in, completion, and anything in Tamil or Hindi. Consultation-link messages stay held (Meet links are placeholders). The wording has not been signed off by REACH, and ten of these templates are still in the Marketing category.
