"""Initial MySQL schema; numeric accounting values use exact DECIMAL."""
from alembic import op
import sqlalchemy as sa

revision = '0001'
down_revision = None

def upgrade():
    # Frozen schema is stored separately; later model edits must use a new migration.
    from migrations.schema_0001 import metadata
    metadata.create_all(op.get_bind())

def downgrade():
    from migrations.schema_0001 import metadata
    metadata.drop_all(op.get_bind())
