"""Independent five-step workflow; existing tasks and reviews stay unchanged."""
from alembic import op
from app.storage.models import Settlement, GeneratedSubject, SettlementRun, TypeApproval

revision = '0003'
down_revision = '0002'


def upgrade():
    for model in (Settlement, GeneratedSubject, SettlementRun, TypeApproval):
        model.__table__.create(op.get_bind())


def downgrade():
    for model in (TypeApproval, SettlementRun, GeneratedSubject, Settlement):
        model.__table__.drop(op.get_bind())
