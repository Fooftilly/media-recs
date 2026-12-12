"""Exercise the deployed app with disposable data and no external lookups."""

from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from app import OWNER_PORT, owner_app
from library import Library

if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        library = Library(Path(temp) / "test.sqlite")
        with library.transaction() as db:
            db.execute("UPDATE settings SET automatic=0")
        uvicorn.run(owner_app(library, "test-owner"), host="127.0.0.1", port=OWNER_PORT)
