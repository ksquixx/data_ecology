
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent))

from database.db import Session, FileRecord


TRIVIAL_EXTENSIONS = {".tmp", ".log"}
TRIVIAL_NAMES = {"temp", "draft", "test", "backup"}


def find_trivial():
    session = Session()
    results = []

    try:
        files = session.query(FileRecord).all()

        for file in files:
            name = Path(file.name).stem.lower()

            if (
                file.size == 0
                or file.extension.lower() in TRIVIAL_EXTENSIONS
                or name in TRIVIAL_NAMES
                or any(name.startswith(prefix + "_") for prefix in TRIVIAL_NAMES)
            ):
                results.append({
                    "name": file.name,
                    "path": file.path,
                    "size": file.size,
                    "extension": file.extension
                })

        print(f"Найдено тривиальных файлов: {len(results)}")

        return results

    finally:
        session.close()


if __name__ == "__main__":
    find_trivial()
