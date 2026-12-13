from datetime import datetime, timezone
from sqlalchemy import LargeBinary, String, Integer, DateTime, JSON, Text, Numeric, ForeignKey, UniqueConstraint, Index
from sqlalchemy.dialects.mysql import LONGBLOB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

def utcnow(): return datetime.now(timezone.utc).replace(tzinfo=None)

class Base(DeclarativeBase): pass

class Task(Base):
    __tablename__ = 'tasks'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    month: Mapped[str] = mapped_column(String(7))
    adjustment_version: Mapped[str] = mapped_column(String(200))
    rule_version: Mapped[str] = mapped_column(String(100))
    implementation_version: Mapped[str] = mapped_column(String(40))
    phase: Mapped[str] = mapped_column(String(30), default='queued')
    progress: Mapped[dict] = mapped_column(JSON, default=dict)
    coverage: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

class SourceFile(Base):
    __tablename__ = 'source_files'
    __table_args__ = (UniqueConstraint('task_id', 'role'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'))
    role: Mapped[str] = mapped_column(String(30))
    name: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    path: Mapped[str] = mapped_column(Text)

class Subject(Base):
    __tablename__ = 'subjects'
    __table_args__ = (UniqueConstraint('task_id', 'sheet', 'row'), Index('ix_subject_business', 'task_id', 'code'))
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'))
    sheet: Mapped[str] = mapped_column(String(60))
    row: Mapped[int] = mapped_column(Integer)
    code: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(200))
    cells: Mapped[dict] = mapped_column(JSON)

class Interval(Base):
    __tablename__ = 'intervals'
    __table_args__ = (UniqueConstraint('task_id', 'role', 'sheet', 'row'), Index('ix_interval_key', 'task_id', 'role', 'code', 'settlement_day', 'slot'))
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'))
    role: Mapped[str] = mapped_column(String(30))
    sheet: Mapped[str] = mapped_column(String(60))
    row: Mapped[int] = mapped_column(Integer)
    code: Mapped[str] = mapped_column(String(100))
    settlement_day: Mapped[str] = mapped_column(String(10))
    slot: Mapped[str] = mapped_column(String(30))
    q_da: Mapped[object | None] = mapped_column(Numeric(65, 25))
    q_rt: Mapped[object | None] = mapped_column(Numeric(65, 25))
    p_da: Mapped[object | None] = mapped_column(Numeric(65, 25))
    p_rt: Mapped[object | None] = mapped_column(Numeric(65, 25))
    cells: Mapped[dict] = mapped_column(JSON)

class Result(Base):
    __tablename__ = 'results'
    __table_args__ = (UniqueConstraint('task_id', 'sheet', 'row', 'column', 'check_type'), Index('ix_result_filter', 'task_id', 'rule_id', 'status'))
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'))
    sheet: Mapped[str] = mapped_column(String(60))
    row: Mapped[int] = mapped_column(Integer)
    column: Mapped[str] = mapped_column(String(3))
    code: Mapped[str] = mapped_column(String(100))
    rule_id: Mapped[str] = mapped_column(String(3))
    check_type: Mapped[str] = mapped_column(String(60))
    reported: Mapped[str | None] = mapped_column(Text)
    calculated: Mapped[str | None] = mapped_column(Text)
    reported_numeric: Mapped[object | None] = mapped_column(Numeric(65, 25))
    calculated_numeric: Mapped[object | None] = mapped_column(Numeric(65, 25))
    difference: Mapped[object | None] = mapped_column(Numeric(65, 25))
    unit: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(Text)
    evidence: Mapped[dict] = mapped_column(JSON)

class Review(Base):
    __tablename__ = 'reviews'
    __table_args__ = (UniqueConstraint('task_id', 'request_id'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'))
    result_id: Mapped[int] = mapped_column(ForeignKey('results.id'))
    request_id: Mapped[str] = mapped_column(String(36))
    decision: Mapped[str] = mapped_column(String(40))
    comment: Mapped[str] = mapped_column(Text)
    voucher: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Settlement(Base):
    __tablename__ = 'settlements'
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    month: Mapped[str] = mapped_column(String(7))
    phase: Mapped[str] = mapped_column(String(30), default='load_uploaded')
    load_name: Mapped[str] = mapped_column(String(255))
    load_path: Mapped[str] = mapped_column(Text)
    load_sha256: Mapped[str] = mapped_column(String(64))
    catalog: Mapped[dict] = mapped_column(JSON)
    implementation_version: Mapped[str] = mapped_column(String(40))
    progress: Mapped[dict] = mapped_column(JSON, default=dict)
    diagnostics: Mapped[dict] = mapped_column(JSON, default=dict)
    current_task_id: Mapped[str | None] = mapped_column(ForeignKey('tasks.id'))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class GeneratedSubject(Base):
    __tablename__ = 'generated_subjects'
    __table_args__ = (UniqueConstraint('settlement_id', 'code'),)
    id: Mapped[int] = mapped_column(primary_key=True)
    settlement_id: Mapped[str] = mapped_column(ForeignKey('settlements.id'))
    ordinal: Mapped[int] = mapped_column(Integer)
    code: Mapped[str] = mapped_column(String(100))
    name: Mapped[str] = mapped_column(String(200))
    subject_type: Mapped[str] = mapped_column(String(100))
    cells: Mapped[dict] = mapped_column(JSON)


class SettlementRun(Base):
    __tablename__ = 'settlement_runs'
    __table_args__ = (UniqueConstraint('settlement_id', 'number'),)
    task_id: Mapped[str] = mapped_column(ForeignKey('tasks.id'), primary_key=True)
    settlement_id: Mapped[str] = mapped_column(ForeignKey('settlements.id'))
    number: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TypeApproval(Base):
    """One atomic decision batch for one immutable complete calculation run."""
    __tablename__ = 'type_approvals'
    task_id: Mapped[str] = mapped_column(ForeignKey('settlement_runs.task_id'), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(36), unique=True)
    snapshot: Mapped[str] = mapped_column(String(64))
    decisions: Mapped[dict] = mapped_column(JSON)
    scope: Mapped[dict] = mapped_column(JSON)
    operator: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)

class LoadSnapshot(Base):
    __tablename__ = 'load_snapshots'
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    settlement_id: Mapped[str] = mapped_column(ForeignKey('settlements.id', ondelete='CASCADE'), index=True)
    version: Mapped[int] = mapped_column(Integer)
    records: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    payload: Mapped[bytes] = mapped_column(LargeBinary().with_variant(LONGBLOB(), "mysql"))


class LoadBlock(Base):
    __tablename__ = 'load_blocks'
    __table_args__ = (Index('ix_load_day', 'snapshot', 'code', 'day', 'first'),)
    snapshot: Mapped[str] = mapped_column(ForeignKey('load_snapshots.key', ondelete='CASCADE'),primary_key=True)
    first: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(100))
    day: Mapped[str] = mapped_column(String(10))
    count: Mapped[int] = mapped_column(Integer)
    digest: Mapped[str] = mapped_column(String(64))
    payload: Mapped[bytes] = mapped_column(LargeBinary().with_variant(LONGBLOB(), "mysql"))


class LoadReference(Base):
    __tablename__ = 'load_references'
    task_id: Mapped[str] = mapped_column(ForeignKey('settlement_runs.task_id', ondelete='CASCADE'),primary_key=True)
    snapshot: Mapped[str] = mapped_column(ForeignKey('load_snapshots.key'))
