import logging
import sqlite3
from contextlib import closing

from ..config import DB_PATH, StatusCode


def db_create_tables() -> bool:
    try:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        database = sqlite3.connect(DB_PATH, autocommit=sqlite3.LEGACY_TRANSACTION_CONTROL)
        with closing(database) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS images (
                    id INTEGER PRIMARY KEY,
                    location_id INTEGER NOT NULL,
                    image_path TEXT NOT NULL,
                    captured_at INTEGER NOT NULL DEFAULT 0
                )
                """
            )

            columns = connection.execute("PRAGMA table_info(images)").fetchall()
            if not any(column[1] == "captured_at" for column in columns):
                connection.execute(
                    "ALTER TABLE images ADD COLUMN captured_at INTEGER NOT NULL DEFAULT 0"
                )

    except (OSError, sqlite3.Error):
        logging.getLogger(__name__).exception("Failed to initialize SQLite tables")
        return False

    return True


def db_save_image(location_id: int, image_path: str, captured_at: int = 0) -> bool:
    try:
        with closing(sqlite3.connect(DB_PATH, autocommit=False)) as connection, connection:
            connection.execute(
                "INSERT INTO images (location_id, image_path, captured_at) VALUES (?, ?, ?)",
                (location_id, image_path, captured_at),
            )

    except sqlite3.Error:
        logging.getLogger(__name__).exception("Failed to save image metadata")
        return False

    return True


def db_list_images() -> list[tuple[int, int, int]] | None:
    uri = f"{DB_PATH.absolute().as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            return connection.execute(
                "SELECT id, captured_at, location_id FROM images ORDER BY id"
            ).fetchall()

    except sqlite3.Error:
        logging.getLogger(__name__).exception("Failed to list images")
        return None


def db_get_image_path(image_id: int) -> str | StatusCode | None:
    uri = f"{DB_PATH.absolute().as_uri()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as connection:
            row = connection.execute(
                "SELECT image_path FROM images WHERE id = ?", (image_id,)
            ).fetchone()

    except sqlite3.Error:
        logging.getLogger(__name__).exception("Failed to look up image path")
        return StatusCode.DATABASE_READ_FAILED

    return row[0] if row is not None else None
