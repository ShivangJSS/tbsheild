"""Sends ONE test template to ONE number, to check the connection and see the provider's reply. It never opens the database.

  backend/.venv/bin/python backend/scripts/whatsapp_test_send.py --to 10-DIGIT-NUMBER            shows the request, sends nothing
  backend/.venv/bin/python backend/scripts/whatsapp_test_send.py --to 10-DIGIT-NUMBER --send     sends it, once

Put WHATSAPP_API_URL, WHATSAPP_API_KEY and WHATSAPP_WABA_NUMBER in backend/.env first. WHATSAPP_MODE stays off.
Use only a number whose owner has agreed. For the other templates, give every value in order: --template message --value "Asha"
(evouchers also needs --image https://...). The full message is shown first: READ IT. Some give medical advice. xyz says
"Sorry to hear that. Please visit the health facility immediately.", so always tell the person before you send it."""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from app.config import settings  # noqa: E402
from app.services import whatsapp as wa  # noqa: E402
from app.services.sender import clean_value, fill  # noqa: E402


def hide(text: str) -> str:
    """Hides the key, phone numbers and message IDs (an ID can contain the number in encoded form)."""
    if key := settings.whatsapp_api_key.get_secret_value(): text = text.replace(key, "<key>")
    text = re.sub(r"wamid\.[\w+/=-]+", "wamid.<hidden>", text)
    return re.sub(r"(?<!\d)(?:91)?[6-9]\d{9}(?!\d)", "<number>", text)


def main(argv=None, provider=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--to", required=True, help="10-digit mobile number")
    p.add_argument("--template", default="xyz", choices=list(wa.catalogue()))
    p.add_argument("--value", action="append", default=[], help="one for each {{number}} in the wording, in order")
    p.add_argument("--image", help="public https address of the picture (evouchers only)")
    p.add_argument("--send", action="store_true", help="really send it")
    a = p.parse_args(argv)
    if not re.fullmatch(r"[6-9][0-9]{9}", a.to):
        print(f"Not sent: the number must have 10 digits and start with 6 to 9 (this one has {sum(c.isdigit() for c in a.to)})."); return 2
    t = wa.catalogue()[a.template]
    if len(a.value) != t["values"] or not all(v.strip() for v in a.value):
        print(f"Not sent: {t['name']} needs {t['values']} values, and {len([v for v in a.value if v.strip()])} were given. Wording:\n{t['body']}"); return 2
    if bool(a.image) != (t["header"] == "image") or (a.image and not a.image.startswith("https://")):
        print("Not sent: " + ("this template needs --image with an https address." if t["header"] == "image" else "this template has no picture.")); return 2
    values = [clean_value(v) for v in a.value]
    out = wa.Outgoing(a.to, t["name"], t["id"], t["language"], values, a.image)
    print("Message:\n" + hide(fill(t["body"], values)) + (f"\nButtons: {', '.join(t['buttons'])}" if t["buttons"] else ""))
    print("Request:", hide(json.dumps(wa.DirectApiProvider.body(out))))
    if problems := settings.directapi_problems():
        print("Not ready:", *problems, sep="\n  - "); return 2
    if not a.send:
        print("Nothing was sent. Add --send to send it."); return 0
    try:
        answer = (provider or wa.DirectApiProvider()).post(out)
    except wa.TryLater:
        print("Not sent: could not connect to the provider's address."); return 1
    except httpx.HTTPError as e:
        print(f"Unclear ({type(e).__name__}): it may have been sent. Check the phone before trying again."); return 1
    print(f"The provider answered HTTP {answer.status_code}. This alone does not prove delivery: check the phone.")
    print(hide(answer.text[:3000]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
