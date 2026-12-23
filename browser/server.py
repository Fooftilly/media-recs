"""Exercise the deployed app with disposable data and no external lookups."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from app import OWNER_PORT, owner_app
from library import Library

if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        # A test can restart its own server on the same library with another startup key.
        library = Library(Path(os.getenv("TEST_LIBRARY") or Path(temp) / "test.sqlite"))
        with library.transaction() as db:
            db.execute("UPDATE settings SET automatic=0")
        uvicorn.run(
            owner_app(library, os.getenv("TEST_OWNER_KEY", "test-owner")),
            host="127.0.0.1",
            port=OWNER_PORT,
        )
