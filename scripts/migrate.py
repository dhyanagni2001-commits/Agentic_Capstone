"""Apply Postgres migrations in lexical order."""

import os
from pathlib import Path


def main() -> None:
    import psycopg

    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        for path in sorted(Path("migrations").glob("*.sql")):
            connection.execute(path.read_text())
            print(f"applied {path.name}")


if __name__ == "__main__":
    main()
