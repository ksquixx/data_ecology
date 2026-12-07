import csv
import sqlite3
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATABASE_PATH = BASE_DIR / "data_ecology.db"
CSV_PATH = BASE_DIR / "test_metadata.csv"


def main():
    if not DATABASE_PATH.is_file():
        print("База data_ecology.db не найдена.")
        return

    # Сначала читаем и проверяем CSV, затем изменяем базу.
    with CSV_PATH.open(encoding="utf-8-sig", newline="") as file:
        metadata = []

        for row in csv.DictReader(file):
            last_access = datetime.strptime(
                row["simulated_last_access"], "%Y-%m-%d"
            )

            metadata.append((
                row["owner"],
                last_access.isoformat(sep=" "),
                row["relative_path"].replace("\\", "/"),
            ))

    with sqlite3.connect(DATABASE_PATH) as connection:
        connection.execute("BEGIN")

        columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(files)")
        }

        if "owner" not in columns:
            connection.execute(
                "ALTER TABLE files ADD COLUMN owner VARCHAR"
            )

        if "last_access" not in columns:
            connection.execute(
                "ALTER TABLE files ADD COLUMN last_access DATETIME"
            )

        updated = 0

        for owner, last_access, path in metadata:
            cursor = connection.execute(
                """
                UPDATE files
                SET owner = ?, last_access = ?
                WHERE REPLACE(path, char(92), '/') = ?
                """,
                (owner, last_access, path),
            )
            updated += cursor.rowcount

    print(f"Готово. Обновлено записей: {updated}")
    print("Владельцы и даты обращения — моделируемые данные из CSV.")


if __name__ == "__main__":
    main()