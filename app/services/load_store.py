"""Load evidence blocks. A reference is published only with a complete snapshot."""
from contextlib import contextmanager
from decimal import Decimal
from hashlib import sha256
from itertools import groupby
import json
import zlib

from sqlalchemy import select, func, insert, text
from sqlalchemy.orm import Session, load_only

from app.ingest.excel import fingerprint
from app.storage.models import (LoadSnapshot, LoadBlock, LoadReference, SettlementRun,
                                Settlement, Task, SourceFile, Interval)

VERSION = 3


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), default=str).encode()


def unpack(data, version):
    if version == 3:
        return json.loads(zlib.decompress(data))
    if version not in (1,2):
        raise ValueError('未知负荷快照版本')
    return json.loads(data)


def resolve(session, tid):
    ref = session.get(LoadReference, tid)
    if ref is None:
        return None
    snapshot = session.scalar(select(LoadSnapshot).where(LoadSnapshot.key==ref.snapshot)
                              .options(load_only(LoadSnapshot.settlement_id,LoadSnapshot.version,LoadSnapshot.records)))
    if not snapshot or snapshot.settlement_id != session.get(SettlementRun,tid).settlement_id:
        raise ValueError('负荷快照归属异常')
    return snapshot


def decode(block, version, tid):
    if sha256(block.payload).hexdigest() != block.digest:
        raise ValueError('负荷明细指纹变化')
    rows = unpack(block.payload, version)
    if len(rows) != block.count:
        raise ValueError('负荷明细数量变化')
    for row in rows:
        # Match MySQL binary JSON member order for legacy detail rendering.
        def ordered(obj):
            return {k:obj[k] for k in sorted(obj, key=lambda k:(len(k.encode()),k))}
        row['cells'] = {k:ordered(v) for k,v in ordered(row['cells']).items()}
        row.update(id=row['row'],task_id=tid)
        yield {c.name:row[c.name] for c in Interval.__table__.columns}


def iter_rows(session, tid):
    snap = resolve(session,tid)
    stmt = select(LoadBlock).where(LoadBlock.snapshot==snap.key).order_by(LoadBlock.first)
    for block in session.scalars(stmt.execution_options(yield_per=32)):
        yield from decode(block,snap.version,tid)


def page(session, task, result, offset, limit, *, day=None, original_row=None):
    snap = resolve(session,task.id)
    if snap is None:
        return None
    b = LoadBlock
    query = select(b.first,b.count).where(b.snapshot==snap.key,b.day.startswith(task.month))
    if result.evidence.get('selection',{}).get('scope')!='all':
        query = query.where(b.code==result.code)
    if day is not None:
        query = query.where(b.day==day)
    if original_row is not None:
        first = session.scalar(query.where(b.first<=original_row).order_by(b.first.desc()).limit(1))
        query = query.where(b.first==first)
    total = 0
    wanted = {}
    for first,count in session.execute(query.order_by(b.first)):
        if original_row is not None or (total < offset + limit and total+count > offset):
            wanted[first] = total
        total += count
    items = []
    if wanted:
        stmt = select(b).where(b.snapshot==snap.key,b.first.in_(wanted)).order_by(b.first)
        for block in session.scalars(stmt):
            for i,row in enumerate(decode(block,snap.version,task.id),wanted[block.first]):
                if original_row is not None:
                    if row['row']==original_row: items.append(row)
                elif offset <= i < offset+limit:
                    items.append(row)
    return dict(total=total if original_row is None else len(items),items=items)



class UnorderedRows(Exception):
    pass


class Writer:
    def __init__(self, session, snapshot):
        self.session = session
        self.snapshot = snapshot
        self.last = 0
        self.records = 0

    def add(self, batch):
        blocks = []
        for (code,day), group in groupby(batch, lambda r:(r['code'],r['settlement_day'])):
            rows = []
            for row in group:
                if row['row'] <= self.last:
                    raise UnorderedRows()
                self.last = row['row']
                row.pop('task_id')
                for col in ('q_da','q_rt','p_da','p_rt'):
                    value = row[col]
                    if value is not None:
                        row[col] = str(Decimal(format(value,'.25f'))) if value else '0E-25'
                rows.append(row)
            payload = zlib.compress(encode(rows),level=3)
            self.records += len(rows)
            blocks.append(dict(snapshot=self.snapshot.key,first=rows[0]['row'],code=code,day=day,
                               count=len(rows),payload=payload,digest=sha256(payload).hexdigest()))
        self.session.execute(insert(LoadBlock),blocks)

    def finish(self, payload, records):
        if self.records != records:
            raise ValueError('负荷快照不完整')
        snap = self.snapshot
        snap.records = records
        snap.payload = zlib.compress(payload,level=3)
        snap.digest = signature(self.session,snap)


def signature(session,snap):
    b = LoadBlock
    digest = sha256(snap.payload)
    digest.update(encode([snap.key,snap.version,snap.records]))
    count = 0
    stmt = select(b.first,b.code,b.day,b.count,b.digest,func.sha2(b.payload,256)).where(
        b.snapshot==snap.key).order_by(b.first)
    for first,code,day,n,expected,actual in session.execute(stmt):
        if actual != expected:
            return None
        count += n
        digest.update(encode([first,code,day,n,actual]))
    return digest.hexdigest() if count == snap.records else None


@contextmanager
def publication(engine,tid,paths,catalog,month):
    # All block writes, completed metadata and the first reference commit together.
    with Session(engine) as s:
        relation = s.get(SettlementRun,tid)
        if not relation:
            yield None
            return
        item = s.get(Settlement,relation.settlement_id)
        task = s.get(Task,tid)
        source = s.scalar(select(SourceFile).where(SourceFile.task_id==tid,SourceFile.role=='load'))
        if source.path != item.load_path:
            yield None
            return
        if source.sha256 != item.load_sha256 or fingerprint(paths['load']) != item.load_sha256:
            raise ValueError('负荷输入快照指纹变化')
        key = sha256(encode([VERSION,item.id,item.load_sha256,month,task.implementation_version,
                             json.dumps(catalog,ensure_ascii=False,sort_keys=True)])).hexdigest()
        sid = item.id
    with engine.connect() as conn:
        lock = {'name':'snapshot:'+sid}
        if conn.scalar(text('SELECT GET_LOCK(:name,600)'),lock)!=1:
            raise ValueError('等待负荷快照超时')
        conn.commit()
        try:
            with Session(conn) as s,s.begin():
                snap = s.get(LoadSnapshot,key)
                if snap is not None and (snap.settlement_id!=sid or snap.version!=VERSION
                                         or snap.digest!=signature(s,snap)):
                    # Keep historical data untouched. Go through the full importer.
                    stale = s.get(LoadReference,tid)
                    if stale is not None: s.delete(stale)
                    yield None
                    return
                if snap is None:
                    snap = LoadSnapshot(key=key,settlement_id=sid,version=VERSION,records=0,payload=b'',digest='')
                    s.add(snap)
                    s.flush()
                    yield Writer(s,snap)
                    if not snap.digest or fingerprint(paths['load'])!=source.sha256:
                        raise ValueError('负荷快照校验失败')
                else:
                    yield snap
                    if fingerprint(paths['load'])!=source.sha256:
                        raise ValueError('负荷输入快照指纹变化')
                s.merge(LoadReference(task_id=tid,snapshot=key))
        finally:
            conn.execute(text('SELECT RELEASE_LOCK(:name)'),lock)
