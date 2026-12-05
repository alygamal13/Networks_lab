"""
create_tables.py - builds an empty chat.db.
Owner: Habiba (H1).  Run once from the /server folder:  python create_tables.py
(chat.db is in .gitignore, so every teammate runs this on their own laptop.
The server also does it automatically when it starts.)
"""
import db

if __name__ == "__main__":
    db.init_db()
    print(f"Database ready: {db.DB_PATH}")
