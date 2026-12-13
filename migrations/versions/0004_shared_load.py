"""Add independent immutable load snapshots. Keep every historical row."""
from alembic import op
from app.storage.models import LoadSnapshot, LoadBlock, LoadReference

revision = '0004'
down_revision = '0003'
tables = (LoadSnapshot, LoadBlock, LoadReference)


def upgrade():
    for model in tables:
        model.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    conn = op.get_bind()
    if any(conn.execute(m.__table__.select().limit(1)).first() for m in tables):
        raise RuntimeError('共享快照仍有数据，请停写并保留兼容读版本')
    for model in reversed(tables):
        model.__table__.drop(conn)
