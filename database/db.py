from pathlib import Path
import os
from sqlalchemy import create_engine, Column, Integer, String, DateTime
from sqlalchemy.orm import declarative_base, sessionmaker

# Путь к базе данных в корне проекта
BASE_DIR = Path(__file__).resolve().parent.parent
DATABASE_PATH = Path(os.environ.get("ECOLOGY_DB", str(BASE_DIR / "data_ecology.db")))

# Подключение к SQLite
engine = create_engine(f"sqlite:///{DATABASE_PATH}")

Session = sessionmaker(bind=engine)
Base = declarative_base()


# Таблица с информацией о файлах
class FileRecord(Base):
    __tablename__ = "files"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    extension = Column(String)
    path = Column(String, unique=True, nullable=False)
    size = Column(Integer)
    created = Column(DateTime)
    modified = Column(DateTime)
    sha256 = Column(String)
    owner = Column(String)
    last_access = Column(DateTime)
    category = Column(String, default="general")
    status = Column(String, default="active")
    deletion_requested = Column(String)


# Создание таблицы
def init_db():
    Base.metadata.create_all(engine)
    from sqlalchemy import inspect, text
    with engine.begin() as conn:
        inspector = inspect(conn)
        columns = {c['name'] for c in inspector.get_columns('files')}
        if inspector.has_table('users') and 'deleted_at' not in {
            column['name'] for column in inspector.get_columns('users')
        }:
            conn.execute(text('ALTER TABLE users ADD COLUMN deleted_at DATETIME'))
        for name, definition in {'owner': 'VARCHAR', 'last_access': 'DATETIME', 'category': "VARCHAR DEFAULT 'general'", 'status': "VARCHAR DEFAULT 'active'", 'deletion_requested': 'VARCHAR'}.items():
            if name not in columns:
                conn.execute(text(f'ALTER TABLE files ADD COLUMN {name} {definition}'))


if __name__ == "__main__":
    init_db()
    print("База данных успешно создана!")
