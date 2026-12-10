-- TB Shield lab app: local SQLite database (schema version 1).
-- Holds only what ONE lab needs, so the main tasks work without a connection.
-- The app must run "PRAGMA foreign_keys = ON" on every connection; the file is encrypted with SQLCipher.
-- Dates are ISO text (YYYY-MM-DD), times are ISO UTC text, booleans are 0 / 1.
-- sync_status on rows the phone can change:  'synced'  = same as server
--                                             'pending' = changed on the phone, waiting to upload
--                                             'failed'  = server refused it (see outbox.error)

PRAGMA foreign_keys = ON;

-- ------------------------------------------------------------------ reference data (server -> phone)
CREATE TABLE lab_profile (
  lab_id        TEXT PRIMARY KEY,
  name          TEXT NOT NULL,
  district      TEXT,
  phone         TEXT,
  user_id       INTEGER NOT NULL,
  user_name     TEXT NOT NULL,
  username      TEXT NOT NULL
);

CREATE TABLE test_type (
  test_id            TEXT PRIMARY KEY,
  name               TEXT NOT NULL,
  short_name         TEXT NOT NULL,
  test_kind          TEXT NOT NULL CHECK (test_kind IN ('Imaging', 'TB infection')),
  is_skin_test       INTEGER NOT NULL DEFAULT 0 CHECK (is_skin_test IN (0, 1)),
  report_tat_days    INTEGER,
  read_from_hours    INTEGER,
  read_by_hours      INTEGER,
  positive_cutoff_mm REAL
);

CREATE TABLE result_option (
  option_id   INTEGER PRIMARY KEY,           -- same id as the server
  test_id     TEXT NOT NULL REFERENCES test_type (test_id) ON DELETE CASCADE,
  label       TEXT NOT NULL,
  is_positive INTEGER NOT NULL DEFAULT 0 CHECK (is_positive IN (0, 1)),
  sort_order  INTEGER NOT NULL DEFAULT 0,
  UNIQUE (test_id, label)
);

-- Tests this lab is registered for, and its two switches (both ways): "doing now", and "home visit" for the test
CREATE TABLE lab_test (
  test_id     TEXT PRIMARY KEY REFERENCES test_type (test_id) ON DELETE CASCADE,
  doing_now   INTEGER NOT NULL DEFAULT 1 CHECK (doing_now IN (0, 1)),
  home_visit  INTEGER NOT NULL DEFAULT 0 CHECK (home_visit IN (0, 1)),
  updated_at  TEXT NOT NULL,
  sync_status TEXT NOT NULL DEFAULT 'synced' CHECK (sync_status IN ('synced', 'pending', 'failed'))
);

-- ------------------------------------------------------------------ vouchers issued for this lab (server -> phone)
-- Only what the lab may see: no full mobile number, no address, no other test results.
CREATE TABLE voucher (
  voucher_id        TEXT PRIMARY KEY,
  qr_token          TEXT NOT NULL UNIQUE,
  test_id           TEXT NOT NULL REFERENCES test_type (test_id),
  status            TEXT NOT NULL CHECK (status IN ('Issued', 'Report pending', 'Used', 'Expired', 'Cancelled')),
  issued_on         TEXT NOT NULL,
  valid_till        TEXT NOT NULL,
  used_at           TEXT,
  beneficiary_id    TEXT NOT NULL,
  beneficiary_name  TEXT NOT NULL,
  age               INTEGER NOT NULL,
  gender            TEXT NOT NULL CHECK (gender IN ('M', 'F', 'T')),
  mobile_masked     TEXT,
  facility_name     TEXT,
  doctor_name       TEXT,
  index_name        TEXT,
  relation_to_index TEXT,
  condition_text    TEXT,
  ben_type          TEXT,                       -- HHC (household contact) or HR (high-risk)
  visit_mode        TEXT NOT NULL DEFAULT 'Lab' CHECK (visit_mode IN ('Lab', 'Home')),
  visit_on          TEXT,                       -- preferred date of a home visit
  visit_address     TEXT,                       -- these two only while a home visit is still to be made; removed by the app after that
  contact_mobile    TEXT,
  updated_at        TEXT NOT NULL,              -- server time of the last change
  sync_status       TEXT NOT NULL DEFAULT 'synced' CHECK (sync_status IN ('synced', 'pending', 'failed')),
  CHECK (valid_till >= issued_on)
);
CREATE INDEX ix_voucher_status ON voucher (status);
CREATE INDEX ix_voucher_name ON voucher (beneficiary_name);

-- ------------------------------------------------------------------ results entered at this lab (both ways)
CREATE TABLE lab_result (
  client_uuid  TEXT PRIMARY KEY,                -- made on the phone; the server keeps it, so an upload sent twice is applied once
  result_id    INTEGER UNIQUE,                  -- server id, filled after sync
  voucher_id   TEXT NOT NULL UNIQUE REFERENCES voucher (voucher_id) ON DELETE CASCADE,   -- one result per voucher
  option_id    INTEGER REFERENCES result_option (option_id),
  test_done_on TEXT NOT NULL,
  reported_on  TEXT,
  reading_mm   REAL CHECK (reading_mm IS NULL OR reading_mm BETWEEN 0 AND 99),
  remarks      TEXT,
  status       TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Complete', 'Edited')),
  server_files INTEGER NOT NULL DEFAULT 0,       -- files the server already holds for this result
  touched_at   TEXT NOT NULL,                   -- last action on this phone: History shows the newest first
  sync_status  TEXT NOT NULL DEFAULT 'pending' CHECK (sync_status IN ('synced', 'pending', 'failed')),
  CHECK (reported_on IS NULL OR reported_on >= test_done_on),
  CHECK ((status = 'Pending' AND option_id IS NULL) OR (status <> 'Pending' AND option_id IS NOT NULL AND reported_on IS NOT NULL))
);
CREATE INDEX ix_lab_result_status ON lab_result (status, touched_at);

CREATE TABLE result_correction (
  client_uuid    TEXT PRIMARY KEY,
  result_uuid    TEXT NOT NULL REFERENCES lab_result (client_uuid) ON DELETE CASCADE,
  old_option_id  INTEGER NOT NULL REFERENCES result_option (option_id),
  new_option_id  INTEGER NOT NULL REFERENCES result_option (option_id),
  old_reading_mm REAL,
  new_reading_mm REAL,
  reason         TEXT NOT NULL CHECK (length(trim(reason)) > 0),
  corrected_at   TEXT NOT NULL,
  sync_status    TEXT NOT NULL DEFAULT 'pending' CHECK (sync_status IN ('synced', 'pending', 'failed'))
);

-- X-ray images and report PDFs waiting to upload (files stay in the app's private folder)
CREATE TABLE attachment_queue (
  client_uuid TEXT PRIMARY KEY,
  result_uuid TEXT NOT NULL REFERENCES lab_result (client_uuid) ON DELETE CASCADE,
  kind        TEXT NOT NULL CHECK (kind IN ('X-ray image', 'Report PDF')),
  file_path   TEXT NOT NULL,
  mime_type   TEXT NOT NULL,
  size_bytes  INTEGER NOT NULL CHECK (size_bytes > 0),
  created_at  TEXT NOT NULL,
  attempts    INTEGER NOT NULL DEFAULT 0,
  sync_status TEXT NOT NULL DEFAULT 'pending' CHECK (sync_status IN ('synced', 'pending', 'failed'))
);

-- ------------------------------------------------------------------ upload queue and sync bookkeeping
-- Every action taken on the phone, in order. Replayed to POST /lab/sync; the server answers per client_uuid.
CREATE TABLE outbox (
  seq          INTEGER PRIMARY KEY AUTOINCREMENT,   -- order of replay
  client_uuid  TEXT NOT NULL UNIQUE,
  action       TEXT NOT NULL CHECK (action IN ('test_done', 'submit_result', 'correct_result', 'set_test', 'remark')),
  ref_id       TEXT NOT NULL,                       -- voucher_id or test_id
  payload_json TEXT NOT NULL,
  created_at   TEXT NOT NULL,
  attempts     INTEGER NOT NULL DEFAULT 0,
  state        TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'sent', 'failed')),
  error        TEXT
);
CREATE INDEX ix_outbox_state ON outbox (state, seq);

-- A lab user's note on a test that is still waiting (the person did not come, or was not at home). The status does not change.
CREATE TABLE lab_remark (
  client_uuid  TEXT PRIMARY KEY,
  voucher_id   TEXT NOT NULL REFERENCES voucher (voucher_id) ON DELETE CASCADE,
  reason       TEXT NOT NULL CHECK (length(trim(reason)) > 0),
  note         TEXT,
  by_name      TEXT,
  remarked_at  TEXT NOT NULL,
  sync_status  TEXT NOT NULL DEFAULT 'pending' CHECK (sync_status IN ('synced', 'pending', 'failed'))
);
CREATE INDEX ix_lab_remark_voucher ON lab_remark (voucher_id, remarked_at);

CREATE TABLE sync_state (
  id             INTEGER PRIMARY KEY CHECK (id = 1),   -- single row
  server_cursor  TEXT,                                  -- "changes since" value given by the server
  last_synced_at TEXT,
  schema_version INTEGER NOT NULL DEFAULT 1,
  refresh_needed INTEGER NOT NULL DEFAULT 0              -- 1 after an app update that added columns: one full download follows the next normal one
);
INSERT INTO sync_state (id) VALUES (1);
