"""Keep numeric results in DECIMAL alongside their exact original text."""
from alembic import op
import sqlalchemy as sa
revision='0002'
down_revision='0001'

def upgrade():
    op.add_column('results',sa.Column('reported_numeric',sa.Numeric(65,25),nullable=True))
    op.add_column('results',sa.Column('calculated_numeric',sa.Numeric(65,25),nullable=True))

def downgrade():
    op.drop_column('results','calculated_numeric')
    op.drop_column('results','reported_numeric')
