# Plan: home visits, existing reports, client clinic list

30 November 2026. **Status: built, tested and live on staging (version 49f265b, lab app 1.2.0).** Home visits are switched off for every lab. Still open: the client's clinic list (decision 1), which labs do home visits (2) and the consent text (4).

**Changed while building:**
- **App update:** the sync cursor is not cleared. The app does a normal sync first, then one full download. Otherwise, vouchers cancelled or moved before the update would have stayed on the phone.
- **Also fixed:** opening the app again right after closing it could show the sign-in page (1.1.1 too). Bulk import skipped a person already registered with the other type.
- **Not done:** the E-Vouchers page has no export today, so there is no visit column to add to one.
- **Existing gap, not changed:** the database has no foreign key from `facility.coordinator_user_id` to `app_user`, although the code defines one.

| # | Request | In short |
|---|---|---|
| 1 | Test at the lab or by home visit | Asked at registration, and chosen per test when the e-voucher is generated. The lab rules, messages and lab app follow the choice |
| 2 | Upload existing reports | "Already has a test report" opens an upload area; each file gets a short title |
| 3 | District and clinic from the client's data | The client's list is loaded; choosing a district shows its clinics; the user's own clinic is filled in |

## 1. How it works today

- **Vouchers:** always one named lab. There is no way to say the test is done at home, and nothing records which labs do home visits.
- **Address:** the database still has `beneficiary.address`, but the field was taken off the form on 25 November at the client's request. A home visit needs an address, so it comes back **only when Home visit is chosen**.
- **Lab privacy:** the lab app gets only a masked mobile number and no address. That is not enough for a home visit.
- **"Already has a test report" is broken:** saving with this option opens `beneficiary.html?id=BEN-…undefined`, because the option has no next page. "Save & add household member" ignores the section 6 choice altogether. Both are fixed under item 2.
- **Uploads:** files can be attached only to a lab result, and only from a registered lab phone. There is nowhere to keep a file for a person without a voucher.
- **District and clinic:** each clinic already belongs to one district (`facility.district_id`), and the form already shows only the chosen district's clinics. Two things are missing:
  - **The client's data.** Staging has 10 clinics, all sample or test data. The files in the project (the 19 and 20 November data sheets and both sets of meeting notes) contain no client list; the sheets name only sample clinics.
  - **A safe default.** The form silently picks the first district and first clinic, so a person can be registered at the wrong one.
- **A user's clinic:** the database and Users API already have `app_user.facility_id`. The Users screen does not show it.

## 2. Database changes

One Alembic migration after `a1c5e7d20b44`. It only adds columns, a table and message templates, so the current server code keeps working on the new database.

| Table | Change | Why |
|---|---|---|
| `beneficiary` | Add `test_location` VARCHAR(4) NULL, check `Lab` / `Home` | The choice made at registration. NULL = not asked (existing people, or no test needed) |
| `beneficiary` | Reuse `address` VARCHAR(200) | No new column |
| `lab_test` | Add `home_visit` BOOLEAN NOT NULL DEFAULT 0 | Kept per lab **and test**: a lab may draw blood at home but not take X-rays there. All start as "no" |
| `voucher` | Add `visit_mode` VARCHAR(4) NOT NULL DEFAULT `Lab`, check `Lab` / `Home` | Existing vouchers become `Lab` |
| `voucher` | Add `visit_address` VARCHAR(200) NULL | A copy of the address, so a later profile change does not alter a booked visit |
| `voucher` | Add `visit_on` DATE NULL | Preferred visit date (optional) |
| `voucher` | Add check: `Home` needs an address; `Lab` has no address or visit date | Stops half-filled home visits |
| `beneficiary_document` | **New table** (below) | Existing reports, kept apart from lab results |
| `facility` | Add `client_code` VARCHAR(30) NULL, unique | The client's own clinic code, so the list can be loaded again without duplicates |
| `message_template` | Add `voucher_issued_home`, `voucher_lab_changed_home`, `voucher_visit_changed` | The current text says "please go to the lab", which is wrong for a home visit |

**No new mapping table for item 3.** One district has many clinics and each clinic has one district; `facility.district_id` already holds exactly that.

**`beneficiary_document`**

| Column | Type | Notes |
|---|---|---|
| `document_id` | INT, auto, primary key | |
| `client_uuid` | VARCHAR(36), unique, not null | A retried upload is stored once |
| `beneficiary_id` | Foreign key, indexed, not null | |
| `title` | VARCHAR(80), not null, not blank | For example "Chest X-ray, Oct 2026" |
| `file_path` | VARCHAR(300), not null | Name made by the server, outside the web folder |
| `mime_type`, `size_bytes` | VARCHAR(40), INT, not null | |
| `uploaded_by`, `uploaded_at` | User (NULL if the user is deleted), time | |
| `is_deleted`, `deleted_by`, `deleted_at` | | Removing a document hides it; it is not erased |

**Phone database (SQLite), version 2 to 3:** add `visit_mode`, `visit_address`, `visit_on` and `contact_mobile` to `voucher`, in both copies of `schema.sql`. The upgrade also clears the sync cursor. Otherwise vouchers already on the phone would not get the new fields, because it downloads only what has changed. Work waiting to be sent must survive the upgrade; this is tested.

## 3. Endpoint changes

All paths are under `/api/v1`. **New** = new endpoint; **Changed** = fields added. New fields are optional with safe defaults, so existing callers and the current app (1.1.1) keep working.

### Item 1: lab or home visit

| Endpoint | Change |
|---|---|
| **Changed** `POST /beneficiaries` | Accepts `test_location`. `Home` needs `address` (at least 10 characters) |
| **Changed** `PATCH /beneficiaries/{id}` | Accepts `test_location` and `address`, so they can be corrected. Vouchers already issued do not change |
| **Changed** `GET /beneficiaries/{id}`, `GET /web/data` | Return the new beneficiary, voucher and lab fields |
| **Changed** `POST /beneficiaries/{id}/vouchers` | Each test accepts `visit_mode` (default `Lab`) and `visit_on`. The request accepts one `visit_address`, or uses the profile address |
| **New** `POST /vouchers/{id}/change-visit` | Switches an **unused** voucher between lab and home (a different lab can be chosen in the same step). Records any lab change, so the old lab's phone drops the voucher, and sends a new message |
| **Changed** `POST /vouchers/{id}/change-lab` | A home-visit voucher can move only to a lab that does home visits for that test. Uses the home-visit message |
| **Changed** `POST /vouchers/{id}/resend` | Sends the message that matches lab or home |
| **Changed** `GET /vouchers`, `GET /vouchers/{id}` | Return the visit fields; the list gets a `visit_mode` filter |
| **Changed** `GET /labs`, `/labs/available`, `/labs/{id}/tests` | Return `home_visit`; `/labs/available` accepts `visit_mode=Home` |
| **Changed** `PUT /labs/{id}/tests/{test}` | Super Admin sets `home_visit`. `doing_now` and `home_visit` can be sent separately, so changing one never resets the other |
| **Changed** `GET /lab/sync`, `POST /lab/vouchers/verify` and the other voucher replies to phones | Add the visit fields, within the privacy rule below |
| **Changed** `GET /imports/template`, `POST /imports` | Two optional columns at the end: "Test at (Lab / Home)" and "Home address". Older filled templates still work |

Server rules, whatever the screen sends:
- `home_visit_not_offered`: this lab does not do home visits for this test.
- `home_address_required`: home visit without an address.
- `bad_visit_date`: the date is before the issue date or after the voucher expires.
- **Unchanged:** one active voucher per test, single use, 15 days, same state, and only the named lab can use it.

**Privacy rule.** The lab gets the address and full mobile number only for **its own home-visit vouchers while they are needed**:
- unused and still valid; or
- for TST and Cy-TB, until the result is submitted, because someone must return after 48–72 hours to read the skin test.

After that, or when a voucher is cancelled, expires or becomes a lab visit, the server stops sending these details and the app removes its copy. Expiry is checked on the phone too, so it works offline. Moved vouchers are already removed at the next sync. The address is never put in messages, the activity log or server logs.

### Item 2: existing reports

| Endpoint | Purpose |
|---|---|
| **New** `POST /beneficiaries/{id}/documents` | One file per request: `file`, `title`, `client_uuid` |
| **New** `GET /beneficiaries/{id}/documents` | List, newest first |
| **New** `GET /documents/{id}` | Opens the file; checks the user's scope and is recorded in the activity log |
| **New** `DELETE /documents/{id}` | Hides the document; audited |

- **Files:** JPG, PNG or PDF, up to 10 MB each and 10 per person. Type is checked from the content, not the file name, with the lab upload's existing check moved into shared code.
- **Request size:** `/documents` needs its own 11 MB limit in `hardening.py`, because the default is 256 KB.
- **Titles:** 3 to 80 characters. They are shown as plain text, never as HTML.
- **If saving fails:** the stored file is removed, so no stray files are left.

### Item 3: district and clinic

| Endpoint | Change |
|---|---|
| **Changed** `GET` / `POST` / `PATCH /facilities` | Include `client_code`; a duplicate code is refused |
| `GET /web/data` | No change. It already sends the districts, clinics and the user's own clinic (`me.facility`) |
| `POST` / `PATCH /users` | No change. They already accept `facility_id`; only the screen needs it |

The client's list is loaded with a one-time script, `backend/scripts/load_facilities.py`, not a new endpoint:
- **Columns:** state, district, clinic name, type (Apex / Satellite), and optionally client code and coordinator name.
- **Check first:** by default it only reports what it would add or change. It saves only with `--apply`, and then all rows or none.
- **Matching:** by client code, otherwise by district and clinic name. Running it twice changes nothing the second time. It stops and reports unclear matches, duplicates, unknown states and possible spelling differences.
- **Safety:** it adds missing districts but never deletes or switches off anything. It lists clinics that are not in the client's file for us to decide on.

## 4. Screens and lab app

**Registration**
- **Lab or home:** "Where will the test be done?" (At the lab / Home visit) appears in section 6 under "Tests – generate e-vouchers". Home visit shows the required address box.
- **Existing reports:** "Already has a test report" shows rows of file + title, with "Add another". At least one is required.
  - The person is saved first, because files need a beneficiary ID, and then each file is uploaded.
  - If an upload fails, the page stays open with the files and offers **Retry**. It never registers the person again.
  - Both save buttons do this. "Save & continue" then opens the person's documents.
- **District and clinic:** if the user has a clinic, its district and clinic are filled in. Otherwise the form shows "Choose…", and a district with only one clinic selects it. The user can still change both.

**Other MIS pages**
- **Generate e-vouchers:** each test has **At the lab / Home visit**, starting with the registration choice. Home visit lists only labs that offer it for that test, and shows the address and preferred date. If no lab does, Home visit is disabled with the reason. One person can have an X-ray at the lab and a blood test at home.
- **Voucher cards and list:** a Home visit label, date and address, "Change lab or visit", a filter and an export column.
- **Profile:** a Documents tab to view, add and remove reports, and an option to edit the test location and address.
- **Master tables:** a Home visit switch per lab and test, and the client clinic code. **Users:** a clinic field.
- **My Tasks:** home visits due, on the preferred date.
- **Hard-coded text:** "go to the lab" wording and the message preview are checked too.

**Lab app 1.2.0 (build 4)**
- A **Home visits** list sorted by date, with the address, a call button and a button that opens maps.
- **At the person's home:** the lab user scans the QR code, checks identity and marks the sample collected, the same steps as at the lab and also offline. For TST and Cy-TB the pending report shows that a second home visit is needed.

**Phones still on 1.1.1** can scan home-visit vouchers but do not show the address. The server cannot tell which phones have updated, because an installed update does not report its new version. So a lab's Home visit switch is turned on only after we confirm its phones have 1.2.0.

## 5. Not included

- **Wish list item 1** (a coordinator sees and registers only for their own clinic). Item 3 fills in the clinic but does **not** restrict anyone. The two share the `facility_id` field, so nothing has to be redone.
- **Reading results from uploaded reports.** An uploaded report is a document only. It does not create a lab result, change the status, count on the dashboard or start TPT. (See decision 3.)
- **Visit time slots, routes, staff assignment and home-visit charges.**

## 6. Order of work

### Stage A: on the development Mac

| Step | Work | Done when |
|---|---|---|
| A1 | Branch `feature/home-visit-reports-facilities`; back up the local database; run the current tests | All 83 current tests pass |
| A2 | Migration and models | Upgrade, downgrade and upgrade again work on a local copy with existing data; row counts and old vouchers are unchanged. (Downgrade is for local use only: it deletes the new data) |
| A3 | Item 3: loader, form defaults, Users and Master tables | Tested with a made-up list, including a second run and bad rows. Loading the real data waits for the client's file |
| A4 | Item 2: document endpoints, registration and profile | File type, size, title, retry, another state's user and failed-upload tests pass |
| A5 | Item 1 server: rules, messages, bulk import, lab data | Tests cover every rule above, what each lab can and cannot see, and 1.1.1 requests |
| A6 | Item 1 screens | Checked in the browser at desktop and phone width, with each role |
| A7 | Lab app 1.2.0 | App tests pass; the upgrade from 1.1.1 is tested on the emulator with unsent work, offline use and phone-data removal. It is built for the local server here |
| A8 | Full run | All server tests and phone-to-server tests pass locally; `security.md`, `lab-app-api.md` and the ERD are updated |
| **Review** | **Kedar tries it on the local site** | **Kedar says go for staging** |

Items 3 and 2 come first because they are smaller and do not depend on item 1.

### Stage B: staging, only after approval

1. **Fix the deploy script first (local change, tested before use).** Today `push_staging.sh` hides a failed migration (`|| true`) and restarts the API anyway. It must stop and leave the API running on its old code in memory, and we then restore the previous files before any restart (the API restarts by itself if it stops).
2. Back up the staging database and uploads, and note the current version (`8aea5ba`).
3. Deploy the server and MIS together. Keep every Home visit switch **off**.
4. Run the 31 staging checks plus new ones for these features, and check in the browser.
5. Build app 1.2.0 for staging, test it and upload it (keeping 1.1.1 as a backup). After confirming a pilot lab's phones have updated, turn on home visits for that lab.
6. Run the clinic loader in check mode and send Kedar the report. Load only after a separate yes. Sample clinics have people linked to them, so none are deleted. Switching any off is a separate decision, and the automated checks that use clinic `F01` must be moved first.

The `/reach/` prototype and the shared root `.htaccess` are not touched.

### Going back

- **Before any home-visit voucher is issued:** put back the `8aea5ba` files and restart. The added columns and tables can stay; do **not** downgrade the database.
- **After home-visit vouchers exist:** turn off the Home visit switches, then change unused home vouchers to lab visits or cancel them. For home skin tests already placed, agree the reading visit with the lab. Only then go back. Otherwise the old code would treat them as lab visits.
- **Lab app:** Android will not install 1.1.1 over 1.2.0. Phones keep 1.2.0, which must also work with the old server (tested in A7), or we send a corrected build with a higher number. Uninstalling loses unsent work.
- **Uploaded reports:** kept on the server; the old code just does not show them.

## 7. Risks

| Risk | What we do |
|---|---|
| Labs see home addresses and full mobile numbers | The privacy rule above, with tests. The consent text must cover it (decision 4) |
| No lab is set up for home visits at launch | All switches start off, so the client's lab list (decision 2) is needed before anyone can use home visits |
| New WhatsApp templates are not approved in time | Messages stay queued on staging today. Before live sending starts, Meta approval (and DLT registration for SMS) is needed |
| Health reports are uploaded by mistake or for the wrong person | Access is checked and recorded, and documents can be hidden. How long they are kept still has to be agreed |
| Wrong clinic list | Check mode, all rows or none, no deletions |

## 8. Decisions and data needed

| # | Question | Suggested answer | Needed before |
|---|---|---|---|
| 1 | **The client's district–clinic list:** please send it (state, district, clinic, Apex/Satellite; client code if there is one). Not found in the project files | – | Loading real data (B6). Building and local testing can start without it |
| 2 | **Which labs do home visits, and for which tests?** In particular, is there a portable X-ray? | Off for every lab and test until the client confirms | Turning on home visits (B5) |
| 3 | Is an uploaded report only a document, or should staff also enter its result (so it changes the status and can lead to TPT)? | Document only for now. Entering outside results is a separate change, because it affects treatment and the dashboard | A4 |
| 4 | Does the consent text cover sharing the address and full mobile number with the lab? | REACH confirms or updates the text. If it changes, we also save a new consent version | Turning on home visits (B5) |
| 5 | Does "pre-filled" mean the user's own clinic is filled in and can still be changed? | Yes. Locking it stays on the wish list | A3 |
| 6 | Show lab / home visit only when "Tests – generate e-vouchers" is chosen? | Yes. It does not apply to the other options | A6 |
