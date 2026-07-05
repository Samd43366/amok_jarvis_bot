"""
All time-based behavior lives here. Jobs are re-registered on every startup
by reading current state from the DB, so adding a task via /addtask takes
effect after a bot restart (or call reload_jobs() after mutating tasks).
"""
import json
from datetime import date, datetime
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
import pytz

import database as db
import ai_coach
from config import TIMEZONE, OWNER_TELEGRAM_ID

scheduler = AsyncIOScheduler(timezone=pytz.timezone(TIMEZONE))


def _cron_from_time(t: str, days=None):
    hour, minute = t.split(":")
    kwargs = {"hour": int(hour), "minute": int(minute)}
    if days:
        kwargs["day_of_week"] = days
    return CronTrigger(**kwargs)


async def _send(app, text):
    await app.bot.send_message(chat_id=OWNER_TELEGRAM_ID, text=text)


async def fire_task_reminder(app, task_id):
    task = db.get_task(task_id)
    if not task or not task["active"]:
        return
    profile = db.get_profile()
    if task["mode"] not in (profile["mode"], "both"):
        return  # not relevant to current mode (e.g. school task while in work mode)

    today = date.today().isoformat()
    log_id = db.log_task_pending(task_id, today)
    db.set_pending_prompt("task", log_id, task["title"])

    await _send(
        app,
        f"⏰ Time for: *{task['title']}*\n\n"
        f"Reply here with a photo or a quick note when you've done it, or send /skip.",
    )


async def fire_meal_checkin(app, slot):
    profile = db.get_profile()
    today = date.today().isoformat()
    db.set_pending_prompt("meal", None, slot)

    await _send(
        app,
        f"🍽️ {slot} check-in — did you eat? Send a photo/quick description, or /skipmeal if you missed it.",
    )


async def fire_morning_brief(app):
    msg = ai_coach.generate_morning_brief()
    await _send(app, f"☀️ Morning.\n\n{msg}")


async def fire_nightly_checkin(app):
    today = date.today().isoformat()
    msg = ai_coach.generate_nightly_checkin(today)
    db.save_checkin(today, "auto", msg)
    await _send(app, f"🌙 End of day check-in.\n\n{msg}")

    # flag anything never logged today as missed-for-tracking purposes (soft, not punitive)
    logs = db.get_todays_logs(today)
    for log in logs:
        if log["status"] == "pending":
            pass  # left as 'pending' - recent_logs treats it as a miss for streak math


def reload_jobs(app):
    """Clear and re-register every job from current DB state."""
    scheduler.remove_all_jobs()
    profile = db.get_profile()

    # Task reminders
    for task in db.list_tasks(active_only=True):
        rec = task["recurrence"]
        if rec == "once":
            if not task["event_date"]:
                continue  # can't schedule a one-off without a date
            hour, minute = task["time"].split(":")
            run_dt = datetime.strptime(task["event_date"], "%Y-%m-%d").replace(
                hour=int(hour), minute=int(minute)
            )
            if run_dt < datetime.now():
                continue  # date already passed
            scheduler.add_job(
                fire_task_reminder,
                trigger=DateTrigger(run_date=run_dt, timezone=pytz.timezone(TIMEZONE)),
                args=[app, task["id"]],
                id=f"task_{task['id']}",
                replace_existing=True,
            )
        elif rec == "weekly":
            scheduler.add_job(
                fire_task_reminder,
                trigger=_cron_from_time(task["time"], days=task["day_of_week"]),
                args=[app, task["id"]],
                id=f"task_{task['id']}",
                replace_existing=True,
            )
        else:
            days = "mon-fri" if rec == "weekdays" else None
            scheduler.add_job(
                fire_task_reminder,
                trigger=_cron_from_time(task["time"], days=days),
                args=[app, task["id"]],
                id=f"task_{task['id']}",
                replace_existing=True,
            )

    # Meal check-ins
    meal_times = json.loads(profile["meal_times"])
    for i, t in enumerate(meal_times):
        scheduler.add_job(
            fire_meal_checkin,
            trigger=_cron_from_time(t),
            args=[app, t],
            id=f"meal_{i}",
            replace_existing=True,
        )

    # Morning brief
    scheduler.add_job(
        fire_morning_brief,
        trigger=_cron_from_time(profile["morning_time"]),
        args=[app],
        id="morning_brief",
        replace_existing=True,
    )

    # Nightly checkin
    scheduler.add_job(
        fire_nightly_checkin,
        trigger=_cron_from_time(profile["checkin_time"]),
        args=[app],
        id="nightly_checkin",
        replace_existing=True,
    )


def start(app):
    reload_jobs(app)
    scheduler.start()
