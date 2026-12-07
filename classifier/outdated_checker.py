
import sys
from pathlib import Path
from datetime import datetime, timedelta

sys.path.append(str(Path(__file__).resolve().parent.parent))

from database.db import Session, FileRecord


OUTDATED_YEARS = 2


def find_outdated():
    session = Session()
    results = []

    try:
        limit_date = datetime.now() - timedelta(days=365 * OUTDATED_YEARS)

        files = (
            session.query(FileRecord)
            .filter(FileRecord.modified < limit_date)
            .order_by(FileRecord.modified)
            .all()
        )

        for file in files:
            results.append({
                "name": file.name,
                "path": file.path,
                "size": file.size,
                "modified": file.modified.strftime("%d.%m.%Y")
            })

        print(f"Найдено кандидатов на устаревание: {len(results)}")

        return results

    finally:
        session.close()


if __name__ == "__main__":
    find_outdated()
