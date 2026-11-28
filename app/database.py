import os
from pathlib import Path

from sqlalchemy import URL, create_engine, event, inspect
from sqlalchemy.orm import DeclarativeBase, Session


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = Path(os.environ.get("PORTAL_DATA_DIR", str(ROOT / "data"))).resolve()
DATABASE_PATH = DATA_DIR / "portal.sqlite3"
UPLOAD_DIR = DATA_DIR / "uploads"


class Base(DeclarativeBase):
    pass


engine = create_engine(URL.create("sqlite", database=str(DATABASE_PATH)))


@event.listens_for(engine, "connect")
def enable_foreign_keys(connection, _record):
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.close()
    connection.create_function("casefold", 1, str.casefold)


def get_session():
    with Session(engine) as session:
        yield session


def init_db():
    from app import models  # Registers the models with Base.metadata.

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(exist_ok=True)
    with engine.begin() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        Base.metadata.create_all(connection)
        additions = {
            "users": {
                "group_id": "INTEGER REFERENCES study_groups(id)",
            },
            "materials": {
                "group_id": "INTEGER REFERENCES study_groups(id)",
                "recipient_id": "INTEGER REFERENCES users(id)",
                "submitted_at": "DATETIME",
                "review_note": "TEXT",
            },
        }
        for table, columns in additions.items():
            existing = {column["name"] for column in inspect(connection).get_columns(table)}
            for name, definition in columns.items():
                if name not in existing:
                    connection.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
