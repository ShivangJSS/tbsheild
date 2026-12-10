"""WhatsApp journey: appointments, new message texts and settings, and the time WhatsApp gives for incoming messages. No record is deleted.

Use the downgrade on a local database only.

Revision ID: e6c1b7a93d52
Revises: d4a8f1c26e93
Create Date: 2026-12-01
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = 'e6c1b7a93d52'
down_revision: Union[str, None] = 'd4a8f1c26e93'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

NEW = [   # (id, name, category, text). REACH can change the texts on the Templates screen.
    ("welcome", "Welcome after registration", "Utility", "Dear {{name}}, welcome to REACH Support. You are now registered at {{facility}}. We will send you messages about your tests, visits and treatment here."),
    ("test_done", "Test done, report awaited", "Utility", "Dear {{name}}, your *{{test}}* was done on {{test_date}} at {{lab}}. We will message you when the report is ready."),
    ("voucher_reminder", "Reminder to use an e-voucher", "Utility", "Dear {{name}}, your *{{test}}* at *{{lab}}* (phone {{lab_phone}}) is not done yet. Please go by {{expiry}} and show your QR code. Voucher: {{voucher_id}}."),
    ("voucher_reminder_home", "Reminder of a home visit", "Utility", "Dear {{name}}, *{{lab}}* (phone {{lab_phone}}) is expected to visit you tomorrow for your *{{test}}*. The lab will call you before coming. Please keep your QR code ready. Voucher: {{voucher_id}}."),
    ("appointment_booked", "Visit or call booked", "Utility", "Dear {{name}}, your {{what}} is booked for *{{date}} at {{time}}*. If you need to change it, please contact {{facility}}."),
    ("appointment_changed", "Visit or call changed", "Utility", "Dear {{name}}, your {{what}} has moved to *{{date}} at {{time}}*. If this does not suit you, please contact {{facility}}."),
    ("appointment_cancelled", "Visit or call cancelled", "Utility", "Dear {{name}}, your {{what}} on {{date}} at {{time}} is cancelled. For help, please contact {{facility}}."),
    ("appointment_reminder", "Visit or call reminder", "Utility", "Dear {{name}}, a reminder: your {{what}} is on *{{date}} at {{time}}*. If you need to change it, please contact {{facility}}."),
    ("visit_confirmed", "Clinic visit confirmed", "Utility", "Dear {{name}}, thank you for visiting {{facility}} on {{date}}. Your visit has been recorded."),
    ("dose_repeat", "Second dose reminder on the same day", "Utility", "Hello {{name}}, a second reminder for today's TPT dose (Dose {{dose_no}} of {{total}}). Have you taken it? Please take only one dose today."),
    ("dose_taken_reply", "Answer to: Taken", "Session reply", "Thank you, {{name}}. Dose {{dose_no}} of {{total}} is recorded as taken. {{next}}"),
    ("dose_not_taken_reply", "Answer to: Not taken", "Session reply", "Thank you for telling us, {{name}}. Dose {{dose_no}} is recorded as not taken. Please do not take a double dose. If you have any problem with your medicine, please contact {{facility}}."),
    ("health_checkin", "Health check-in during treatment", "Utility", "Hello {{name}}, how are you feeling on your TB preventive treatment?"),
    ("checkin_well_reply", "Answer to: I am well", "Session reply", "Thank you, {{name}}. We are glad you are well. You can write to us here if you need help."),
    ("call_me_reply", "Answer to: Call me", "Session reply", "Thank you. We have asked the care team to call you."),
    # Replies to typed messages. They have no values, because a number alone does not show who is writing.
    ("reply_menu", "Automatic reply: general", "Session reply", "Thank you for writing to REACH Support. For help, reply with one word: VOUCHER, REPORT, DOSE, VISIT or CALL. If it is urgent, please go to the nearest health facility."),
    ("reply_voucher", "Automatic reply: voucher or lab", "Session reply", "Your e-voucher message names your lab and has your QR code. Show the QR code to the lab before the last date in the message. If you cannot find it, please contact your clinic."),
    ("reply_report", "Automatic reply: report", "Session reply", "We will message you when your report is ready. Please show it to your doctor. If you have waited longer than the lab told you, please contact your clinic."),
    ("reply_dose", "Automatic reply: doses", "Session reply", "To record a dose, please tap a button under that day's dose reminder. A typed message does not change your record. Please do not take a double dose. For questions about your medicine, please contact your clinic."),
    ("reply_visit", "Automatic reply: visit or call date", "Session reply", "The date and time of your visit or call are in the message we sent you. To change them, please contact your clinic."),
    ("reply_unwell", "Automatic reply: unwell", "Session reply", "Sorry to hear that. Please visit the clinic immediately."),
    ("reply_call", "Automatic reply: call request or question", "Session reply", "Thank you. We have asked the care team to call this number."),
    ("reply_call_unknown", "Automatic reply: call request, number not registered", "Session reply", "Thank you. We could not find a registration for this number. Please contact your clinic directly."),
    ("reply_thanks", "Automatic reply: thanks", "Session reply", "You are welcome. You can write to us here at any time."),
    ("reply_media", "Automatic reply: voice, picture or file", "Session reply", "Sorry, we cannot open voice messages, pictures or files here. Please type your message, or reply CALL."),
]
SETTINGS = {"homeVisitLabs": "City Lab, Cell Lab", "repeatReminderHours": "3", "checkInDays": "14"}
OLD_TEXT = "Dear {{name}}, the lab has corrected your *{{test}}* report. Updated result: *{{result}}*. Please ignore the earlier report."
NEW_TEXT = "Dear {{name}}, {{lab}} has corrected your *{{test}}* report (attached). Please ignore the earlier report and show this one to your doctor at {{facility}}."


def _check(table: str, name: str, condition: str) -> None:
    drop = "CONSTRAINT" if op.get_bind().dialect.is_mariadb else "CHECK"
    op.execute(f"ALTER TABLE {table} DROP {drop} ck_{table}_{name}")
    op.create_check_constraint(name, table, condition)


def upgrade() -> None:
    op.create_table(
        "appointment",
        sa.Column("appointment_id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("beneficiary_id", sa.String(10), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("starts_at", sa.DateTime(), nullable=False),
        sa.Column("status", sa.String(10), server_default="Scheduled", nullable=False),
        sa.Column("note", sa.String(160), nullable=True),
        sa.Column("created_by", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("kind IN ('Clinic visit', 'Follow-up call')", name=op.f("ck_appointment_kind")),
        sa.CheckConstraint("status IN ('Scheduled', 'Done', 'Cancelled')", name=op.f("ck_appointment_status")),
        sa.ForeignKeyConstraint(["beneficiary_id"], ["beneficiary.beneficiary_id"], name=op.f("fk_appointment_beneficiary_id"), ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["app_user.user_id"], name=op.f("fk_appointment_created_by"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("appointment_id", name=op.f("pk_appointment")))
    for c in ("beneficiary_id", "created_by", "updated_at"):
        op.create_index(f"ix_appointment_{c}", "appointment", [c])
    op.create_index("ix_appointment_due", "appointment", ["status", "starts_at"])
    op.add_column("whatsapp_incoming", sa.Column("written_at", sa.DateTime(), nullable=True))
    _check("message_log", "recipient", "recipient IN ('beneficiary', 'doctor', 'coordinator', 'writer')")
    _check("provider_template", "header", "header IN ('none', 'qr', 'pdf')")
    db = op.get_bind()
    for i, name, category, body in NEW:
        db.execute(sa.text("INSERT INTO message_template (template_id, name, category, approval_status, languages, body) SELECT :i, :n, :c, 'Pending approval', 'English', :b FROM DUAL "
                           "WHERE NOT EXISTS (SELECT 1 FROM message_template WHERE template_id = :i)"), {"i": i, "n": name, "c": category, "b": body})
    for k, v in SETTINGS.items():
        db.execute(sa.text("INSERT INTO setting (setting_key, value) SELECT :k, :v FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM setting WHERE setting_key = :k)"), {"k": k, "v": v})
    # only if nobody has changed them
    db.execute(sa.text("UPDATE setting SET value = 'REACH Support' WHERE setting_key = 'displayName' AND value = 'REACH TPT Care'"))
    db.execute(sa.text("UPDATE message_template SET body = :new WHERE template_id = 'result_corrected' AND body = :old"), {"new": NEW_TEXT, "old": OLD_TEXT})


def downgrade() -> None:
    db = op.get_bind()
    db.execute(sa.text("DELETE FROM message_log WHERE recipient = 'writer'"))
    db.execute(sa.text("DELETE FROM provider_template WHERE header = 'pdf'"))
    _check("provider_template", "header", "header IN ('none', 'qr')")
    _check("message_log", "recipient", "recipient IN ('beneficiary', 'doctor', 'coordinator')")
    for i, *_ in NEW: db.execute(sa.text("DELETE FROM message_template WHERE template_id = :i"), {"i": i})
    for k in SETTINGS: db.execute(sa.text("DELETE FROM setting WHERE setting_key = :k"), {"k": k})
    db.execute(sa.text("UPDATE message_template SET body = :old WHERE template_id = 'result_corrected' AND body = :new"), {"new": NEW_TEXT, "old": OLD_TEXT})
    op.drop_column("whatsapp_incoming", "written_at")
    op.drop_table("appointment")
