"""Creates the tables of the incidents. Run once, from the repository root, with the database running:

    python -m api.db.init_db

Running it again is safe: nothing is deleted; a table that already exists only gets the columns it is missing.
"""
from pathlib import Path

from dotenv import load_dotenv

from api.db import storage

SCHEMA_FILE = Path(__file__).with_name("schema.sql")


def create_tables() -> None:
    with storage.connect() as conn:
        conn.execute(SCHEMA_FILE.read_text(encoding="utf-8"))


if __name__ == "__main__":
    load_dotenv()  # DATABASE_URL
    create_tables()
    print("Tables 'incidents' and 'messages' are ready.")
