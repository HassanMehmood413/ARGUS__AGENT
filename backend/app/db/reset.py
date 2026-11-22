"""Delete the Argus database file.  Run with ``make db-reset``.

Use it when Argus refuses to start because the file was created by an older
schema version, or to start from an empty incident list.
"""

from __future__ import annotations

import sys

from app.config import get_settings
from app.db.session import reset_db


def main() -> int:
    settings = get_settings()
    try:
        deleted = reset_db(settings)
    except PermissionError as exc:
        print(f"Could not delete the database: {exc}. Stop the Argus server and try again.")
        return 1

    if deleted:
        for path in deleted:
            print(f"Deleted {path}")
    else:
        print(f"Nothing to delete for {settings.database_url}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
