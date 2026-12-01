from sqlalchemy import create_engine, event
from sqlalchemy.dialects.sqlite import insert

from app.models import Base, Plan

PLANS = [
    {"id": 1, "name": "Разовое", "lessons": 1, "days": 7, "price": 1000},
    {"id": 2, "name": "8 занятий", "lessons": 8, "days": 30, "price": 6000},
    {"id": 3, "name": "Безлимит", "lessons": None, "days": 30, "price": 9000},
]


def make_engine(database_url: str):
    engine = create_engine(
        database_url, connect_args={"check_same_thread": False, "timeout": 15}
    )

    @event.listens_for(engine, "connect")
    def configure_sqlite(connection, _):
        # Explicit BEGIN controls transactions consistently across Python versions.
        connection.isolation_level = None
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    @event.listens_for(engine, "begin")
    def begin_transaction(connection):
        statement = (
            "BEGIN IMMEDIATE" if connection.info.get("write_transaction") else "BEGIN"
        )
        connection.exec_driver_sql(statement)

    return engine


def initialize_database(engine):
    # Serialize schema checks, DDL and seeding across application processes.
    with engine.connect() as connection:
        connection.info["write_transaction"] = True
        try:
            with connection.begin():
                Base.metadata.create_all(connection)
                connection.execute(insert(Plan).values(PLANS).on_conflict_do_nothing())
        finally:
            connection.info.pop("write_transaction", None)
