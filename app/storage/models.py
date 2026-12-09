from datetime import datetime, timezone
from sqlalchemy import String, Integer, DateTime, JSON, Text, Numeric, ForeignKey, UniqueConstraint, Index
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
