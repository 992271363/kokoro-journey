import datetime
from typing import Optional

from sqlalchemy.orm import Session

from db.database import SessionLocal
from db.models import ProcessSession, SyncState

ACCOUNT_KEY = "activityAccount"
LAST_SYNC_AT_KEY = "activityLastSyncAt"
LAST_SYNC_OK_KEY = "activityLastSyncOk"
LAST_SYNC_MESSAGE_KEY = "activityLastSyncMessage"


def _cursor_key(username: str) -> str:
    return f"activityCursor:{username or 'default'}"


def get_value(key: str, default: Optional[str] = None,
              db: Optional[Session] = None) -> Optional[str]:
    own = db is None
    if own:
        db = SessionLocal()
    try:
        row = db.query(SyncState).filter_by(key=key).first()
        return row.value if row is not None else default
    finally:
        if own:
            db.close()


def set_value(key: str, value: Optional[str],
              db: Optional[Session] = None) -> None:
    own = db is None
    if own:
        db = SessionLocal()
    try:
        row = db.query(SyncState).filter_by(key=key).first()
        if row is None:
            row = SyncState(key=key, value=value)
            db.add(row)
        else:
            row.value = value
            row.updated_at = datetime.datetime.now()
        if own:
            db.commit()
    finally:
        if own:
            db.close()


def get_activity_account(db: Optional[Session] = None) -> Optional[str]:
    return get_value(ACCOUNT_KEY, db=db)


def set_activity_account(username: str, db: Optional[Session] = None) -> None:
    set_value(ACCOUNT_KEY, username, db=db)


def get_activity_cursor(username: str, db: Optional[Session] = None) -> int:
    raw = get_value(_cursor_key(username), "0", db=db)
    try:
        return int(raw or 0)
    except (TypeError, ValueError):
        return 0


def set_activity_cursor(username: str, cursor: int,
                       db: Optional[Session] = None) -> None:
    set_value(_cursor_key(username), str(int(cursor)), db=db)


def count_local_sessions(db: Optional[Session] = None) -> int:
    own = db is None
    if own:
        db = SessionLocal()
    try:
        return int(db.query(ProcessSession).count())
    finally:
        if own:
            db.close()


def record_activity_sync_result(ok: bool, message: str) -> None:
    now = datetime.datetime.now().isoformat(timespec="seconds")
    db = SessionLocal()
    try:
        set_value(LAST_SYNC_AT_KEY, now, db=db)
        set_value(LAST_SYNC_OK_KEY, "1" if ok else "0", db=db)
        set_value(LAST_SYNC_MESSAGE_KEY, (message or "")[:500], db=db)
        db.commit()
    finally:
        db.close()


def get_activity_sync_info(db: Optional[Session] = None) -> dict:
    own = db is None
    if own:
        db = SessionLocal()
    try:
        rows = db.query(SyncState).filter(
            SyncState.key.in_([
                LAST_SYNC_AT_KEY,
                LAST_SYNC_OK_KEY,
                LAST_SYNC_MESSAGE_KEY,
            ])
        ).all()
        values = {row.key: row.value for row in rows}
        raw_ok = values.get(LAST_SYNC_OK_KEY)
        return {
            "at": values.get(LAST_SYNC_AT_KEY),
            "ok": None if raw_ok is None else raw_ok == "1",
            "message": values.get(LAST_SYNC_MESSAGE_KEY) or "",
        }
    finally:
        if own:
            db.close()
