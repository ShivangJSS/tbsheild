# Request to the WhatsApp provider

*Sent to the provider (confirmed 30 November 2026). A real test on 30 November 2026 showed a success reply and that the key works (it must still be replaced, because it was shared in chat). We also have a Postman file, which answers only part of section 1 (items 2 and 4). The address it gives does not exist, but `https://whatsapp.indevfoundation.org/REST/directApi/message` does (item 1). Sections 2 and 3, and the rest of section 1, are still open. Please do not send the API key by email or chat with this list. Share it privately.*

Subject: TB Shield WhatsApp integration: details needed

Hello,

Thank you for the template IDs and sample requests. To connect TB Shield, we need the details below. If you have an API document or a Postman collection that covers them, please share that.

**1. Sending messages**
1. The full address (URL) for sending a template message. We have only `.../REST/directApi/getTemplateList`.
2. How to send the API key and WhatsApp number: the exact header or field names, with one complete sample request.
3. Sample success and error replies. Which field is the message ID, and is it the same ID used in webhook calls?
4. Number format for `to`: `91XXXXXXXXXX` or 10 digits?
5. Sending limits. Also, how do we avoid sending the same message twice if our connection drops before we get your reply?
6. A test (sandbox) option, or how we can limit sending to a few test numbers.
7. The complete API key, shared privately. The one we received is cut short.

**2. Templates**

For each of the 14 templates (`xyz`, `issue`, `call`, `dose`, `message`, `report`, `thanks`, `reminders2`, `reminders3`, `reminder`, `text`, `tpt`, `reach`, `evouchers`):
1. The exact approved wording, showing what each value (value1, value2 …) is for.
2. Approval status, category and languages. Are Tamil and Hindi versions available?
3. Header, footer and buttons, and the reply ID or text we receive when each button is tapped.
4. For `evouchers`: the image types and size allowed, and how long the image link must keep working.

**3. Webhook (your calls to us)**
1. A sample of each call: sent, delivered, read, failed (with error codes), a button reply and a typed reply.
2. **Does each button reply include the ID of the message it answers?** This is essential: family members can share one number, so the number alone does not tell us whose dose the reply is about.
3. How can we confirm that a call is really from you (signature, secret header or fixed IP addresses)? If it is a signature, please give the exact steps and an example.
4. Do you check the URL with a GET request first (as Meta does)? If yes, please send a sample request and the expected reply.
5. What reply do you expect, how quickly, and how often do you retry? Can calls arrive twice or out of order?
6. How is the URL registered, and can test and live use different URLs?

We will share the webhook URL when it can read your format and confirm that calls come from you. Please do not register it before then.

Thank you.
