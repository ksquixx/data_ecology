"""
Скрипт создаёт:
    university_archive/  - набор тестовых файлов
    test_metadata.csv    - искусственные владельцы и даты последнего обращения

Все данные вымышлены и предназначены только для тестирования.
"""

from pathlib import Path
from datetime import datetime, timedelta
import csv
import os
import random

BASE_DIR = Path(__file__).resolve().parent
ARCHIVE_DIR = BASE_DIR / "university_archive"
METADATA_FILE = BASE_DIR / "test_metadata.csv"

random.seed(42)
TODAY = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)

FOLDERS = [
    "students/schedules",
    "students/applications",
    "students/reports",
    "teachers/materials",
    "teachers/reports",
    "administration/orders",
    "administration/regulations",
    "administration/old_documents",
    "temporary",
    "backups",
]

OWNERS = [
    "Отдел учебной работы",
    "Деканат",
    "Кафедра информатики",
    "Учебно-методический отдел",
    "Архив университета",
]

records = []


def write_file(relative_path: str, content: str, category: str,
               age_days: int, owner: str | None = None) -> None:
    """Создаёт файл и записывает для него тестовые метаданные."""
    path = ARCHIVE_DIR / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")

    modified = TODAY - timedelta(days=age_days)
    timestamp = modified.timestamp()
    os.utime(path, (timestamp, timestamp))

    records.append({
        "relative_path": relative_path.replace("\\", "/"),
        "owner": owner or random.choice(OWNERS),
        "simulated_last_access": (TODAY - timedelta(days=age_days + 3)).date().isoformat(),
        "test_group": category,
    })


def main() -> None:
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    for folder in FOLDERS:
        (ARCHIVE_DIR / folder).mkdir(parents=True, exist_ok=True)

    # 1. Обычные актуальные документы
    for i in range(1, 21):
        write_file(
            f"students/applications/application_{i:02d}.txt",
            f"Заявление студента №{i}\nДемонстрационный текст документа.\n",
            "ordinary",
            random.randint(5, 90),
        )

    for i in range(1, 11):
        write_file(
            f"teachers/materials/material_{i:02d}.txt",
            f"Учебный материал №{i}\nТестовое содержимое для архива вуза.\n",
            "ordinary",
            random.randint(2, 60),
        )

    for i in range(1, 6):
        write_file(
            f"administration/orders/order_{i:02d}.txt",
            f"Приказ №{i}\nУчебный демонстрационный документ.\n",
            "ordinary",
            random.randint(10, 120),
        )

    # 2. Полные дубликаты: содержимое пар совпадает побайтно
    duplicate_pairs = [
        (
            "students/schedules/schedule_2026.txt",
            "backups/schedule_2026_copy.txt",
            "Расписание занятий на 2026 год\nГруппа ИТ-21\nПонедельник: информатика.\n",
        ),
        (
            "students/reports/report_semester.txt",
            "backups/report_semester_backup.txt",
            "Отчёт за учебный семестр\nКоличество студентов: 120\n",
        ),
        (
            "administration/orders/order_12.txt",
            "administration/old_documents/order_12_copy.txt",
            "Приказ №12\nДемонстрационный текст приказа.\n",
        ),
        (
            "teachers/reports/department_report.txt",
            "backups/department_report_copy.txt",
            "Отчёт кафедры\nИтоги учебного года.\n",
        ),
        (
            "students/applications/form_sample.txt",
            "temporary/form_sample_copy.txt",
            "Образец заявления\nФамилия: Иванов\n",
        ),
    ]

    for original, duplicate, content in duplicate_pairs:
        write_file(original, content, "duplicate", 30)
        write_file(duplicate, content, "duplicate", 45)

    # 3. Разные версии документов (не полные дубликаты)
    versions = [
        ("schedule_2024.txt", "Расписание на 2024 год\nВерсия 2024.\n", 700),
        ("schedule_2025.txt", "Расписание на 2025 год\nВерсия 2025.\n", 350),
        ("schedule_2026_version.txt", "Расписание на 2026 год\nВерсия 2026.\n", 20),
    ]
    for filename, content, age in versions:
        write_file(f"students/schedules/{filename}", content, "versions", age)

    # 4. Устаревшие по искусственной дате последнего обращения
    for i in range(1, 11):
        write_file(
            f"administration/old_documents/old_document_{i:02d}.txt",
            f"Старый документ №{i}\nТестовый архив университета.\n",
            "stale_candidate",
            random.randint(500, 1200),
        )

    # 5. Временные и технические файлы
    for i in range(1, 6):
        write_file(
            f"temporary/temp_file_{i:02d}.tmp",
            f"Временные данные {i}\n",
            "temporary",
            random.randint(1, 30),
        )

    for i in range(1, 6):
        write_file(
            f"temporary/system_{i:02d}.log",
            f"2026-01-01 INFO Демонстрационная запись журнала {i}\n",
            "temporary",
            random.randint(1, 100),
        )

    # 6. Пустые файлы
    for i in range(1, 6):
        relative = f"temporary/empty_file_{i:02d}.txt"
        path = ARCHIVE_DIR / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
        modified = TODAY - timedelta(days=random.randint(1, 100))
        os.utime(path, (modified.timestamp(), modified.timestamp()))
        records.append({
            "relative_path": relative,
            "owner": random.choice(OWNERS),
            "simulated_last_access": (TODAY - timedelta(days=random.randint(1, 900))).date().isoformat(),
            "test_group": "empty",
        })

    # 7. Дополнительные файлы разных типов (содержимое корректно для расширения)
    for i in range(1, 6):
        relative = f"students/reports/statistics_{i:02d}.csv"
        content = "department,students,year\nIT,120,2026\nEconomics,95,2026\n"
        write_file(relative, content, "ordinary", random.randint(10, 100))

    for i in range(1, 6):
        relative = f"teachers/materials/config_{i:02d}.json"
        content = '{\n  "document_type": "teaching_material",\n  "demo": true\n}\n'
        write_file(relative, content, "ordinary", random.randint(10, 100))

    # CSV с искусственными метаданными.
    # Владелец и simulated_last_access не являются системными свойствами файла.
    with METADATA_FILE.open("w", newline="", encoding="utf-8-sig") as csvfile:
        fieldnames = [
            "relative_path",
            "owner",
            "simulated_last_access",
            "test_group",
        ]
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(sorted(records, key=lambda item: item["relative_path"]))

    print("Тестовый архив успешно создан.")
    print(f"Папка с файлами: {ARCHIVE_DIR}")
    print(f"Файл дополнительных метаданных: {METADATA_FILE}")
    print(f"Всего файлов: {len(records)}")
    print("Состав: обычные документы, дубликаты, версии, старые кандидаты,")
    print("временные, пустые файлы, CSV и JSON.")
    print("Все данные вымышлены; перед повторным запуском старые тестовые")
    print("файлы будут перезаписаны, но посторонние файлы не удаляются.")


if __name__ == "__main__":
    main()
