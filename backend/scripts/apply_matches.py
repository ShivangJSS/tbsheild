"""Switches on matches from app/data/whatsapp_matches.json on a server, through the same checks as the Templates screen.

  .venv/bin/python scripts/apply_matches.py <signed-off-by> <admin username> <our message> [<our message> ...]

Example: scripts/apply_matches.py "Kedar Dash (InDev), staging trial" itadmin consult_link_patient consult_link_doctor
Only the messages named are changed. Each change is in the activity log under the admin's name."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import select  # noqa: E402

from app import models as m  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.deps import Caller  # noqa: E402
from app.routers.whatsapp import MatchIn, save_match  # noqa: E402
from app.services import whatsapp as wa  # noqa: E402

MATCHES = json.loads((Path(__file__).resolve().parent.parent / "app" / "data" / "whatsapp_matches.json").read_text())


def main(signed_off_by: str, username: str, ours: list[str]) -> int:
    with SessionLocal() as db:
        user = db.scalar(select(m.AppUser).where(m.AppUser.username == username, m.AppUser.status == "Active"))
        if not user or user.role_id != 1:
            print(f"{username} is not an active Super Admin"); return 2
        caller = Caller(user=user, role="Super Admin", audience="web", session_id="script", must_change_password=False, ip="127.0.0.1")
        for template_id in ours:
            theirs, names, buttons = MATCHES[template_id]
            body = MatchIn(provider_name=theirs, approved_body=wa.catalogue()[theirs]["body"], value_names=names, buttons=buttons,
                           is_approved=True, signed_off_by=signed_off_by, is_active=True)
            out = save_match(template_id, "English", body, caller, db)
            print(f"{template_id} -> {out['provider_name']} ({out['provider_template_id']}): {'on' if out['is_active'] else 'off'}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 4: print(__doc__); sys.exit(2)
    sys.exit(main(sys.argv[1], sys.argv[2], sys.argv[3:]))
