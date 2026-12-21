"""TB Shield database (MySQL 8, InnoDB, utf8mb4, all times UTC).

Rules followed in this file:
- every table has a primary key; every reference is a real foreign key
- foreign keys RESTRICT deletes, except pure child rows which CASCADE with their parent
- fixed lists of values (statuses, kinds) are CHECK constraints, kept in the tuples below
- tables the lab app syncs carry updated_at (+ is_deleted); rows created on a phone carry client_uuid
"""
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (BigInteger, Boolean, CheckConstraint, Date, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, Numeric,
                        String, Text, UniqueConstraint, func, text)
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base

# ---------------------------------------------------------------- allowed values
FACILITY_TYPES = ("Apex", "Satellite")
LAB_KINDS = ("Standalone", "In-house")
TEST_KINDS = ("Imaging", "TB infection")
FREQUENCIES = ("Daily", "Weekly")
ROLES = ("Super Admin", "State User", "District User", "Program User", "Lab User")
USER_STATUS = ("Invited", "Active", "Inactive")
APPS = ("Web MIS", "Lab app", "WhatsApp", "System")
CLIENT_APPS = ("Web MIS", "Lab app")
GENDERS = ("M", "F", "T")
BEN_TYPES = ("HHC", "HR")  # household contact / high-risk
BEN_STATUS = ("Enrolled", "Testing", "Report pending", "TBI positive", "On TPT", "Completed", "Not eligible", "Referred for NAAT", "TPT stopped", "Lost to follow-up")
CONSENT_BY = ("Self", "Guardian")
VOUCHER_STATUS = ("Issued", "Report pending", "Used", "Expired", "Cancelled")  # Report pending = test done, report awaited
CHANNELS = ("WhatsApp", "SMS")
VISIT_MODES = ("Lab", "Home")      # where the test is done: the person goes to the lab, or the lab visits the home
RESULT_STATUS = ("Pending", "Complete", "Edited")
ATTACHMENT_KINDS = ("X-ray image", "Report PDF")
TPT_STATUS = ("On treatment", "Completed", "LTFU", "Stopped")
DOSE_STATUS = ("Pending", "Taken", "Missed")
DOSE_VIA = ("WhatsApp", "SMS", "Call", "Web MIS")
CONSULT_STATUS = ("Awaiting doctor", "Awaiting patient", "Scheduled", "Completed", "No-show", "Cancelled")
CALL_OUTCOMES = ("Connected", "No answer", "Busy", "Call back requested")
TASK_STATUS = ("Open", "Done")
TEMPLATE_CATEGORIES = ("Utility", "Authentication", "Session reply", "SMS (DLT)")
TEMPLATE_STATUS = ("Pending approval", "Approved", "Rejected", "Not needed", "DLT registration")
# Held: will never be sent by itself. Unknown: the provider may have it, so it is not sent again. Expired: too late to send.
DELIVERY_STATUS = ("Queued", "Sent", "Delivered", "Read", "Failed", "Held", "Sending", "Unknown", "Expired")
RECIPIENTS = ("beneficiary", "doctor", "coordinator", "writer")      # writer: whoever wrote to us, when we do not know who it is
APPOINTMENT_KINDS = ("Clinic visit", "Follow-up call")
APPOINTMENT_STATUS = ("Scheduled", "Done", "Cancelled")
WHATSAPP_MODES = ("off", "test", "live")
TEMPLATE_HEADERS = ("none", "qr", "pdf")
EVENT_OUTCOMES = ("Applied", "Waiting", "No change", "Task", "Ignored")
SYNC_OUTCOMES = ("Applied", "Duplicate", "Rejected")


def one_of(column: str, values: tuple[str, ...]) -> CheckConstraint:
    """CHECK (column IN (...)) – also allows NULL when the column is nullable."""
    quoted = ", ".join("'" + v.replace("'", "''") + "'" for v in values)
    return CheckConstraint(f"{column} IN ({quoted})", name=column)


def fk(target: str, ondelete: str = "RESTRICT", **kw) -> ForeignKey:
    # Keys never change after creation, so no ON UPDATE action is needed.
    return ForeignKey(target, ondelete=ondelete, **kw)


class Stamps:
    """created_at / updated_at, set by the database."""
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"), nullable=False, index=True)


class SoftDelete:
    is_deleted: Mapped[bool] = mapped_column(Boolean, server_default=text("0"), nullable=False)


# ================================================================ places, facilities, labs
class State(Base):
    __tablename__ = "state"
    state_id: Mapped[str] = mapped_column(String(4), primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)


class District(Base):
    __tablename__ = "district"
    district_id: Mapped[str] = mapped_column(String(6), primary_key=True)
    state_id: Mapped[str] = mapped_column(fk("state.state_id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    __table_args__ = (UniqueConstraint("state_id", "name"),)


class Facility(Base, Stamps):
    __tablename__ = "facility"
    facility_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    district_id: Mapped[str] = mapped_column(fk("district.district_id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    facility_type: Mapped[str] = mapped_column(String(12), nullable=False)
    coordinator_name: Mapped[str | None] = mapped_column(String(100))
    client_code: Mapped[str | None] = mapped_column(String(30), unique=True)      # the client's own code for this clinic, used when their list is loaded again
    # facility <-> app_user point at each other, so this key is added after both tables exist
    coordinator_user_id: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL", use_alter=True), index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("1"), nullable=False)
    __table_args__ = (one_of("facility_type", FACILITY_TYPES),)


class Doctor(Base, Stamps):
    __tablename__ = "doctor"
    doctor_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    facility_id: Mapped[str] = mapped_column(fk("facility.facility_id"), nullable=False, index=True)
    user_id: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"), index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    mobile: Mapped[str | None] = mapped_column(String(10))
    specialty: Mapped[str | None] = mapped_column(String(60))
    registration_no: Mapped[str | None] = mapped_column(String(30))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("1"), nullable=False)
    __table_args__ = (CheckConstraint("mobile IS NULL OR mobile REGEXP '^[6-9][0-9]{9}$'", name="mobile_format"),)


class Lab(Base, Stamps):
    __tablename__ = "lab"
    lab_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    district_id: Mapped[str] = mapped_column(fk("district.district_id"), nullable=False, index=True)
    facility_id: Mapped[str | None] = mapped_column(fk("facility.facility_id"), index=True)  # set for an in-house lab
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    lab_kind: Mapped[str] = mapped_column(String(12), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(10))
    address: Mapped[str | None] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("1"), nullable=False)
    __table_args__ = (one_of("lab_kind", LAB_KINDS),)


# ================================================================ tests and regimens
class RiskCondition(Base):
    __tablename__ = "risk_condition"
    condition_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(60), unique=True, nullable=False)


class Regimen(Base):
    __tablename__ = "regimen"
    regimen_id: Mapped[str] = mapped_column(String(6), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    frequency: Mapped[str] = mapped_column(String(8), nullable=False)
    total_doses: Mapped[int] = mapped_column(Integer, nullable=False)
    dose_interval_days: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_text: Mapped[str | None] = mapped_column(String(30))
    completion_rule: Mapped[str | None] = mapped_column(String(160))
    ltfu_rule: Mapped[str | None] = mapped_column(String(160))
    target_group: Mapped[str | None] = mapped_column(String(160))
    __table_args__ = (one_of("frequency", FREQUENCIES), CheckConstraint("total_doses > 0 AND dose_interval_days > 0", name="positive_doses"))


class TestType(Base):
    __tablename__ = "test_type"
    test_id: Mapped[str] = mapped_column(String(6), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    short_name: Mapped[str] = mapped_column(String(10), nullable=False)
    test_kind: Mapped[str] = mapped_column(String(14), nullable=False)
    is_skin_test: Mapped[bool] = mapped_column(Boolean, server_default=text("0"), nullable=False)
    report_tat_days: Mapped[int | None] = mapped_column(Integer)       # CXR 2, IGRA 3
    read_from_hours: Mapped[int | None] = mapped_column(Integer)       # skin tests: 48
    read_by_hours: Mapped[int | None] = mapped_column(Integer)         # skin tests: 72
    positive_cutoff_mm: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    __table_args__ = (one_of("test_kind", TEST_KINDS),)


class TestResultOption(Base):
    __tablename__ = "test_result_option"
    option_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    test_id: Mapped[str] = mapped_column(fk("test_type.test_id"), nullable=False)
    label: Mapped[str] = mapped_column(String(60), nullable=False)
    is_positive: Mapped[bool] = mapped_column(Boolean, server_default=text("0"), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    __table_args__ = (UniqueConstraint("test_id", "label"),)


class LabTest(Base, Stamps):
    """Which tests a lab is registered for, and which it is doing now (the switch in TB Shield)."""
    __tablename__ = "lab_test"
    lab_id: Mapped[str] = mapped_column(fk("lab.lab_id", ondelete="CASCADE"), primary_key=True)
    test_id: Mapped[str] = mapped_column(fk("test_type.test_id"), primary_key=True)
    doing_now: Mapped[bool] = mapped_column(Boolean, server_default=text("1"), nullable=False)
    home_visit: Mapped[bool] = mapped_column(Boolean, server_default=text("0"), nullable=False)    # this lab does this test at the person's home
    changed_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"))


# ================================================================ users, sign-in, audit
class Role(Base):
    __tablename__ = "role"
    role_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    __table_args__ = (one_of("name", ROLES),)


class AppUser(Base, Stamps):
    __tablename__ = "app_user"
    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role_id: Mapped[int] = mapped_column(fk("role.role_id"), nullable=False, index=True)
    username: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    must_change_password: Mapped[bool] = mapped_column(Boolean, server_default=text("1"), nullable=False)
    failed_attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    mobile: Mapped[str | None] = mapped_column(String(10), unique=True)
    organisation: Mapped[str | None] = mapped_column(String(80))
    # scope: State User -> one state; District User -> one district; Program User -> one facility (fallback state); Lab User -> one lab
    scope_state_id: Mapped[str | None] = mapped_column(fk("state.state_id"), index=True)
    scope_district_id: Mapped[str | None] = mapped_column(fk("district.district_id"), index=True)
    facility_id: Mapped[str | None] = mapped_column(fk("facility.facility_id"), index=True)
    lab_id: Mapped[str | None] = mapped_column(fk("lab.lab_id"), index=True)
    status: Mapped[str] = mapped_column(String(10), server_default="Active", nullable=False)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime)
    __table_args__ = (
        one_of("status", USER_STATUS),
        CheckConstraint("username REGEXP '^[a-z0-9._-]{3,40}$'", name="username_format"),
        CheckConstraint("mobile IS NULL OR mobile REGEXP '^[6-9][0-9]{9}$'", name="mobile_format"),
    )


class Device(Base, Stamps):
    """A phone registered by a lab user. Requests from the app are signed with this phone's key."""
    __tablename__ = "device"
    device_id: Mapped[str] = mapped_column(String(36), primary_key=True)  # UUID made on the phone
    user_id: Mapped[int] = mapped_column(fk("app_user.user_id", ondelete="CASCADE"), nullable=False, index=True)
    lab_id: Mapped[str] = mapped_column(fk("lab.lab_id"), nullable=False, index=True)
    public_key: Mapped[str] = mapped_column(Text, nullable=False)
    platform: Mapped[str | None] = mapped_column(String(20))
    model: Mapped[str | None] = mapped_column(String(80))
    app_version: Mapped[str | None] = mapped_column(String(20))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)


class DeviceNonce(Base):
    """The one-time number of each signed request from a phone, kept for a few minutes so the same request cannot be sent twice,
    also across a restart of the service. Rows older than the time window are removed."""
    __tablename__ = "device_nonce"
    device_id: Mapped[str] = mapped_column(fk("device.device_id", ondelete="CASCADE"), primary_key=True)
    nonce: Mapped[str] = mapped_column(String(64), primary_key=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)


class AuthSession(Base):
    """One signed-in session. Only the hash of the refresh token is stored."""
    __tablename__ = "auth_session"
    session_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(fk("app_user.user_id", ondelete="CASCADE"), nullable=False, index=True)
    device_id: Mapped[str | None] = mapped_column(fk("device.device_id", ondelete="CASCADE"), index=True)
    app: Mapped[str] = mapped_column(String(10), nullable=False)
    refresh_token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    previous_token_hash: Mapped[str | None] = mapped_column(String(64), index=True)  # reuse of an old token revokes the session
    ip_address: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(200))
    issued_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime)
    __table_args__ = (one_of("app", CLIENT_APPS),)


class PasswordReset(Base):
    """A temporary password set by a Super Admin."""
    __tablename__ = "password_reset"
    reset_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(fk("app_user.user_id", ondelete="CASCADE"), nullable=False, index=True)
    issued_by: Mapped[int] = mapped_column(fk("app_user.user_id"), nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime)


class ActivityLog(Base):
    __tablename__ = "activity_log"
    activity_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"), index=True)
    user_name: Mapped[str | None] = mapped_column(String(100))  # kept as text so the log survives a deleted user
    role_name: Mapped[str | None] = mapped_column(String(40))
    at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False, index=True)
    app: Mapped[str] = mapped_column(String(10), nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(45))
    action: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    detail: Mapped[str | None] = mapped_column(String(300))
    ref_type: Mapped[str | None] = mapped_column(String(30))
    ref_id: Mapped[str | None] = mapped_column(String(40))
    __table_args__ = (one_of("app", APPS), Index("ix_activity_log_ref", "ref_type", "ref_id"))


class Setting(Base):
    __tablename__ = "setting"
    setting_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(String(200), nullable=False)
    updated_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"))
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=text("CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"), nullable=False)


# ================================================================ beneficiary and consent
class IndexPatient(Base, Stamps):
    __tablename__ = "index_patient"
    index_patient_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    nikshay_id: Mapped[str] = mapped_column(String(12), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    facility_id: Mapped[str] = mapped_column(fk("facility.facility_id"), nullable=False, index=True)
    __table_args__ = (CheckConstraint("nikshay_id REGEXP '^[0-9]{6,12}$'", name="nikshay_digits"),)


class ImportBatch(Base):
    __tablename__ = "import_batch"
    import_batch_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uploaded_by: Mapped[int] = mapped_column(fk("app_user.user_id"), nullable=False, index=True)
    file_name: Mapped[str] = mapped_column(String(120), nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    rows_total: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    rows_imported: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    rows_rejected: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime)
    rows_json: Mapped[str | None] = mapped_column(Text(16_000_000))  # validated rows kept until commit


class Beneficiary(Base, Stamps, SoftDelete):
    __tablename__ = "beneficiary"
    beneficiary_id: Mapped[str] = mapped_column(String(10), primary_key=True)  # BEN-0001
    facility_id: Mapped[str] = mapped_column(fk("facility.facility_id"), nullable=False, index=True)
    index_patient_id: Mapped[int | None] = mapped_column(fk("index_patient.index_patient_id"), index=True)
    import_batch_id: Mapped[int | None] = mapped_column(fk("import_batch.import_batch_id", ondelete="SET NULL"), index=True)
    registered_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"), index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    age: Mapped[int] = mapped_column(Integer, nullable=False)
    gender: Mapped[str] = mapped_column(String(1), nullable=False)
    mobile: Mapped[str] = mapped_column(String(10), nullable=False)
    whatsapp_no: Mapped[str | None] = mapped_column(String(10))
    language: Mapped[str] = mapped_column(String(20), server_default="English", nullable=False)
    ben_type: Mapped[str] = mapped_column(String(3), nullable=False)
    relation_to_index: Mapped[str | None] = mapped_column(String(40))
    own_nikshay_id: Mapped[str | None] = mapped_column(String(12))
    symptoms: Mapped[str | None] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20), server_default="Enrolled", nullable=False, index=True)
    enrolled_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    address: Mapped[str | None] = mapped_column(String(200))                   # asked only when a test is to be done at home
    test_location: Mapped[str | None] = mapped_column(String(4))               # choice made at registration; NULL = not asked
    __table_args__ = (
        one_of("gender", GENDERS), one_of("ben_type", BEN_TYPES), one_of("status", BEN_STATUS), one_of("test_location", VISIT_MODES),
        CheckConstraint("age BETWEEN 0 AND 120", name="age_range"),
        CheckConstraint("mobile REGEXP '^[6-9][0-9]{9}$'", name="mobile_format"),
        CheckConstraint("whatsapp_no IS NULL OR whatsapp_no REGEXP '^[6-9][0-9]{9}$'", name="whatsapp_format"),
        # tester rule: the same name with the same mobile number is registered only once per type
        # (25 Nov 2026: a household contact may also be registered as a high-risk individual)
        UniqueConstraint("name", "mobile", "ben_type", name="uq_beneficiary_name_mobile_type"),
        Index("ix_beneficiary_mobile", "mobile"),
    )


class BeneficiaryCondition(Base):
    __tablename__ = "beneficiary_condition"
    beneficiary_id: Mapped[str] = mapped_column(fk("beneficiary.beneficiary_id", ondelete="CASCADE"), primary_key=True)
    condition_id: Mapped[int] = mapped_column(fk("risk_condition.condition_id"), primary_key=True)


class BeneficiaryDocument(Base):
    """A report the person already had (done elsewhere), kept with a short title. It is not a lab result."""
    __tablename__ = "beneficiary_document"
    document_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_uuid: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)      # the same upload sent twice is stored once
    beneficiary_id: Mapped[str] = mapped_column(fk("beneficiary.beneficiary_id"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(80), nullable=False)
    file_path: Mapped[str] = mapped_column(String(300), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(40), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"), index=True)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, server_default=text("0"), nullable=False)
    deleted_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"), index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)
    __table_args__ = (CheckConstraint("CHAR_LENGTH(TRIM(title)) > 0", name="title_given"),)


class Consent(Base):
    __tablename__ = "consent"
    consent_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    beneficiary_id: Mapped[str] = mapped_column(fk("beneficiary.beneficiary_id", ondelete="CASCADE"), nullable=False, index=True)
    given_by: Mapped[str] = mapped_column(String(8), nullable=False)
    guardian_name: Mapped[str | None] = mapped_column(String(100))
    consent_text_version: Mapped[str] = mapped_column(String(10), nullable=False)
    given_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    recorded_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"))
    # guardian_name is optional: the approved registration form records that a guardian consented, not always who
    __table_args__ = (one_of("given_by", CONSENT_BY),)


# ================================================================ e-vouchers and lab results
class Voucher(Base, Stamps):
    """One voucher = one test for one beneficiary at one named lab. Used once."""
    __tablename__ = "voucher"
    voucher_id: Mapped[str] = mapped_column(String(12), primary_key=True)  # VCH-26-0101
    beneficiary_id: Mapped[str] = mapped_column(fk("beneficiary.beneficiary_id"), nullable=False, index=True)
    test_id: Mapped[str] = mapped_column(fk("test_type.test_id"), nullable=False, index=True)
    lab_id: Mapped[str] = mapped_column(String(8), nullable=False)
    issued_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"), index=True)
    qr_token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    issued_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    valid_till: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(16), server_default="Issued", nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(8), server_default="WhatsApp", nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime)
    used_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"))
    cancelled_reason: Mapped[str | None] = mapped_column(String(160))
    advised_by: Mapped[str | None] = mapped_column(String(100))                 # the doctor who advised the test
    repeat_reason: Mapped[str | None] = mapped_column(String(160))              # why the test is being repeated
    issuing_facility_id: Mapped[str | None] = mapped_column(fk("facility.facility_id"))   # when issued at a facility other than the person's own
    visit_mode: Mapped[str] = mapped_column(String(4), server_default="Lab", nullable=False)
    visit_address: Mapped[str | None] = mapped_column(String(200))             # copied when the voucher is issued, so a later profile change does not move a booked visit
    visit_on: Mapped[date | None] = mapped_column(Date)                        # preferred date of the home visit
    __table_args__ = (
        one_of("status", VOUCHER_STATUS), one_of("channel", CHANNELS), one_of("visit_mode", VISIT_MODES),
        CheckConstraint("(visit_mode = 'Lab' AND visit_address IS NULL AND visit_on IS NULL) OR "
                        "(visit_mode = 'Home' AND visit_address IS NOT NULL AND CHAR_LENGTH(TRIM(visit_address)) > 0)", name="home_visit_details"),
        CheckConstraint("valid_till >= issued_on", name="valid_after_issue"),
        # the lab must be registered for the voucher's test (lab_test is the list of lab + test pairs)
        ForeignKeyConstraint(["lab_id", "test_id"], ["lab_test.lab_id", "lab_test.test_id"], name="fk_voucher_lab_test", ondelete="RESTRICT"),
        Index("ix_voucher_lab_status", "lab_id", "status"),
    )


class VoucherLabChange(Base):
    __tablename__ = "voucher_lab_change"
    change_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    voucher_id: Mapped[str] = mapped_column(fk("voucher.voucher_id", ondelete="CASCADE"), nullable=False, index=True)
    from_lab_id: Mapped[str] = mapped_column(fk("lab.lab_id"), nullable=False)
    to_lab_id: Mapped[str] = mapped_column(fk("lab.lab_id"), nullable=False)
    changed_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"))
    changed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(160))
    __table_args__ = (CheckConstraint("from_lab_id <> to_lab_id", name="different_lab"),)


class LabResult(Base, Stamps):
    """Created when the lab marks the test done (Pending); filled when the report is submitted (Complete)."""
    __tablename__ = "lab_result"
    result_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_uuid: Mapped[str | None] = mapped_column(String(36), unique=True)  # set when created offline on a phone
    voucher_id: Mapped[str] = mapped_column(fk("voucher.voucher_id"), unique=True, nullable=False)
    lab_id: Mapped[str] = mapped_column(fk("lab.lab_id"), nullable=False, index=True)
    entered_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"))
    option_id: Mapped[int | None] = mapped_column(fk("test_result_option.option_id"))
    test_done_on: Mapped[date] = mapped_column(Date, nullable=False)
    reported_on: Mapped[date | None] = mapped_column(Date)
    reading_mm: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    remarks: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(10), server_default="Pending", nullable=False, index=True)
    __table_args__ = (
        one_of("status", RESULT_STATUS),
        CheckConstraint("reported_on IS NULL OR reported_on >= test_done_on", name="report_after_test"),
        CheckConstraint("reading_mm IS NULL OR reading_mm BETWEEN 0 AND 99", name="reading_range"),
        # a result needs an outcome unless it is still pending
        CheckConstraint("(status = 'Pending' AND option_id IS NULL) OR (status <> 'Pending' AND option_id IS NOT NULL AND reported_on IS NOT NULL)", name="outcome_when_reported"),
    )


class ResultAttachment(Base):
    __tablename__ = "result_attachment"
    attachment_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_uuid: Mapped[str | None] = mapped_column(String(36), unique=True)
    result_id: Mapped[int] = mapped_column(fk("lab_result.result_id", ondelete="CASCADE"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(12), nullable=False)
    file_path: Mapped[str] = mapped_column(String(300), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(40), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    __table_args__ = (one_of("kind", ATTACHMENT_KINDS),)


class ResultCorrection(Base):
    __tablename__ = "result_correction"
    correction_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_uuid: Mapped[str | None] = mapped_column(String(36), unique=True)
    result_id: Mapped[int] = mapped_column(fk("lab_result.result_id", ondelete="CASCADE"), nullable=False, index=True)
    old_option_id: Mapped[int] = mapped_column(fk("test_result_option.option_id"), nullable=False)
    new_option_id: Mapped[int] = mapped_column(fk("test_result_option.option_id"), nullable=False)
    old_reading_mm: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    new_reading_mm: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    reason: Mapped[str] = mapped_column(String(200), nullable=False)
    kept_previous: Mapped[bool] = mapped_column(Boolean, server_default=text("0"), nullable=False)
    corrected_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"))
    corrected_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    __table_args__ = (CheckConstraint("CHAR_LENGTH(TRIM(reason)) > 0", name="reason_given"),)


class LabRemark(Base):
    """A lab user's note on a test that is still waiting: the person did not come back, or was not at home. The voucher's status does not change."""
    __tablename__ = "lab_remark"
    remark_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    client_uuid: Mapped[str | None] = mapped_column(String(36), unique=True)      # the phone's own id, so a repeated upload adds nothing
    voucher_id: Mapped[str] = mapped_column(fk("voucher.voucher_id", ondelete="CASCADE"), nullable=False, index=True)
    lab_id: Mapped[str] = mapped_column(fk("lab.lab_id"), nullable=False, index=True)
    reason: Mapped[str] = mapped_column(String(60), nullable=False)
    note: Mapped[str | None] = mapped_column(String(300))
    remarked_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"))
    remarked_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    __table_args__ = (CheckConstraint("CHAR_LENGTH(TRIM(reason)) > 0", name="remark_reason_given"),)


class SyncReceipt(Base):
    """Every action uploaded by a phone, by its client_uuid, so a repeated upload is ignored."""
    __tablename__ = "sync_receipt"
    client_uuid: Mapped[str] = mapped_column(String(36), primary_key=True)
    device_id: Mapped[str | None] = mapped_column(fk("device.device_id", ondelete="SET NULL"), index=True)
    user_id: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(30), nullable=False)
    ref_id: Mapped[str | None] = mapped_column(String(40))
    outcome: Mapped[str] = mapped_column(String(10), nullable=False)
    code: Mapped[str | None] = mapped_column(String(30))       # why it was refused, in the app's own terms (already_used, expired ...)
    message: Mapped[str | None] = mapped_column(String(200))
    client_time: Mapped[datetime | None] = mapped_column(DateTime)
    received_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    __table_args__ = (one_of("outcome", SYNC_OUTCOMES),)


# ================================================================ teleconsultation and prescription
class Teleconsult(Base, Stamps):
    __tablename__ = "teleconsult"
    consult_id: Mapped[str] = mapped_column(String(10), primary_key=True)  # TC-0012
    beneficiary_id: Mapped[str] = mapped_column(fk("beneficiary.beneficiary_id"), nullable=False, index=True)
    doctor_id: Mapped[str] = mapped_column(fk("doctor.doctor_id"), nullable=False, index=True)
    coordinator_user_id: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"), index=True)
    coordinator_name: Mapped[str | None] = mapped_column(String(100))
    reason: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(20), server_default="Awaiting doctor", nullable=False, index=True)
    slot_minutes: Mapped[int] = mapped_column(Integer, server_default=text("15"), nullable=False)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    meet_link: Mapped[str | None] = mapped_column(String(120))
    duration_min: Mapped[int | None] = mapped_column(Integer)
    summary: Mapped[str | None] = mapped_column(Text)
    is_recorded: Mapped[bool] = mapped_column(Boolean, server_default=text("0"), nullable=False)
    __table_args__ = (one_of("status", CONSULT_STATUS), CheckConstraint("slot_minutes BETWEEN 5 AND 120", name="slot_length"))


class ConsultSlot(Base):
    __tablename__ = "consult_slot"
    slot_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    consult_id: Mapped[str] = mapped_column(fk("teleconsult.consult_id", ondelete="CASCADE"), nullable=False)
    proposed_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    is_chosen: Mapped[bool] = mapped_column(Boolean, server_default=text("0"), nullable=False)
    __table_args__ = (UniqueConstraint("consult_id", "proposed_at"),)


class ConsultEvent(Base):
    __tablename__ = "consult_event"
    event_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    consult_id: Mapped[str] = mapped_column(fk("teleconsult.consult_id", ondelete="CASCADE"), nullable=False, index=True)
    at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    by_name: Mapped[str | None] = mapped_column(String(100))
    kind: Mapped[str | None] = mapped_column(String(30))
    text: Mapped[str] = mapped_column(String(300), nullable=False)


class Prescription(Base, Stamps):
    __tablename__ = "prescription"
    prescription_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    consult_id: Mapped[str] = mapped_column(fk("teleconsult.consult_id"), unique=True, nullable=False)
    regimen_id: Mapped[str | None] = mapped_column(fk("regimen.regimen_id"))
    rx_no: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    weight_kg: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    medicines_json: Mapped[str] = mapped_column(Text, nullable=False)  # [[medicine, dose, frequency, duration], ...]
    advice_json: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str | None] = mapped_column(Text)
    signed_by: Mapped[str | None] = mapped_column(fk("doctor.doctor_id"))
    signed_at: Mapped[datetime | None] = mapped_column(DateTime)
    __table_args__ = (CheckConstraint("weight_kg IS NULL OR weight_kg BETWEEN 1 AND 300", name="weight_range"),)


# ================================================================ TPT course and adherence
class TptCourse(Base, Stamps):
    __tablename__ = "tpt_course"
    course_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    beneficiary_id: Mapped[str] = mapped_column(fk("beneficiary.beneficiary_id"), nullable=False, index=True)
    regimen_id: Mapped[str] = mapped_column(fk("regimen.regimen_id"), nullable=False)
    doctor_id: Mapped[str | None] = mapped_column(fk("doctor.doctor_id"))
    prescription_id: Mapped[int | None] = mapped_column(fk("prescription.prescription_id", ondelete="SET NULL"))
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(14), server_default="On treatment", nullable=False, index=True)
    outcome: Mapped[str | None] = mapped_column(String(80))                      # the outcome chosen when the course ended
    outcome_remarks: Mapped[str | None] = mapped_column(String(300))
    reminder_time: Mapped[str | None] = mapped_column(String(5))                 # HH:MM preferred by the beneficiary
    decision_basis: Mapped[str | None] = mapped_column(String(200))
    assessment_json: Mapped[str | None] = mapped_column(Text)                    # pre-treatment assessment ticks, as recorded
    __table_args__ = (one_of("status", TPT_STATUS), CheckConstraint("end_date IS NULL OR end_date >= start_date", name="end_after_start"))


class DoseLog(Base):
    __tablename__ = "dose_log"
    dose_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    course_id: Mapped[int] = mapped_column(fk("tpt_course.course_id", ondelete="CASCADE"), nullable=False)
    dose_no: Mapped[int] = mapped_column(Integer, nullable=False)
    due_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(8), server_default="Pending", nullable=False, index=True)
    reported_via: Mapped[str | None] = mapped_column(String(8))
    reported_at: Mapped[datetime | None] = mapped_column(DateTime)
    taken_on: Mapped[date | None] = mapped_column(Date)
    reason_not_taken: Mapped[str | None] = mapped_column(String(120))
    side_effect: Mapped[str | None] = mapped_column(String(120))
    __table_args__ = (one_of("status", DOSE_STATUS), one_of("reported_via", DOSE_VIA), UniqueConstraint("course_id", "dose_no"), CheckConstraint("dose_no > 0", name="dose_no_positive"))


# ================================================================ calls, tasks, messages
class CallLog(Base):
    __tablename__ = "call_log"
    call_id: Mapped[str] = mapped_column(String(10), primary_key=True)  # CL-0041
    beneficiary_id: Mapped[str] = mapped_column(fk("beneficiary.beneficiary_id"), nullable=False, index=True)
    called_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"), index=True)
    caller_name: Mapped[str | None] = mapped_column(String(100))
    reason: Mapped[str] = mapped_column(String(80), nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, index=True)
    duration_secs: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    is_recorded: Mapped[bool] = mapped_column(Boolean, server_default=text("0"), nullable=False)
    recording_path: Mapped[str | None] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(Text)
    follow_up_on: Mapped[date | None] = mapped_column(Date)
    __table_args__ = (one_of("outcome", CALL_OUTCOMES), CheckConstraint("duration_secs >= 0", name="duration_positive"))


class Task(Base, Stamps):
    __tablename__ = "task"
    task_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    assigned_to: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"), index=True)
    facility_id: Mapped[str | None] = mapped_column(fk("facility.facility_id"), index=True)
    beneficiary_id: Mapped[str | None] = mapped_column(fk("beneficiary.beneficiary_id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(6), server_default="Open", nullable=False)
    ref_type: Mapped[str | None] = mapped_column(String(30))
    ref_id: Mapped[str | None] = mapped_column(String(40))
    __table_args__ = (one_of("status", TASK_STATUS),)


class MessageTemplate(Base, Stamps):
    __tablename__ = "message_template"
    template_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(16), nullable=False)
    approval_status: Mapped[str] = mapped_column(String(20), server_default="Pending approval", nullable=False)
    languages: Mapped[str | None] = mapped_column(String(60))
    body: Mapped[str] = mapped_column(Text, nullable=False)
    buttons: Mapped[str | None] = mapped_column(String(200))
    __table_args__ = (one_of("category", TEMPLATE_CATEGORIES), one_of("approval_status", TEMPLATE_STATUS))


class MessageLog(Base):
    __tablename__ = "message_log"
    message_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    template_id: Mapped[str | None] = mapped_column(fk("message_template.template_id", ondelete="SET NULL"), index=True)
    beneficiary_id: Mapped[str | None] = mapped_column(fk("beneficiary.beneficiary_id", ondelete="SET NULL"), index=True)
    recipient_mobile: Mapped[str] = mapped_column(String(10), nullable=False)
    channel: Mapped[str] = mapped_column(String(8), nullable=False)
    language: Mapped[str | None] = mapped_column(String(20))
    body: Mapped[str | None] = mapped_column(Text)
    ref_type: Mapped[str | None] = mapped_column(String(30))
    ref_id: Mapped[str | None] = mapped_column(String(40))
    provider_message_id: Mapped[str | None] = mapped_column(String(80), unique=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False, index=True)
    delivery_status: Mapped[str] = mapped_column(String(10), server_default="Queued", nullable=False)
    recipient: Mapped[str] = mapped_column(String(12), server_default="beneficiary", nullable=False)
    params_json: Mapped[str | None] = mapped_column(Text)                      # the separate values; the provider needs them one by one
    dose_id: Mapped[int | None] = mapped_column(fk("dose_log.dose_id", ondelete="SET NULL"), index=True)   # exactly which dose this is about, so a reply can never be counted for another person
    auto_key: Mapped[str | None] = mapped_column(String(80), unique=True)      # set on automatic reminders: each is made only once
    send_after: Mapped[datetime | None] = mapped_column(DateTime)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime)
    sent_to_provider_at: Mapped[datetime | None] = mapped_column(DateTime)
    error_code: Mapped[str | None] = mapped_column(String(60))
    buttons_json: Mapped[str | None] = mapped_column(Text)                     # what each button meant when this message was sent
    __table_args__ = (one_of("channel", CHANNELS), one_of("delivery_status", DELIVERY_STATUS), one_of("recipient", RECIPIENTS),
                      Index("ix_message_log_ref", "ref_type", "ref_id"), Index("ix_message_log_to_send", "delivery_status", "send_after"))


class SenderState(Base):
    """One row: the mode the sender last ran in. When the mode changes, everything still queued is held."""
    __tablename__ = "sender_state"
    sender_state_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    mode: Mapped[str] = mapped_column(String(4), server_default="off", nullable=False)
    changed_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    __table_args__ = (one_of("mode", WHATSAPP_MODES),)


class ProviderTemplate(Base, Stamps):
    """Which approved WhatsApp template one of our messages uses, in one language. Checked by people; off until signed off."""
    __tablename__ = "provider_template"
    template_id: Mapped[str] = mapped_column(fk("message_template.template_id", ondelete="CASCADE"), primary_key=True)
    language: Mapped[str] = mapped_column(String(20), primary_key=True)
    provider_name: Mapped[str] = mapped_column(String(60), nullable=False)
    provider_template_id: Mapped[str] = mapped_column(String(40), nullable=False)
    approved_body: Mapped[str] = mapped_column(Text, nullable=False)           # the approved wording, with {{1}}, {{2}} ...
    value_names_json: Mapped[str] = mapped_column(Text, nullable=False)        # our value for {{1}}, {{2}} ...
    buttons_json: Mapped[str | None] = mapped_column(Text)                     # {"the provider's button ID": "what it means"}
    header: Mapped[str] = mapped_column(String(6), server_default="none", nullable=False)
    is_approved: Mapped[bool] = mapped_column(Boolean, server_default=text("0"), nullable=False)
    signed_off_by: Mapped[str | None] = mapped_column(String(100))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=text("0"), nullable=False)
    updated_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"), index=True)
    __table_args__ = (one_of("header", TEMPLATE_HEADERS), CheckConstraint("is_active = 0 OR (is_approved = 1 AND signed_off_by IS NOT NULL)", name="active_needs_sign_off"))


class WebhookEvent(Base):
    """Each update from the provider, once. It holds no message text and no phone number (those are in WhatsappIncoming)."""
    __tablename__ = "webhook_event"
    webhook_event_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    event_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)     # fingerprint: the same event again is ignored
    kind: Mapped[str] = mapped_column(String(10), nullable=False)
    provider_message_id: Mapped[str | None] = mapped_column(String(80), index=True)
    status: Mapped[str | None] = mapped_column(String(10))
    error_code: Mapped[str | None] = mapped_column(String(60))
    outcome: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    received_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    __table_args__ = (one_of("outcome", EVENT_OUTCOMES),)


class WhatsappIncoming(Base):
    """One message that someone sent us. The person is set only if it answers a message we sent them: family members share phones.
    The words are kept only if WHATSAPP_SAVE_TEXT is on; which of our buttons was tapped is always kept. Pictures, voice and files are never fetched."""
    __tablename__ = "whatsapp_incoming"
    incoming_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    webhook_event_id: Mapped[int] = mapped_column(fk("webhook_event.webhook_event_id", ondelete="CASCADE"), unique=True, nullable=False)
    provider_message_id: Mapped[str | None] = mapped_column(String(80))         # WhatsApp's ID of this message, to trace it with the provider. Never shown
    message_id: Mapped[int | None] = mapped_column(fk("message_log.message_id", ondelete="SET NULL"), index=True)          # our message that it answers
    beneficiary_id: Mapped[str | None] = mapped_column(fk("beneficiary.beneficiary_id", ondelete="SET NULL"), index=True)
    mobile: Mapped[str | None] = mapped_column(String(10), index=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)               # text, button, image, audio ...
    body: Mapped[str | None] = mapped_column(Text)
    # What the tapped button means (taken, not_taken, ...), when it is a button under a message of ours. One of our own fixed answers,
    # not the person's words, so it is kept whether or not the words are saved.
    action: Mapped[str | None] = mapped_column(String(20))
    received_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False, index=True)
    written_at: Mapped[datetime | None] = mapped_column(DateTime)               # the time WhatsApp gives: the 24 hours for ordinary messages start here


class Appointment(Base, Stamps):
    """A clinic visit or a follow-up call at an agreed time. Video consultations have their own table."""
    __tablename__ = "appointment"
    appointment_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    beneficiary_id: Mapped[str] = mapped_column(fk("beneficiary.beneficiary_id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    status: Mapped[str] = mapped_column(String(10), server_default="Scheduled", nullable=False)
    note: Mapped[str | None] = mapped_column(String(160))                       # for staff only: never put in a message
    created_by: Mapped[int | None] = mapped_column(fk("app_user.user_id", ondelete="SET NULL"), index=True)
    __table_args__ = (one_of("kind", APPOINTMENT_KINDS), one_of("status", APPOINTMENT_STATUS), Index("ix_appointment_due", "status", "starts_at"))


class MediaLink(Base):
    """A short-lived link with which WhatsApp fetches one QR picture or one report. Only a hash of the link is kept."""
    __tablename__ = "media_link"
    link_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    voucher_id: Mapped[str] = mapped_column(fk("voucher.voucher_id", ondelete="CASCADE"), nullable=False, index=True)
    message_id: Mapped[int] = mapped_column(fk("message_log.message_id", ondelete="CASCADE"), nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime)
