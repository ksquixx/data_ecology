from pathlib import Path
import hashlib
from datetime import datetime
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent))

from database.db import Session, FileRecord, init_db


# Путь к тестовому архиву
ARCHIVE_PATH = Path(__file__).parent.parent / "university_archive"


def calculate_sha256(file_path):
    """Вычисляет SHA-256 файла."""
    sha256 = hashlib.sha256()

    with open(file_path, "rb") as file:
        for block in iter(lambda: file.read(4096), b""):
            sha256.update(block)

    return sha256.hexdigest()


def scan_archive():
    """Сканирует архив и собирает метаданные файлов."""

    if not ARCHIVE_PATH.exists():
        print(f"Ошибка: папка не найдена: {ARCHIVE_PATH}")
        return

    files_data = []

    for file_path in ARCHIVE_PATH.rglob("*"):
        if not file_path.is_file():
            continue

        try:
            stat = file_path.stat()

            file_info = {
                "name": file_path.name,
                "extension": file_path.suffix.lower(),
                "path": str(file_path.relative_to(ARCHIVE_PATH)),
                "size": stat.st_size,
                "created": datetime.fromtimestamp(stat.st_ctime),
                "modified": datetime.fromtimestamp(stat.st_mtime),
                "sha256": calculate_sha256(file_path)
            }

            files_data.append(file_info)

        except OSError as error:
            print(f"Не удалось прочитать {file_path}: {error}")

    print(f"\nСканирование завершено!")
    print(f"Найдено файлов: {len(files_data)}\n")

    for file_info in files_data:
        print("-" * 50)
        print(f"Имя: {file_info['name']}")
        print(f"Тип: {file_info['extension'] or 'без расширения'}")
        print(f"Размер: {file_info['size']} байт")
        print(f"Создан: {file_info['created']}")
        print(f"Изменён: {file_info['modified']}")
        print(f"SHA-256: {file_info['sha256']}")

    return files_data

def save_files(files_data):
    init_db()
    session = Session()

    try:
        for file_info in files_data:
            record = session.query(FileRecord).filter_by(
                path=file_info["path"]
            ).first()

            if record:
                for key, value in file_info.items():
                    setattr(record, key, value)
            else:
                session.add(FileRecord(**file_info))

        session.commit()
        print("Данные успешно сохранены в SQLite!")

    except Exception as error:
        session.rollback()
        print(f"Ошибка сохранения: {error}")

    finally:
        session.close()


if __name__ == "__main__":
    files_data = scan_archive()

    if files_data:
        save_files(files_data)