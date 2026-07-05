"""
All persistent state lives in a single SQLite file.
Simple schema, no ORM - easy to inspect with `sqlite3 data/jarvis.db`.
"""
import sqlite3
import json
from datetime import date, datetime
from contextlib import contextmanager
from config import DB_PATH


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS profile (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            mode TEXT DEFAULT 'work',           -- 'work', 'school', or 'both'
            meal_times TEXT DEFAULT '["08:00","13:00","19:00"]',
            checkin_time TEXT DEFAULT '22:00',
            morning_time TEXT DEFAULT '06:30',
            context_notes TEXT DEFAULT '',        -- free text: life context for the AI
            age INTEGER, weight_kg REAL, height_cm REAL, sex TEXT, activity_level TEXT,
            tdee INTEGER, daily_calorie_target INTEGER
        );

        CREATE TABLE IF NOT EXISTS goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            category TEXT,                       -- e.g. 'health','certification','amok','reading'
            status TEXT DEFAULT 'active',        -- active, done, paused
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            time TEXT NOT NULL,                  -- HH:MM
            recurrence TEXT DEFAULT 'daily',     -- daily, weekdays, once, weekly
            day_of_week TEXT,                    -- for 'weekly': mon,tue,wed,thu,fri,sat,sun
            event_date TEXT,                     -- for 'once': YYYY-MM-DD (e.g. exam date)
            mode TEXT DEFAULT 'both',            -- work, school, both
            goal_id INTEGER,
            active INTEGER DEFAULT 1,
            created_at TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (goal_id) REFERENCES goals(id)
        );

        CREATE TABLE IF NOT EXISTS weight_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            log_date TEXT NOT NULL,
            weight_kg REAL NOT NULL,
            note TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS chat_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            role TEXT NOT NULL,        -- 'user' or 'assistant'
            content TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS task_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_id INTEGER,
            log_date TEXT NOT NULL,              -- YYYY-MM-DD
            status TEXT DEFAULT 'pending',       -- pending, done, skipped, missed
            evidence_type TEXT,                  -- photo, text, none
            evidence_ref TEXT,                   -- telegram file_id or text
            note TEXT,
            ai_feedback TEXT,
            logged_at TEXT,
            FOREIGN KEY (task_id) REFERENCES tasks(id)
        );

        CREATE TABLE IF NOT EXISTS meal_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            log_date TEXT NOT NULL,
            slot TEXT NOT NULL,                  -- e.g. '08:00'
            description TEXT,
            photo_ref TEXT,
            calories INTEGER,
            skipped INTEGER DEFAULT 0,
            logged_at TEXT
        );

        CREATE TABLE IF NOT EXISTS checkins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            log_date TEXT NOT NULL,
            summary TEXT,
            ai_response TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS pending_prompts (
            -- tracks "what is the user currently replying to" so a photo/text
            -- sent to the bot gets matched to the right task or meal slot
            id INTEGER PRIMARY KEY CHECK (id = 1),
            kind TEXT,        -- 'task' or 'meal'
            ref_id INTEGER,   -- task_id or meal slot index
            ref_label TEXT,
            set_at TEXT
        );
        """)
        conn.execute("INSERT OR IGNORE INTO profile (id) VALUES (1)")


# ---------- profile ----------

def get_profile():
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM profile WHERE id=1").fetchone()
        return dict(row)


def set_mode(mode: str):
    with get_conn() as conn:
        conn.execute("UPDATE profile SET mode=? WHERE id=1", (mode,))


def set_meal_times(times: list):
    with get_conn() as conn:
        conn.execute("UPDATE profile SET meal_times=? WHERE id=1", (json.dumps(times),))


def set_checkin_time(t: str):
    with get_conn() as conn:
        conn.execute("UPDATE profile SET checkin_time=? WHERE id=1", (t,))


def add_context_note(note: str):
    with get_conn() as conn:
        row = conn.execute("SELECT context_notes FROM profile WHERE id=1").fetchone()
        current = row["context_notes"] or ""
        updated = (current + "\n" + note).strip()
        conn.execute("UPDATE profile SET context_notes=? WHERE id=1", (updated,))


# ---------- goals ----------

def add_goal(title, category=None):
    with get_conn() as conn:
        cur = conn.execute("INSERT INTO goals (title, category) VALUES (?, ?)", (title, category))
        return cur.lastrowid


def list_goals(active_only=True):
    with get_conn() as conn:
        q = "SELECT * FROM goals"
        if active_only:
            q += " WHERE status='active'"
        return [dict(r) for r in conn.execute(q).fetchall()]


def set_goal_status(goal_id, status):
    with get_conn() as conn:
        conn.execute("UPDATE goals SET status=? WHERE id=?", (status, goal_id))


# ---------- tasks ----------

def add_task(title, time, recurrence="daily", mode="both", goal_id=None, day_of_week=None, event_date=None):
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO tasks (title, time, recurrence, mode, goal_id, day_of_week, event_date)
               VALUES (?,?,?,?,?,?,?)""",
            (title, time, recurrence, mode, goal_id, day_of_week, event_date),
        )
        return cur.lastrowid


def list_tasks(active_only=True):
    with get_conn() as conn:
        q = "SELECT * FROM tasks"
        if active_only:
            q += " WHERE active=1"
        q += " ORDER BY time"
        return [dict(r) for r in conn.execute(q).fetchall()]


def deactivate_task(task_id):
    with get_conn() as conn:
        conn.execute("UPDATE tasks SET active=0 WHERE id=?", (task_id,))


def log_task_pending(task_id, log_date):
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT id FROM task_logs WHERE task_id=? AND log_date=?", (task_id, log_date)
        ).fetchone()
        if existing:
            return existing["id"]
        cur = conn.execute(
            "INSERT INTO task_logs (task_id, log_date, status) VALUES (?,?,'pending')",
            (task_id, log_date),
        )
        return cur.lastrowid


def complete_task_log(log_id, evidence_type, evidence_ref, note, ai_feedback):
    with get_conn() as conn:
        conn.execute(
            """UPDATE task_logs SET status='done', evidence_type=?, evidence_ref=?,
               note=?, ai_feedback=?, logged_at=datetime('now') WHERE id=?""",
            (evidence_type, evidence_ref, note, ai_feedback, log_id),
        )


def skip_task_log(log_id, note=""):
    with get_conn() as conn:
        conn.execute(
            "UPDATE task_logs SET status='skipped', note=?, logged_at=datetime('now') WHERE id=?",
            (note, log_id),
        )


def get_todays_logs(log_date):
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT tl.*, t.title as task_title FROM task_logs tl
               JOIN tasks t ON tl.task_id = t.id
               WHERE tl.log_date=?""",
            (log_date,),
        ).fetchall()
        return [dict(r) for r in rows]


def get_recent_logs(days=7):
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT tl.*, t.title as task_title FROM task_logs tl
               JOIN tasks t ON tl.task_id = t.id
               WHERE tl.log_date >= date('now', ?)
               ORDER BY tl.log_date DESC""",
            (f"-{days} days",),
        ).fetchall()
        return [dict(r) for r in rows]


def get_task(task_id):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return dict(row) if row else None


def get_log(log_id):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM task_logs WHERE id=?", (log_id,)).fetchone()
        return dict(row) if row else None


def set_body_stats(age, weight_kg, height_cm, sex, activity_level, tdee, target):
    with get_conn() as conn:
        conn.execute(
            """UPDATE profile SET age=?, weight_kg=?, height_cm=?, sex=?, activity_level=?,
               tdee=?, daily_calorie_target=? WHERE id=1""",
            (age, weight_kg, height_cm, sex, activity_level, tdee, target),
        )


def set_calorie_target(target):
    with get_conn() as conn:
        conn.execute("UPDATE profile SET daily_calorie_target=? WHERE id=1", (target,))


# ---------- meals ----------

def log_meal(log_date, slot, description=None, photo_ref=None, calories=None, skipped=False):
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO meal_logs (log_date, slot, description, photo_ref, calories, skipped, logged_at)
               VALUES (?,?,?,?,?,?,datetime('now'))""",
            (log_date, slot, description, photo_ref, calories, int(skipped)),
        )


def get_daily_calories(log_date):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(calories),0) as total FROM meal_logs WHERE log_date=? AND skipped=0",
            (log_date,),
        ).fetchone()
        return row["total"]


def get_todays_meals(log_date):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM meal_logs WHERE log_date=?", (log_date,)).fetchall()
        return [dict(r) for r in rows]


def get_recent_meals(days=7):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM meal_logs WHERE log_date >= date('now', ?) ORDER BY log_date DESC",
            (f"-{days} days",),
        ).fetchall()
        return [dict(r) for r in rows]


# ---------- checkins ----------

def save_checkin(log_date, summary, ai_response):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO checkins (log_date, summary, ai_response) VALUES (?,?,?)",
            (log_date, summary, ai_response),
        )


# ---------- weight / fitness tracking ----------

def add_weight_log(log_date, weight_kg, note=None):
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO weight_logs (log_date, weight_kg, note) VALUES (?,?,?)",
            (log_date, weight_kg, note),
        )
        # keep the profile's current weight in sync so TDEE stays reasonably fresh
        conn.execute("UPDATE profile SET weight_kg=? WHERE id=1", (weight_kg,))


def get_weight_history(limit=20):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT log_date, weight_kg, note FROM weight_logs ORDER BY log_date DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows][::-1]


# ---------- chat history (for conversational mode) ----------

def add_chat_message(role, content):
    with get_conn() as conn:
        conn.execute("INSERT INTO chat_history (role, content) VALUES (?,?)", (role, content))


def get_recent_chat(limit=12):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT role, content FROM chat_history ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows][::-1]


# ---------- pending prompt tracking ----------

def set_pending_prompt(kind, ref_id, ref_label):
    with get_conn() as conn:
        conn.execute("DELETE FROM pending_prompts WHERE id=1")
        conn.execute(
            "INSERT INTO pending_prompts (id, kind, ref_id, ref_label, set_at) VALUES (1,?,?,?,datetime('now'))",
            (kind, ref_id, ref_label),
        )


def get_pending_prompt():
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM pending_prompts WHERE id=1").fetchone()
        return dict(row) if row else None


def clear_pending_prompt():
    with get_conn() as conn:
        conn.execute("DELETE FROM pending_prompts WHERE id=1")
