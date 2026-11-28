from app.database import DATABASE_PATH, init_db


if __name__ == "__main__":
    init_db()
    print(DATABASE_PATH)
