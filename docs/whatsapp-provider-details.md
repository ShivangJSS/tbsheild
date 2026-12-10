# WhatsApp provider details (received 30 November 2026)

**Update, 1 December 2026:** the wording, buttons, category and status of all 14 templates were read from `getTemplateList` (GET, with the `wabaNumber` and `Key` headers). What the values mean is still not known. `xyz` gives medical advice, so do not use it as a neutral test message. Test mode is now possible, but live is not. See [the gateway update](whatsapp-gateway-update.md), which replaces the older notes below.

Sent by Kedar for the integration. **Nothing has been connected yet.** **Update the same day: three real test messages were accepted by the gateway (see "First real test" below).** The API key is deliberately not kept in this file. It belongs only in the server's `.env`, and the key received ends in `XX`. We first thought it was cut short, but **it works**.

- **API address received:** `whatsapp.indevfoundation.org/REST/directApi/getTemplateList`. By its name, this lists templates. No address for sending messages was given.
- **WhatsApp business number:** 99620 63000
- **Every request uses:** `messaging_product: whatsapp`, `type: template`, language `en` (`deterministic`), and `to` = the mobile number.
- **Expected from us:** a webhook URL.

## Postman file (received later on 30 November 2026)

`WhatsappAPIDocument.json`: 14 sample requests. **It has no real credentials**: the key and both numbers are placeholders.

| Item | What the file shows |
|---|---|
| Sending | `POST cpaasreseller.notify24x7.com/REST/directApi/message` (no `https://`) |
| Headers | `wabaNumber` (with the country code), `Key`, `Content-Type: application/json` |
| `to` | The mobile number with the country code. We send `91XXXXXXXXXX`. Whether a `+` is needed is not stated |
| Template | Sent by **name**, with language, body values and an optional picture link in the header |
| Quick-reply buttons | No button ID is sent, so we do not know what comes back when one is tapped |
| **Missing** | Sample replies (success and error), the message ID, **everything about the webhook**, limits, approved wording, `vendor_template_id` and a real key |

**The address does not work.** On 30 November 2026, `cpaasreseller.notify24x7.com` did not exist in DNS (this network, Cloudflare and Google). `whatsapp.indevfoundation.org` supports HTTPS, but nobody has confirmed that it accepts messages. The key must not be sent there until the provider confirms the full `https://` address.

We include `messaging_product: whatsapp`, as in the first details. The file leaves it out of its template samples. **The provider needs to confirm this.**

**Update, later on 30 November 2026:** Kedar then sent the base address `whatsapp.indevfoundation.org/REST/directApi` and the business number again. With the path from the Postman file, the sending address is `https://whatsapp.indevfoundation.org/REST/directApi/message`. Checked with GET only (no key, number or message):
- `/message` answered HTTP 500: `{"statusCode":500,"msg":"Unexpected error: Request method 'GET' not supported","data":null}`. So **the address exists**, but this does not test sending, the key or Meta.
- A made-up path answered HTTP 404, in a different format.
- This is one error reply only. We still do not know what a successful send or other errors look like. HTTP 500 alone does not tell us whether a message was accepted.

The address and number are in the local `backend/.env`. Kedar added the key there directly.

### First real test (30 November 2026, 19:17 India time)

One `xyz` message to Kedar's own number, at Kedar's request, using `whatsapp_test_send.py`. The reply was **HTTP 200**:

```json
{"messaging_product":"whatsapp","contacts":[{"input":"<number>","wa_id":"<number>"}],"messages":[{"id":"wamid.<hidden>","message_status":"accepted"}]}
```

A second `xyz` message to the same number at 19:19, also at Kedar's request, got the same kind of reply (HTTP 200, `accepted`). A third, at 19:21, went to a second number that Kedar gave, with the same kind of reply. Arrival is not confirmed for any of the three.

- **Shown:** the address, key, business number and `91XXXXXXXXXX` format work for sending, and so does including `messaging_product`. The template name was accepted. The reply has the same shape as Meta's, with a WhatsApp message ID.
- **Not shown:** delivery. "Accepted" is not "delivered", and arrival on the phone is **not confirmed yet**. The webhook, error replies, templates with values, the QR picture and buttons are also untested. We do not know whether webhook calls use the same ID.
- **Private:** a `wamid` can contain the phone number in encoded form (this one does). Treat these IDs as personal data: keep them out of logs, documents and screenshots. `message_log` and `webhook_event` will store them.
- **The key was shared in chat. Replace it before using WhatsApp with real people.**

**Built locally:** `DirectApiProvider` in `backend/app/services/whatsapp.py`. It reads the success reply above; anything else is marked `Unknown` and not resent automatically. It can't be switched on (test or live) until the webhook and error replies are known. To send one test message: `backend/scripts/whatsapp_test_send.py`. **Three test messages have been accepted by the gateway: those above.**

## Templates received first

| Template | `vendor_template_id` | Body values | Header |
|---|---|---|---|
| `xyz` | 1894014924936563 | 0 | none |
| `issue` | 2788616611584979 | 3 | none |
| `call` | 3982971798509949 | 1 | none |
| `dose` | 1143760498542357 | 7 | none |
| `message` | 1129791022993554 | 1 | none |
| `report` | 1457609213147086 | 2 | none |
| `thanks` | 1352406773579233 | 1 | none |
| `reminders2` | 1822877018990574 | 5 | none |
| `reminders3` | 1381117247285000 | 3 | none |
| `reminder` | 4785173088382588 | 3 | none |
| `text` | 2321769548613029 | 6 | none |
| `tpt` | 1421633373385221 | 6 | none |
| `reach` | 1150590094044021 | 7 | none |
| `evouchers` | 1163417246163062 | 5 | image (link to the picture) |

Only the number of values was given, not the approved wording or what each value means.

## Our webhook: where it stands (checked 30 November 2026)

*Later that day, a webhook for Meta's published format was built on the development Mac: see [the webhook guide](whatsapp-webhook.md). Released to staging at 19:51 the same day, and switched on at 20:09 for incoming calls only. This section describes staging before that.*

**Address on staging:** `https://istage.indevconsultancy.com/tbshield/api/v1/webhooks/whatsapp` (POST)

The address exists, but **it cannot be used by the provider yet**:

| Check | Now |
|---|---|
| Switched on | No. It answers 503, "The WhatsApp connection is not set up", until `WHATSAPP_WEBHOOK_SECRET` is set on the server |
| Message format | Only our own simple format. The provider's format has to be translated, so we need sample messages |
| Proof of sender | Only our own signature (`X-Signature-256`, HMAC-SHA256). We need to know how the provider proves that a call is from them |
| Address check by GET | Not supported (405). Needed if the provider checks the address the way Meta does |

Setting the secret alone is not enough: calls in another format would still be refused.

*Update, 30 November 2026: a safe sender, reply handling and a new webhook are built on the development Mac, using a fake provider and our own format (see section 8 of the [plan](plan-whatsapp-integration.md)). None of it is on staging. This section describes staging.*

Sending is not built on staging. Messages are saved as "Queued" and nothing sends them. Old queued messages (sample data, real-looking numbers) **must not** go out when sending is switched on.

### Templates and our messages

We have 20 message templates and the provider sent 14. The names alone do not show which matches which, so nothing is matched by guessing: a wrong match could send a person the wrong health message. Already visible:
- `evouchers` has 5 values. Our `voucher_issued` message uses 8, so its wording must differ from ours. It also needs a picture link that the provider can open. QR pictures are now open only to signed-in users, so this needs a short-lived, private link.
- The three home-visit messages (`voucher_issued_home`, `voucher_lab_changed_home`, `voucher_visit_changed`) are new. They need approval.
- All templates received are in English (`en`). TB Shield also has Tamil and Hindi.

### Needed from the provider

1. A **new** API key, given privately, to replace the one shared in chat. It goes only in the server's `.env`.
2. The address for **sending**, with how the key is sent and a sample reply, including the message ID. The address received only lists templates.
3. For each template: the approved wording, what each value is, its buttons and their reply IDs, and its languages.
4. Webhook samples: sent, delivered, read and failed; a button reply; a typed reply.
5. How webhook calls are proved genuine (signature, secret header or fixed addresses), and whether a GET check is used.
6. Number format (`91XXXXXXXXXX` or 10 digits), sending limits, and what happens if our server does not answer (repeats).
7. A few test numbers that may receive messages.
