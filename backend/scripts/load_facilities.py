"""Loads the client's list of districts and clinics (TPT facilities) from a CSV file.

By default this only CHECKS the file and prints what would change. Nothing is saved without --apply,
and then every row is saved or none. Nothing is ever deleted or switched off.

Run from the backend folder:
  .venv/bin/python scripts/load_facilities.py clinics.csv            (check only)
  .venv/bin/python scripts/load_facilities.py clinics.csv --apply    (save)

Columns (first row, any order): State, District, Clinic name, Type (Apex or Satellite).
Optional columns: Client code, Coordinator name. From Excel: Save As > CSV UTF-8.

A clinic is recognised by its client code. Without a code, it is recognised by its district and name.
Running the same file again changes nothing.
"""
import csv
import difflib
import re
import sys
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import models as m  # noqa: E402
from app.services.common import audit, next_id  # noqa: E402

COLUMNS = {"state": "state", "district": "district", "clinic name": "name", "facility name": "name", "type": "type",
           "client code": "code", "coordinator name": "coordinator"}
NEEDED = ("state", "district", "name", "type")


def clean(value) -> str:
    return " ".join(str(value or "").split())


def key(value) -> str:
    return clean(value).casefold()


def read_rows(path: str) -> tuple[list[dict], list[str]]:
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            table = list(csv.reader(f))
    except (UnicodeDecodeError, csv.Error):
        return [], ["The file cannot be read. In Excel, save it as CSV UTF-8 and try again."]
    if not table:
        return [], ["The file is empty."]
    head = [COLUMNS.get(key(h)) for h in table[0]]
    if missing := [n for n in NEEDED if n not in head]:
        return [], [f"Column missing: {', '.join('clinic name' if n == 'name' else n for n in missing)}."]
    if repeated := {h for h in head if h and head.count(h) > 1}:
        return [], [f"Column given twice: {', '.join(sorted(repeated))}."]
    rows = []
    for line, cells in enumerate(table[1:], start=2):
        if any(clean(c) for c in cells):
            values = dict.fromkeys(("state", "district", "name", "type", "code", "coordinator"), "")
            rows.append({"line": line} | values | {h: clean(c) for h, c in zip(head, cells) if h})
    return rows, [] if rows else ["The file has no clinics."]


def new_district_id(name: str, taken: set[str]) -> str:
    """A short code from the name, such as MAD for Madurai. A number is added if the code is already used."""
    base = (re.sub(r"[^A-Z]", "", name.upper()) or "DST")[:3]
    code, n = base, 2
    while code in taken:
        code, n = f"{base}{n}", n + 1
    return code


def load(db: Session, rows: list[dict]) -> tuple[list[str], list[str], list[str]]:
    """Makes the changes in the open session (the caller saves or undoes them). Returns (changes, problems, clinics not in the file)."""
    changes, problems, matched = [], [], {}
    states = {k: s for s in db.scalars(select(m.State)) for k in (key(s.name), key(s.state_id))}
    districts = {(d.state_id, key(d.name)): d for d in db.scalars(select(m.District))}
    facilities = list(db.scalars(select(m.Facility)))
    seen_codes, seen_names, close_reported = {}, {}, set()
    in_file = {(key(r["district"]), key(r["name"])) for r in rows}      # clinics the file names exactly are not near-duplicates of each other
    for r in rows:
        at = f"Row {r['line']}"
        state, kind = states.get(key(r["state"])), clean(r["type"]).capitalize()
        bad = []
        if not state: bad.append(f"{at}: the state '{r['state']}' is not in the system.")
        if not 2 <= len(r["district"]) <= 60: bad.append(f"{at}: the district name must have 2 to 60 characters.")
        if not 2 <= len(r["name"]) <= 120: bad.append(f"{at}: the clinic name must have 2 to 120 characters.")
        if kind not in m.FACILITY_TYPES: bad.append(f"{at}: the type must be Apex or Satellite, not '{r['type']}'.")
        if len(r["code"]) > 30: bad.append(f"{at}: the client code is longer than 30 characters.")
        if len(r["coordinator"]) > 100: bad.append(f"{at}: the coordinator name is longer than 100 characters.")
        code_key, name_key = key(r["code"]), (key(r["state"]), key(r["district"]), key(r["name"]))
        if code_key and code_key in seen_codes: bad.append(f"{at}: client code {r['code']} is also in row {seen_codes[code_key]}.")
        if name_key in seen_names: bad.append(f"{at}: {r['name']} in {r['district']} is also in row {seen_names[name_key]}.")
        if code_key: seen_codes.setdefault(code_key, r["line"])
        seen_names.setdefault(name_key, r["line"])
        if bad:
            problems += bad
            continue

        d = districts.get((state.state_id, key(r["district"])))
        if not d:
            known = [x.name for (sid, _), x in districts.items() if sid == state.state_id]
            close = difflib.get_close_matches(r["district"].casefold(), [n.casefold() for n in known], n=1, cutoff=0.84)
            mark = (state.state_id, key(r["district"]))
            if close:
                if mark not in close_reported:
                    original = next(n for n in known if n.casefold() == close[0])
                    problems.append(f"{at}: district '{r['district']}' is very close to '{original}', which is already there. Use one spelling.")
                    close_reported.add(mark)
                continue
            d = m.District(district_id=new_district_id(r["district"], set(db.scalars(select(m.District.district_id)))), state_id=state.state_id, name=r["district"])
            db.add(d); db.flush()
            districts[mark] = d
            changes.append(f"Add district {d.name}, {state.name} ({d.district_id})")

        by_code = next((f for f in facilities if code_key and key(f.client_code) == code_key), None)
        by_name = [f for f in facilities if f.district_id == d.district_id and key(f.name) == key(r["name"])]
        if len(by_name) > 1:
            problems.append(f"{at}: more than one clinic is called {r['name']} in {d.name} ({', '.join(f.facility_id for f in by_name)}). Sort this out in Master Tables first.")
            continue
        same_name = by_name[0] if by_name else None
        if by_code and same_name and by_code is not same_name:
            problems.append(f"{at}: client code {r['code']} belongs to {by_code.name} ({by_code.facility_id}), but the name matches {same_name.facility_id}.")
            continue
        if not by_code and same_name and code_key and same_name.client_code and key(same_name.client_code) != code_key:
            problems.append(f"{at}: {same_name.name} ({same_name.facility_id}) already has the client code {same_name.client_code}, not {r['code']}.")
            continue
        f = by_code or same_name
        if f and f.facility_id in matched:
            problems.append(f"{at}: this is the same clinic as row {matched[f.facility_id]} ({f.name}, {f.facility_id}).")
            continue
        if f and by_code and f.district_id != d.district_id:
            # moving a clinic changes who can see its people, so it is never done from a file
            problems.append(f"{at}: {f.name} ({f.facility_id}) is in another district ({db.get(m.District, f.district_id).name}). Moving a clinic is not done by this script.")
            continue
        if not f:
            near = difflib.get_close_matches(key(r["name"]), [key(x.name) for x in facilities if x.district_id == d.district_id and x.facility_id not in matched
                                                                and (key(d.name), key(x.name)) not in in_file], n=1, cutoff=0.9)
            if near and not code_key:
                problems.append(f"{at}: '{r['name']}' is very close to a clinic already in {d.name} ('{next(x.name for x in facilities if key(x.name) == near[0])}'). Use one spelling, or give a client code.")
                continue
            f = m.Facility(facility_id=next_id(db, m.Facility.facility_id, "F", 2), district_id=d.district_id, name=r["name"], facility_type=kind,
                           client_code=r["code"] or None, coordinator_name=r["coordinator"] or None, is_active=True)
            db.add(f); db.flush()
            facilities.append(f)
            changes.append(f"Add clinic {f.name}, {d.name} ({f.facility_id}, {kind})")
        else:
            new = {"name": r["name"], "facility_type": kind} | ({"client_code": r["code"]} if code_key else {}) | ({"coordinator_name": r["coordinator"]} if r["coordinator"] else {})
            for field, value in new.items():
                if (getattr(f, field) or "") != value:
                    changes.append(f"Change {f.facility_id} {field}: '{getattr(f, field) or ''}' -> '{value}'")
                    setattr(f, field, value)
            db.flush()
            if not f.is_active:
                changes.append(f"Note: {f.name} ({f.facility_id}) is switched off and stays off")
        matched[f.facility_id] = r["line"]
    extra = [f"{f.facility_id} {f.name}" + ("" if f.is_active else " (already off)") for f in sorted(facilities, key=lambda x: x.facility_id) if f.facility_id not in matched]
    return changes, problems, extra


def main(argv: list[str]) -> int:
    from app.config import settings
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 1 or any(a not in ("--apply",) for a in argv if a.startswith("--")):
        print(__doc__)
        return 2
    rows, problems = read_rows(args[0])
    changes, extra = [], []
    with Session(create_engine(settings.database_url)) as db:
        if rows:
            changes, problems, extra = load(db, rows)
        save = "--apply" in argv and not problems
        if save:
            real = [c for c in changes if not c.startswith("Note:")]
            if real:
                audit(db, None, "Master tables", f"Loaded the client's clinic list: {len(rows)} rows, {len(real)} changes", user_name="System")
            db.commit()
        else:
            db.rollback()
    print(f"{len(rows)} clinics in the file")
    for title, lines in (("PROBLEMS (nothing is saved until these are fixed)", problems), ("CHANGES", changes), ("In the system but not in this file (left as they are)", extra)):
        if lines:
            print(f"\n{title}")
            for line in lines: print("  " + line)
    print("\n" + ("SAVED" if save else "NOT SAVED: fix the problems above" if problems else "CHECK ONLY: nothing saved. Add --apply to save."))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
