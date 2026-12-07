
import sys
from pathlib import Path
from sqlalchemy import func

sys.path.append(str(Path(__file__).resolve().parent.parent))

from database.db import Session, FileRecord


def find_duplicates():
    session = Session()
    results = []

    try:
        groups = (
            session.query(
                FileRecord.sha256,
                func.count(FileRecord.id).label("file_count")
            )
            .group_by(FileRecord.sha256)
            .having(func.count(FileRecord.id) > 1)
            .all()
        )

        for group in groups:
            files = session.query(FileRecord).filter_by(
                sha256=group.sha256
            ).all()

            group_data = {
                "files": [
                    {
                        "name": file.name,
                        "path": file.path,
                        "size": file.size
                    }
                    for file in files
                ],
                "count": len(files)
            }

            results.append(group_data)

        print(f"Найдено групп дубликатов: {len(results)}")

        return results

    finally:
        session.close()


if __name__ == "__main__":
    find_duplicates()
