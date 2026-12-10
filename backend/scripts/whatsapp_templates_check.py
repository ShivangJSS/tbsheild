"""Compares our 14 templates with the provider's own list. It only reads: it cannot send a message or change anything.

  backend/.venv/bin/python backend/scripts/whatsapp_templates_check.py

The list address is the one in the provider's first message (.../REST/directApi/getTemplateList)."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402

from app.config import settings  # noqa: E402
from app.services import whatsapp as wa  # noqa: E402


def differences(listed: list[dict]) -> list[str]:
    out, theirs = [], {t["name"]: t for t in listed if t["id"] in {x["id"] for x in wa.catalogue().values()}}
    for name, ours in wa.catalogue().items():
        t = theirs.get(name)
        if not t:
            out.append(f"{name}: not in the provider's list with our ID"); continue
        parts = {c["type"]: c for c in t["components"]}
        body = parts.get("BODY", {}).get("text", "")
        now = {"id": t["id"], "values": len(set(re.findall(r"\{\{(\d+)\}\}", body))), "header": parts.get("HEADER", {}).get("format", "none").lower(), "language": t["language"],
               "category": t["category"], "status": t["status"], "body": body.replace("\r\n", "\n"), "buttons": [b["text"] for b in parts.get("BUTTONS", {}).get("buttons", [])]}
        out += [f"{name}: {k} has changed" for k, v in now.items() if ours[k] != v]
    return out


def main(client: httpx.Client | None = None) -> int:
    if problems := settings.directapi_problems():
        print("Not ready:", *problems, sep="\n  - "); return 2
    client = client or httpx.Client(timeout=30, follow_redirects=False, trust_env=False)
    try:
        r = client.get(settings.whatsapp_api_url.removesuffix("/message") + "/getTemplateList",
                       headers={"wabaNumber": settings.whatsapp_waba_number, "Key": settings.whatsapp_api_key.get_secret_value()})
        listed = r.json()["data"] if r.status_code == 200 else None
        wrong = differences(listed) if listed is not None else None
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError) as e:
        print(f"Could not read the list ({type(e).__name__})."); return 1
    if wrong is None:
        print(f"Could not read the list (HTTP {r.status_code})."); return 1
    print(*(wrong or [f"All {len(wa.catalogue())} templates match the provider's list."]), sep="\n")
    if extra := sorted({t["name"] for t in listed} - set(wa.catalogue())): print("Also in the provider's list, not used here:", ", ".join(extra))
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
