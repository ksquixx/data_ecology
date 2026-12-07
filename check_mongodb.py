from pymongo import MongoClient
from pymongo.errors import PyMongoError

client = MongoClient(
    "mongodb://localhost:27017",
    serverSelectionTimeoutMS=3000,
)

try:
    client.admin.command("ping")
    print("Подключение к MongoDB работает!")
except PyMongoError as error:
    print(f"Не удалось подключиться к MongoDB: {error}")
finally:
    client.close()