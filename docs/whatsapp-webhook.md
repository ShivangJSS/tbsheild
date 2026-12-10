# WhatsApp webhook: how it works and what it needs

*Released to iStage on 30 November 2026 at 19:51 (version `caacdcf`), with Kedar's approval. **Switched on for incoming calls at 20:09 the same day, also with Kedar's approval, in `token` mode (`X-Webhook-Token`). Sending is off.** Tested only with made-up calls in Meta's published format. No real call has been received, and the provider has not confirmed its format.*

**Update, 1 December 2026:** a newer version, with the agreed 200 reply and a private log, was released to iStage at 10:36 (`dbea45b`). Sending is still off. Three POST calls that were not our tests reached iStage that morning, and all got 401. Template wording and buttons are now known. See [the gateway update](whatsapp-gateway-update.md), which is newer than the notes below.

**Update, 1 December 2026 (later):** saving incoming messages and a WhatsApp Logs page were released to iStage at 12:44 (`0686a60`). Text saving is off there, so text is still not kept. See [WhatsApp messages and logs](whatsapp-logs.md).

**Update, 1 December 2026 (night):** calls are reaching iStage, but every call refused since 12:54 had neither `X-Webhook-Token` nor a signature (checked at 22:17). The gateway must add the header. Automatic replies, ordinary messages and a clearer log for refused calls were released to iStage at 22:50 (`6c41ae1`). The clearer log is in use; replies and ordinary messages are off. See [the WhatsApp journey](whatsapp-journey.md), which replaces "Not built" below for automatic replies. Staff still cannot write back.

## Live test (30 November 2026, made-up calls to the public address)

All 12 checks passed: right and wrong verify tokens; no secret, wrong secret and signature only (all refused); another business number (skipped); a delivery update (saved) and the same call again (counted once); unreadable data (refused); a 2 MB call; a call sent without `Content-Length` (the web servers in front pass it on in a form we accept); and the health check. So those servers pass on GET, POST and the `X-Webhook-Token` header. Neither secret is in our app log. **Apache and front-server logs are not checked.** One made-up delivery update (outcome `Waiting`, ID starting `test-webhook-`) remains in `webhook_event`. It matches no message.

Private values for the provider: `deploy/whatsapp-webhook.local.md` on the development Mac (not in Git). To change to signatures: set `WHATSAPP_WEBHOOK_AUTH=signature` and put the provider's signing secret in `WHATSAPP_WEBHOOK_SECRET`, then restart. To switch the webhook off: ask the provider to remove it, clear `WHATSAPP_WEBHOOK_SECRET`, then restart.

## Gateway said to be connected (30 November 2026, late evening)

Kedar shared a message saying the webhook URL is connected on the InDev WhatsApp gateway. **Our log does not confirm it yet (checked at 23:18).** After the live test, the only webhook visits not made by our own checks were 13 plain `GET` visits without `hub.` values, all answered 403. Who made them is not known (opening the address in a browser looks the same). There has been no POST from the gateway, accepted or refused, and no successful address check except our own tests.

- All 14 templates in the message (ID, name, number of values, header, language) match `backend/app/data/whatsapp_templates.json`. Their wording and buttons are still not known.
- `WHATSAPP_API_URL` was added to iStage at 23:19 (backup on the server: `~/tbshield-app/backups/env-before-api-url-20261130-231911`). The business number was already there. `WHATSAPP_MODE=off` and `WHATSAPP_PROVIDER=none` have not changed. After the restart, the 10 webhook checks (made-up calls) passed again. Message counts are unchanged (428 Held, 22 Queued).
- **The API key is not on iStage.** A person adds it with `deploy/set_whatsapp_key.sh` (hidden paste), preferably the replacement key. It does not switch sending on: `config.py` still refuses test and live.

## Address (live; agree the points below with the provider before they register it)

`https://istage.indevconsultancy.com/tbshield/api/v1/webhooks/whatsapp`

| Method | Use |
|---|---|
| `GET` | One-time address check: `hub.mode=subscribe`, `hub.verify_token` and `hub.challenge`. If the token is right, the challenge is sent back as plain text (200). Otherwise 403 |
| `POST` | Delivery updates and replies, as JSON in Meta's format (`object: whatsapp_business_account`). Meta's webhook field is `messages` |

**Answers to POST:** 200 saved (or already handled, or nothing for us) · 401 not proved genuine · 411 no `Content-Length` · 413 over 3 MB · 422 unreadable · 429 over 1,200 calls a minute from one address · 503 not set up. Up to 1,000 updates are read from each call. The sender should try again after 429 or 503.

## What it does

| Incoming | Result |
|---|---|
| `sent`, `delivered`, `read`, `failed` | Message status, which never moves backwards. The error code is kept |
| Button tap (`button`, or `interactive` button/list reply) | Taken, not taken, unwell or call me, as matched on the Templates screen. A dose changes only if `context.id` is the ID of our message **and** the number is the one we sent it to |
| Typed reply, voice, picture, reaction or unknown button | A task to call, if we can tell who it is about. **The words and files are not kept, so staff cannot read them** |
| Number hidden (WhatsApp usernames) | A task to call, if it answers our message. No dose is changed |
| Another business number, or another kind of call | Skipped |

**Not built:** showing incoming text to staff, or staff writing back. That would need REACH's decision on privacy, retention and shared phones. WhatsApp also limits when free text can be sent. Replies from doctors and coordinators are usually ignored.

## Settings on the server (`.env` only, never in Git or chat)

| Setting | What it is | Who provides it |
|---|---|---|
| `WHATSAPP_WEBHOOK_AUTH` | `signature` (preferred) or `token`. Only the chosen one works | Depends on the provider |
| `WHATSAPP_WEBHOOK_SECRET` (32+ characters) | With `signature`: the key that signs each call (`X-Hub-Signature-256`, HMAC-SHA256 of the exact body). If Meta's own signature is passed on, this is the **Meta app secret**, not the sending API key. With `token`: a value we create, which the provider sends in the `X-Webhook-Token` header | Provider (`signature`), unless they let us choose it, or us (`token`) |
| `WHATSAPP_VERIFY_TOKEN` (32+ characters, different from the secret) | For the GET check only | We create it and share it privately |
| `WHATSAPP_WABA_NUMBER` | Our business number with 91. It must match `display_phone_number`. Calls about any other number are skipped | Known |

`WHATSAPP_MODE` stays `off`. The webhook can receive calls while sending is off.

## Needed before it can go live

1. The provider's answers to the questions below, and the settings above.
2. Approved wording and button IDs for the templates, then matching and sign-off with REACH (for dose replies).
3. Done: released to iStage. All 428 old queued messages are held. Sending is off.
4. Check what Apache and the office front server (192.168.3.112) do: allow public GET and POST, pass on the signature or token header, `Content-Length` and calls up to 3 MB, and keep `hub.verify_token` and `/media/` links out of their logs. Our own app log hides both.
5. Register the address, pass the GET check, then test with agreed numbers: each delivery update, each button, a typed reply, a repeated call and a fake call. Then run a load test.

**One webhook only:** if this business number is already used by another system, ask the provider whether adding our address would replace theirs.

## Message for the provider

> Our webhook for WhatsApp business number 99620 63000 is ready: `https://istage.indevconsultancy.com/tbshield/api/v1/webhooks/whatsapp`. It accepts Meta's Cloud API format and needs a secret in the `X-Webhook-Token` header of every POST call. We will share the secret and the verify token privately. **Please answer these questions before you register it, especially 3 and 6:**
>
> 1. Do you pass on Meta's Cloud API webhook calls unchanged? Please send one real sample each of sent, delivered, read, failed, a template button tap and a typed reply, with phone numbers hidden.
> 2. Does each update use the same `wamid` that we get when sending? **Does each button tap include the original message's `wamid` in `context.id`?**
> 3. How are calls proved genuine? Do you send `X-Hub-Signature-256`, and which secret is used (shared privately)? If not, can you send a secret that we choose in an `X-Webhook-Token` header?
> 4. Is there a GET check with `hub.verify_token` and `hub.challenge`? Can we choose the token?
> 5. Do your calls include `Content-Length`? How often do you try again, for how long, and how fast can calls arrive?
> 6. How is the address registered? Is a webhook already in use for this number, and would ours replace it? Can test and live use different addresses?
> 7. What exact wording, buttons and button reply values does each of the 14 templates have?

Source: [Meta's WhatsApp webhook documentation](https://developers.facebook.com/documentation/business-messaging/whatsapp/webhooks/overview) (create endpoint, messages, button, interactive, reaction and status pages), read on 30 November 2026.
