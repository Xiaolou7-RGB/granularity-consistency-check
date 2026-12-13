"""Small process-local cache of derived JSON. Keys include the saved input facts."""
from collections import OrderedDict
from hashlib import sha256
import json
from threading import Lock

from sqlalchemy import func, select
from app.storage.models import Subject, Result

_cache = OrderedDict()
_lock = Lock()
_size = 0


def signature(session, tid, columns=None):
    # Verify content under this request's consistent read, including out-of-band edits.
    digest = sha256()
    for model in (Subject, Result):
        row = func.json_array(*model.__table__.columns)
        stmt = select(func.sha2(row, 256)).where(model.task_id == tid).order_by(model.id)
        if columns and model is Result:
            stmt = stmt.where(Result.column.in_(columns))
        for token in session.scalars(stmt):
            digest.update(token.encode())
    return digest.digest()


def lookup(key):
    with _lock:
        raw = _cache.get(key)
        if raw is not None:
            _cache.move_to_end(key)
    return json.loads(raw) if raw is not None else None


def remember(key, data):
    global _size
    raw = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()
    with _lock:
        _size += len(raw) - len(_cache.pop(key, b''))
        _cache[key] = raw
        while len(_cache) > 96 or _size > 16 * 1024**2:
            _size -= len(_cache.popitem(last=False)[1])
