"""Reports a beneficiary already had, uploaded from the MIS with a short title.

They are documents only: they do not create a lab result, change the person's status or start TPT."""
from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models as m
from ..db import get_db
from ..deps import Caller, mis_user
from ..errors import Problem
from ..security import utcnow
from ..services import files
from ..services.common import audit
from ..services.lab import clean_text
from .beneficiaries import get_ben

router = APIRouter(tags=["Documents"])
UUID = r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
MAX_DOCUMENTS = 10
D = m.BeneficiaryDocument


def document_out(db: Session, d: m.BeneficiaryDocument) -> dict:
    by = db.get(m.AppUser, d.uploaded_by) if d.uploaded_by else None
    return {"document_id": d.document_id, "beneficiary_id": d.beneficiary_id, "title": d.title, "mime_type": d.mime_type, "size_bytes": d.size_bytes,
            "uploaded_at": d.uploaded_at, "uploaded_by": by.name if by else None}


def get_document(db: Session, caller: Caller, document_id: int) -> m.BeneficiaryDocument:
    d = db.get(D, document_id)
    if not d or d.is_deleted:
        raise Problem(404, "Document not found.", "not_found")
    get_ben(db, caller, d.beneficiary_id)                  # scope check
    return d


def _sent_before(db: Session, client_uuid: str, beneficiary_id: str) -> m.BeneficiaryDocument | None:
    old = db.scalar(select(D).where(D.client_uuid == client_uuid))
    if old and (old.beneficiary_id != beneficiary_id or old.is_deleted):
        raise Problem(409, "This upload was already used. Choose the file again.", "upload_id_used")
    return old


@router.get("/beneficiaries/{beneficiary_id}/documents", summary="Documents of a beneficiary, newest first")
def list_documents(beneficiary_id: str, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    get_ben(db, caller, beneficiary_id)
    return [document_out(db, d) for d in db.scalars(select(D).where(D.beneficiary_id == beneficiary_id, ~D.is_deleted).order_by(D.uploaded_at.desc(), D.document_id.desc()))]


@router.post("/beneficiaries/{beneficiary_id}/documents", status_code=201, summary="Upload a report the person already has (JPG, PNG or PDF) with a title")
def add_document(beneficiary_id: str, title: str = Form(max_length=200), client_uuid: str = Form(pattern=UUID), file: UploadFile = File(...),
                 caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    """client_uuid is made by the page for each file. If the same upload is sent again, it is stored once."""
    b = get_ben(db, caller, beneficiary_id)
    # one upload at a time for each person, so the limit below cannot be passed by two uploads sent together
    db.scalar(select(m.Beneficiary.beneficiary_id).where(m.Beneficiary.beneficiary_id == beneficiary_id).with_for_update())
    if old := _sent_before(db, client_uuid, beneficiary_id):
        return document_out(db, old) | {"duplicate": True}
    name = clean_text(title, 200) or ""
    if not 3 <= len(name) <= 80:
        raise Problem(422, "Give the document a title of 3 to 80 characters.", "title_length")
    if db.scalar(select(func.count()).select_from(D).where(D.beneficiary_id == beneficiary_id, ~D.is_deleted)) >= MAX_DOCUMENTS:
        raise Problem(409, f"{b.name} already has {MAX_DOCUMENTS} documents. Remove one to add another.", "too_many_files")
    data = file.file.read(files.MAX_UPLOAD + 1)
    if len(data) > files.MAX_UPLOAD:
        raise Problem(413, "The file is larger than 10 MB.", "file_too_large")
    found = files.file_type(data)
    if not found:
        raise Problem(422, "Upload a JPG or PNG picture, or a PDF. The file may be damaged.", "bad_file_type")
    path = files.store(f"documents/{beneficiary_id}", found[1], data)
    try:
        d = D(client_uuid=client_uuid, beneficiary_id=beneficiary_id, title=name, file_path=path, mime_type=found[0], size_bytes=len(data), uploaded_by=caller.user.user_id)
        db.add(d); db.flush()
        audit(db, caller, "Document", f"Uploaded a document ({len(data) // 1024} KB)", "beneficiary", beneficiary_id)
        db.commit()
    except Exception as e:
        db.rollback()
        files.discard(path)                                # no file is left without its record
        if isinstance(e, IntegrityError):
            raise Problem(409, "This upload was already used. Choose the file again.", "upload_id_used")
        raise
    return document_out(db, d)


@router.get("/documents/{document_id}", summary="Open a document", response_class=FileResponse)
def open_document(document_id: int, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    d = get_document(db, caller, document_id)
    path = files.UPLOADS / d.file_path
    if not path.is_file():
        raise Problem(404, "The file of this document is missing. Please tell an administrator.", "file_missing")
    audit(db, caller, "Export", "Opened a document", "beneficiary", d.beneficiary_id); db.commit()
    return FileResponse(path, media_type=d.mime_type, headers={"Content-Disposition": "inline", "Cache-Control": "private, no-store"})


@router.delete("/documents/{document_id}", status_code=204, summary="Remove a document (hidden, not erased)")
def remove_document(document_id: int, caller: Caller = Depends(mis_user), db: Session = Depends(get_db)):
    d = get_document(db, caller, document_id)
    d.is_deleted, d.deleted_by, d.deleted_at = True, caller.user.user_id, utcnow()
    audit(db, caller, "Document", "Removed a document", "beneficiary", d.beneficiary_id); db.commit()
