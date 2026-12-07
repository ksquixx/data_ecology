from datetime import datetime, timedelta

from database.db import Session, FileRecord


def find_dark_data(days=365):
    limit_date = datetime.now() - timedelta(days=days)
    session = Session()

    try:
        files = (
            session.query(FileRecord)
            .filter(FileRecord.last_access < limit_date)
            .order_by(FileRecord.last_access)
            .all()
        )

        return [
            {
                "name": file.name,
                "path": file.path,
                "size": file.size,
                "last_access": file.last_access.strftime("%d.%m.%Y"),
            }
            for file in files
        ]
    finally:
        session.close()