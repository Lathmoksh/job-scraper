import sqlite3
conn = sqlite3.connect('jobs_tracker.db')
c = conn.cursor()
c.execute("SELECT title, location FROM jobs WHERE company='Apple' LIMIT 20")
for row in c.fetchall():
    print(row)
