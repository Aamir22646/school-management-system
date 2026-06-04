import sqlite3

conn = sqlite3.connect('school.db')
cursor = conn.cursor()

try:
    cursor.execute("ALTER TABLE exam_schedules ADD COLUMN term VARCHAR(50) DEFAULT 'Mid Term'")
    print("✅ Added 'term' column")
except Exception as e:
    print(f"⚠️ 'term' column already exists or error: {e}")

try:
    cursor.execute("ALTER TABLE exam_schedules ADD COLUMN time_range VARCHAR(50) DEFAULT '09:00 AM - 12:00 PM'")
    print("✅ Added 'time_range' column")
except Exception as e:
    print(f"⚠️ 'time_range' column already exists or error: {e}")

conn.commit()
conn.close()
print("Migration complete!")