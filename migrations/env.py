from alembic import context
from app.storage.db import engine_for
from app.storage.models import Base

config = context.config
if context.is_offline_mode():
    context.configure(dialect_name='mysql', target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction(): context.run_migrations()
else:
    engine = engine_for(config.attributes.get('database_url'))
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction(): context.run_migrations()
    engine.dispose()
