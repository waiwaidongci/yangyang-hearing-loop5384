from sqlalchemy import inspect, text

from src.config.database import Base, engine
from src.models import account, audit, dataset, merge, review, run  # noqa: F401

# Columns added to pre-existing deployments.  ``create_all`` never alters a
# table that already exists, so apply these additive changes explicitly.
_ADDED_COLUMNS = {
    'analysis_runs': {
        'partition': 'JSON NULL',
    },
}


def _upgrade_columns(connection):
    inspector = inspect(connection)
    for table, columns in _ADDED_COLUMNS.items():
        if not inspector.has_table(table):
            continue
        present = {column['name'] for column in inspector.get_columns(table)}
        for name, ddl in columns.items():
            if name not in present:
                connection.execute(text(f'ALTER TABLE {table} ADD COLUMN {name} {ddl}'))


def bootstrap():
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        _upgrade_columns(connection)
