from classifier.duplicate_checker import find_duplicates
from classifier.outdated_checker import find_outdated
from classifier.trivial_checker import find_trivial
from classifier.dark_data_checker import find_dark_data

def run_analysis():
    print("\n АНАЛИЗ ДАННЫХ ")

    print("\n1. ДУБЛИКАТЫ")
    duplicates = find_duplicates()

    print("\n2. УСТАРЕВШИЕ ФАЙЛЫ")
    outdated = find_outdated()

    print("\n3. ТРИВИАЛЬНЫЕ ФАЙЛЫ")
    trivial = find_trivial()

    dark_data = find_dark_data()

    results = {
        "duplicates": duplicates,
        "outdated": outdated,
        "trivial": trivial,
        "dark_data": dark_data,
    }

    print("\nАнализ завершён!")

    return results


if __name__ == "__main__":
    run_analysis()
