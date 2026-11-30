
import os

import psycopg
from dotenv import load_dotenv

# Đọc cấu hình từ file .env
load_dotenv()

def get_connection():
    """Tạo kết nối đến PostgreSQL."""

    return psycopg.connect(
        host=os.getenv("DB_HOST"),
        port=os.getenv("DB_PORT"),
        dbname=os.getenv("DB_NAME"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD")
    )


if __name__ == "__main__":
    try:
        with get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database(), version();")
                result = cur.fetchone()

                print("Kết nối PostgreSQL thành công!")
                print("Database:", result[0])
                print("Version:", result[1])

    except Exception as e:
        print("Kết nối thất bại:", e)
