# Plan: WhatsApp integration

30 November 2026. **Status: W1 to W4 and part of W5 are on iStage with sending off.** Released to iStage on 30 November 2026 at 19:51 (version `caacdcf`), with Kedar's approval. Kedar approved the release directly; a separate review of W1 to W4 was not reported. All 428 old queued messages are held, none was ever sent, and home visits are still off for every lab. Before the release: 171 server tests (63 for WhatsApp), 62 phone tests and 74 browser checks passed. After it, 47 iStage checks and 8 browser checks passed. The first 47-check run stopped when its connection dropped before that request reached the app. The first browser run looked for an old button name. Both passed in full when run again (the browser check with the new name).

W5 so far: the sending format, the success reply and Meta's published webhook format (see the [webhook guide](whatsapp-webhook.md)). Three test messages sent directly from the development Mac, outside the app, were accepted by the gateway; arrival is not confirmed. **The webhook was switched on at 20:09 (receiving only, secret header), and 12 live checks with made-up calls passed. The provider has not registered it, and no real call has been received.** W5 still needs error replies and the provider's answers about the webhook (see [provider details](whatsapp-provider-details.md)). iStage has only the webhook settings (no sending address or API key), with `WHATSAPP_MODE=off`. Nothing has been sent to beneficiaries. **WhatsApp integration is not complete:** W5 to W9 are still to do.

Section 1 describes the code before W1 to W4. Section 8 lists what was built, what was tested and what is still open.

Related: [provider details received](whatsapp-provider-details.md) · [request to send to the provider](whatsapp-provider-request.md)

No public documentation was found for the provider's API. The request format looks like Meta's WhatsApp Cloud API, but that does not tell us the sending address, replies or webhook format. These will not be guessed.

## 1. What the code does today

| # | Finding | Why it matters |
|---|---|---|
| 1 | Staging has **411 queued messages** (408 WhatsApp to 71 numbers, 3 SMS) from sample and test data | Switching sending on could message real people. These must never be sent |
| 2 | A dose reply is matched **only by phone number**. On staging, 7 numbers are shared, by up to 3 people | A reply could be recorded for the **wrong family member** |
| 3 | Dose reminders **ignore the time the person chose**. They are created by the daily jobs at about 05:40 India time (the 08:00 run only adds any that are missing) | The screens and messages promise the chosen time |
| 4 | **Consultation reminders are never created** (1 day and 15 minutes before) | The screens say they are sent |
| 5 | **There is no SMS sending**, and the SMS reminder template is never used | People without WhatsApp get nothing. This needs a separate SMS provider and DLT registration |
| 6 | Messages are always in **English**, whatever the preferred language | Tamil and Hindi need approved templates |
| 7 | Only the final text is saved, not the separate values | The provider needs each value separately |
| 8 | QR codes, reports and prescriptions open only for signed-in users | WhatsApp cannot fetch them without a safe, temporary link |
| 9 | A dose with no reply is marked **Missed** the next day, even if its reminder was never sent or failed | Adherence would look worse than it is, and coordinators would get wrong alerts |
| 10 | Doctors' times, the beneficiary's chosen time and "Call me" replies are not handled. The webhook handles only dose replies and delivery updates | Staff must enter these themselves |
| 11 | The corrected-result message to the beneficiary **includes the result**; the first result message does not. The alert to the coordinator also includes it | A health result could be seen on a shared phone |
| 12 | Delivery updates can move backwards (for example from Read to Delivered) | Updates can arrive out of order |
| 13 | **Google Meet is not connected. The Meet links are made up** (a random code), so they do not open a real meeting | Doctors and beneficiaries could be sent links that do not work |
| 14 | Messages about reports and prescriptions say they are attached. Nothing is attached | Staff may think the person has the document |

### Mistakes in the two v1.0 documents

`TB-Shield-Treatment-Workflow-v1.0` and `TB-Shield-Adherence-and-Outcome-v1.0` describe some planned features as if they already work. **Please do not share them, or the earlier combined reports (v1.0 and v2.0), until this is corrected:**
- Adherence: reminders at the time the person chose, in their preferred language, and by SMS.
- Treatment: consultation reminders 1 day and 15 minutes before, and voucher messages falling back to SMS.
- Treatment: a real Google Meet link created and sent automatically; doctors and beneficiaries choosing times on WhatsApp; reports and e-prescriptions sent on WhatsApp.
- Their note that only the WhatsApp/SMS **connection** is missing is also wrong: the parts in findings 3 to 6 are not built.

The new versions will be checked against the code and tests, line by line.

## 2. Database changes

One migration. It adds tables and columns, widens one check, and changes the status of old queued messages to `Held`. Nothing is deleted. The migration is for going forward only: going back to the older code keeps the new database.

| Table | Change | Why |
|---|---|---|
| `message_log` | `params_json`; `dose_id` (foreign key, NULL) | Values to send, and exactly which dose the message is about |
| `message_log` | `send_after`, `expires_at`, `attempts`, `claimed_at`, `sent_to_provider_at`, `error_code` | Sending on time, retries and reasons for failure |
| `message_log` | `delivery_status` adds `Held` (never sent automatically), `Sending`, `Unknown` (the provider may have it, so it is not sent again automatically) and `Expired` (too late to send) | No duplicate or late messages |
| `message_log` | **Everything already queued becomes `Held` in the migration** | Finding 1 |
| `provider_template` (new) | Our template, provider template ID and name, language, order of values, button IDs, approval status, on/off | Matching is checked by people. Off until approved |
| `webhook_event` (new) | Event ID or content fingerprint, type, time, result, message ID. No message text and no phone number column. **The provider's message IDs can contain the number in encoded form, so treat them as personal data** | Each event is handled once, and problems can be traced |
| `media_link` (new) | Hashed one-purpose token, item, message, expiry, withdrawn | Temporary link for a QR picture. Only the hash is stored |

The database allows only today's five values in `delivery_status` (`ck_message_log_delivery_status`). The migration replaces that check with one that also allows the new values, before it holds the old queue. Older code can still save its own values, but its message list may not style the new ones properly.

## 3. Endpoints and sending

| Item | Change |
|---|---|
| **Changed** `POST /webhooks/whatsapp` | Reads the provider's format and **confirms the sender first**. Handles each event once; updates never move backwards. Unknown events are recorded and answered, not guessed |
| **New** `GET /webhooks/whatsapp` | Only if the provider checks the URL this way |
| **New** `GET /media/{token}` | Opens one QR picture for a short time, without sign-in. The address is random, cannot be guessed, and shows no personal details. Reports and prescriptions are not shared this way unless REACH approves it |
| **New** `GET /provider-templates` and `PUT /provider-templates/{message}/{language}` | Super Admin only: see the matching, preview a message with sample values, and switch each template on or off |
| **New** `GET /whatsapp/status` | Super Admin only: on/off, mode and counts. Never shows the key |
| **New** `POST /messages/{id}/retry` | For a failed message, after checks. Never for `Held` messages |
| **Changed** `GET /messages` | Adds the new statuses and a plain reason for failures |

**The sender** (a background job, not part of the web request):
- It picks up saved messages, so registration and other work never wait for WhatsApp.
- It handles one message at a time per row lock. If it cannot tell whether the provider accepted a message, it marks it `Unknown` and does not resend it automatically. A clear "try later" answer is retried a few times.
- Out-of-date messages are not sent, such as yesterday's dose reminder, a cancelled voucher or a finished treatment.
- Consent and the current number are checked again just before sending.
- Keys stay in the server's `.env`. Message text, keys and full numbers are never written to the server logs.

**Safety switches** (all must allow a message):
1. `WHATSAPP_MODE` is `off` (the default), `test` or `live`.
2. In `test` mode, only numbers listed in the server settings can get messages. Staging uses `test` and cannot be set to `live`.
3. Each template must be switched on.
4. Anything saved before sending was first switched on is never sent.

## 4. How replies and reminders will work

- **Dose replies are matched by the message they answer**, through its saved ID to `dose_id`, and the sender's number must match. **If a reply does not say which message it answers, no dose is changed.** The coordinator gets a task to call instead, even if only one person uses the number.
- Tapping twice changes nothing. If a later reply says something different, the coordinator gets a task; the first answer is not silently replaced.
- A typed reply never marks a dose. "Feeling unwell" and "Call me" create a task for the coordinator. Only approved text is sent back.
- **Dose reminders** go at the time the person chose, once per dose. The current daily run stops creating them early.
- **Consultation reminders** go 1 day and 15 minutes before, and only if the time still applies. They follow rescheduling and cancellation.
- A dose is marked **Missed for "No reply"** only if its reminder was delivered. Otherwise the coordinator is asked to call. The programme team must agree this rule (decision 3).
- Doctors' times and the beneficiary's choice are handled automatically only if the provider's templates support them. Until then, staff enter them and the screens say so.
- Settings and screens say only what really works.

## 5. Order of work

| Step | Work | Needs the provider? |
|---|---|---|
| W1 | Hold the old queue. Save each message's values and dose. Add the sender with a **fake provider** and all the safety switches | No |
| W2 | Match replies safely, and process events once and in order, using a neutral format and the fake provider | No |
| W3 | Reminders at the chosen time, consultation reminders and the missed-dose rule | No (the rule needs decision 3) |
| W4 | Temporary QR links, message statuses and the template matching screen | No |
| W5 | Connect the real sending API and webhook, and check them against the provider's real samples | **Yes** |
| W6 | Match each template with REACH, using the approved wording. No match, no sending | **Yes** |
| W7 | Full local test, then **your review** | Uses W5 and W6 |
| W8 | Staging in `test` mode, after your approval. Set up the webhook, then send real messages only to agreed test numbers: each template, delivery updates, every button, a shared number, repeated calls and a connection failure | **Yes** |
| W9 | List what works, with proof. **Then** take screenshots of real messages and make the new document versions | Uses W8 |

W1 to W4 can start now. They are tested without contacting anyone.

Main tests: an old message is never sent; `off` and `test` modes cannot reach anyone else; a crash or lost reply never sends a message twice; a reply on a shared number changes only the right person's dose; fake, repeated and out-of-order webhook calls do no harm; links expire; nothing private appears in the logs.

**To go back:** set `WHATSAPP_MODE=off`. Sending stops at once, while delivery updates and replies still arrive. The older code can run on the new database, because it never sends messages. Its webhook is off without a secret, so turn off the webhook at the provider first.

## 6. When "complete" can be written

**"WhatsApp integration complete"** needs all of these, shown on staging with test numbers:
1. Every template in the agreed list is approved, matched, signed off by REACH and received on a real phone.
2. Delivery updates and all agreed replies are recorded for the right person.
3. Reminders arrive at the right time.
4. Failed messages are visible, and nothing is sent twice in the tests.
5. The safety and security tests pass.

If SMS, Tamil and Hindi, or automatic consultation scheduling are not ready, the documents must say they are outside this release. If staging is in `test` mode, they must say "tested on staging", not "live".

**"Application development complete"** also needs the agreed scope and a list of open items. That includes home visits (switched off until the client confirms them), the client's clinic list and the wish list.

## 7. Decisions needed

| # | Question | Suggested answer | Needed before |
|---|---|---|---|
| 1 | Is SMS part of this release? | No. It needs its own provider and DLT registration. People without WhatsApp are shown to staff for a phone call | W3 |
| 2 | English only for now? | English only where REACH agrees it is acceptable. Tamil and Hindi need approved templates | W6 |
| 3 | Which doses count as "Missed – no reply"? | Only those with a delivered reminder. Otherwise a task to call | W3 |
| 4 | Can messages to the beneficiary or coordinator include a test result? | No: "Your report is ready" or "New result: open TB Shield". **This changes the corrected-result and coordinator texts**, so both may need approval again | W6 |
| 5 | How are reports and prescriptions sent? | Leave them out at first; staff share them as they do now. Only the QR picture gets a temporary link | W4 |
| 6 | Who tests and signs off the templates? Which 3 to 5 numbers will be used, with their owners' consent? | REACH names the people | W8 |
| 7 | Who sends the request to the provider? | You or the InDev team, with the API key shared privately | W5 |

## 8. W1 to W4: what was built (30 November 2026, this Mac only)

| Part | Now |
|---|---|
| Old queue | The migration holds everything already queued. On a local copy with 8 queued messages, all 8 became `Held`. Staging still has its 411 queued messages until this is released. Any later change of mode (off, test, live) holds waiting messages again |
| Sender | Every check runs again just before sending. An unclear answer becomes `Unknown` and is never resent automatically. A failed message can be sent again by staff, as a new message, only once for each failed message |
| Never sent | Test results; anything with a Meet link until Meet is connected; messages without an approved, signed-off template. English is used for everyone only if `WHATSAPP_ENGLISH_FOR_ALL` is on |
| Replies | A reply changes a dose only if it answers our message and comes from the same number. "Feeling unwell" no longer marks a dose as missed. Typed replies, unclear replies and replies that differ from the record become tasks |
| Reminders | Dose reminders are created at the chosen time, once per dose, and expire at the end of that day. Consultation reminders are created 1 day and 15 minutes before, but held until Meet is connected. The day-before reminder is left out if the time was agreed less than a day before |
| No reply | Counts as missed only if the reminder was delivered or read. Otherwise the dose stays "not confirmed", and the coordinator gets one task per course. The task closes when all past doses are recorded or the course ends |
| QR picture | Random link: one voucher, 60 minutes, only while the voucher is unused. Only its hash is stored, and our app's access log hides it. **The web servers in front of the app (Apache and the office front server) write their own logs. Check both before W8** |
| Screens | Template matching and preview (Super Admin), statuses with reasons, and Try again for failed messages. Wording now says only what works. Staff can choose which unanswered dose to record, as taken or not taken. A side effect reported on WhatsApp is kept |

**Effects to check with the programme team**
- **While sending is off, no unanswered dose becomes "missed" automatically.** It stays "not confirmed" until staff call and record it. Alerts for several missed doses in a row then come only from doses staff record as missed.
- Adherence is worked out from confirmed doses only, so the number not confirmed is shown next to it. With no confirmed doses it shows "—", not 100%. Doses marked missed under the old rule are not changed.
- A course completes automatically only when no dose is pending, so unconfirmed doses must be recorded first. Staff can still record the outcome themselves.
- Existing consultation histories (sample data included) still say "link sent". They were not rewritten, and must not be used as proof in the new documents.

**Tested:** 147 server tests (39 of them in the new WhatsApp test file), 62 phone-to-server tests and 74 browser checks (32 new). This includes four senders competing for the same 30 messages. A fake provider was used throughout, so **this does not prove that real WhatsApp messages work.**

**Not built:** the real provider connection, its webhook format and its way of proving calls are genuine (W5); Google Meet; SMS; Tamil and Hindi templates; choosing times on WhatsApp; attaching reports or prescriptions. "Call me" and "Feeling unwell" work only if the approved templates have those buttons.

**Release notes:** back up first. The migration goes forward only. Keep `WHATSAPP_MODE=off`, which is the default, at release. Never give the provider the webhook address until W5 is done.
