from datetime import datetime, timezone

from pymongo import MongoClient
from pymongo.errors import PyMongoError


def save_analysis(results, stats):
    client = MongoClient(
        "mongodb://localhost:27017",
        serverSelectionTimeoutMS=3000,
        connectTimeoutMS=3000,
        socketTimeoutMS=3000,
    )

    try:
        collection = client["data_ecology"]["analysis_history"]

        document = {
            "created_at": datetime.now(timezone.utc),
            "total_files": stats["total_files"],
            "total_size_mb": stats["total_size"],
            "counts": {
                "duplicate_groups": len(results["duplicates"]),
                "outdated": len(results["outdated"]),
                "trivial": len(results["trivial"]),
                "dark_data": len(results["dark_data"]),
            },
            "results": results,
        }

        collection.insert_one(document)
        return True

    except PyMongoError:
        return False

    finally:
        client.close()



def get_analysis_history():
    client = MongoClient(
        "mongodb://localhost:27017",
        serverSelectionTimeoutMS=3000,
        connectTimeoutMS=3000,
        socketTimeoutMS=3000,
        tz_aware=True,
    )

    try:
        collection = client["data_ecology"]["analysis_history"]

        history = list(
            collection.find(
                {},
                {
                    "created_at": 1,
                    "total_files": 1,
                    "counts": 1,
                },
            )
            .sort([("created_at", -1), ("_id", -1)])
            .limit(50)
        )

        return history, None

    except PyMongoError:
        return [], "История недоступна. Проверьте подключение к MongoDB."

    finally:
        client.close()