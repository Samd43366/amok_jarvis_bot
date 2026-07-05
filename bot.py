"""
Entry point. Run with: python bot.py

Command summary (also shown via /help):
  /start                          - onboarding
  /setmode work|school|both       - switch life context
  /addgoal <title> | <category>   - add a long-term goal
  /mygoals                        - list active goals
  /addtask <title> | <HH:MM> | <daily|weekdays|once> | <work|school|both>
  /mytasks                        - list active tasks
  /removetask <id>
  /setmeals <HH:MM,HH:MM,HH:MM>   - set meal check-in times
  /setcheckin <HH:MM>             - nightly reflection time
  /context <note>                 - tell Jarvis something about your life
  /setstats <age>|<kg>|<cm>|<m/f>|<activity>  - calculate calorie target
  /setcalorietarget <number>      - manually set/override daily target
  /caltoday                       - see today's calorie total so far
  /logweight <kg>                 - log today's weight
  /weighttrend                    - see weight history + trend read
  /mealplan <budget> | <currency> - budget-friendly meal plan hitting your target
  /addschedule                    - then send a photo/PDF of your timetable
  /skip                           - skip whatever task reminder is pending
  /skipmeal                       - log the pending meal as skipped
  /checkin                        - trigger tonight's reflection manually
  /help

Also: paste any link or upload a PDF/docx/txt any time (not just schedules) and
AMOK will read it, summarize it, and flag anything actionable.
"""
import asyncio
import logging
import json
import base64
import re
from datetime import date

from telegram import Update
from telegram.ext import (
    Application, CommandHandler, MessageHandler, ContextTypes, filters,
)

import database as db
import ai_coach
import scheduler as sched
import content_parser
from config import TELEGRAM_BOT_TOKEN, OWNER_TELEGRAM_ID

URL_RE = re.compile(r"https?://\S+")

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)


def owner_only(func):
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_user.id != OWNER_TELEGRAM_ID:
            return
        return await func(update, context)
    return wrapper


@owner_only
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "I'm Jarvis. I'll track your goals, remind you about tasks and meals, "
        "and check in on you daily.\n\n"
        "Start with:\n"
        "/addgoal Lose weight | health\n"
        "/addtask Read for 20 min | 20:00 | daily | both\n\n"
        "Send /help any time for the full command list."
    )


@owner_only
async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(__doc__)


@owner_only
async def setmode(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args or context.args[0] not in ("work", "school", "both"):
        await update.message.reply_text("Usage: /setmode work|school|both")
        return
    db.set_mode(context.args[0])
    sched.reload_jobs(context.application)
    await update.message.reply_text(f"Mode set to *{context.args[0]}*. Reminders updated.", parse_mode="Markdown")


@owner_only
async def addgoal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = " ".join(context.args)
    if not text:
        await update.message.reply_text("Usage: /addgoal <title> | <category>")
        return
    parts = [p.strip() for p in text.split("|")]
    title = parts[0]
    category = parts[1] if len(parts) > 1 else None
    gid = db.add_goal(title, category)
    await update.message.reply_text(f"Goal added (#{gid}): {title}")


@owner_only
async def mygoals(update: Update, context: ContextTypes.DEFAULT_TYPE):
    goals = db.list_goals()
    if not goals:
        await update.message.reply_text("No active goals yet. Add one with /addgoal")
        return
    lines = [f"#{g['id']} {g['title']} ({g['category'] or 'general'})" for g in goals]
    await update.message.reply_text("\n".join(lines))


@owner_only
async def addtask(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = " ".join(context.args)
    parts = [p.strip() for p in text.split("|")]
    if len(parts) < 2:
        await update.message.reply_text(
            "Usage: /addtask <title> | <HH:MM> | <daily|weekdays|once> | <work|school|both>"
        )
        return
    title = parts[0]
    time_str = parts[1]
    recurrence = parts[2] if len(parts) > 2 else "daily"
    mode = parts[3] if len(parts) > 3 else "both"
    tid = db.add_task(title, time_str, recurrence, mode)
    sched.reload_jobs(context.application)
    await update.message.reply_text(f"Task added (#{tid}): {title} at {time_str} [{mode}]")


@owner_only
async def mytasks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tasks = db.list_tasks()
    if not tasks:
        await update.message.reply_text("No active tasks. Add one with /addtask")
        return
    lines = [f"#{t['id']} {t['time']} — {t['title']} [{t['mode']}/{t['recurrence']}]" for t in tasks]
    await update.message.reply_text("\n".join(lines))


@owner_only
async def removetask(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /removetask <id>")
        return
    db.deactivate_task(int(context.args[0]))
    sched.reload_jobs(context.application)
    await update.message.reply_text("Task removed.")


@owner_only
async def setmeals(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /setmeals 08:00,13:00,19:00")
        return
    times = [t.strip() for t in " ".join(context.args).split(",")]
    db.set_meal_times(times)
    sched.reload_jobs(context.application)
    await update.message.reply_text(f"Meal check-ins set: {', '.join(times)}")


@owner_only
async def setcheckin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /setcheckin 22:00")
        return
    db.set_checkin_time(context.args[0])
    sched.reload_jobs(context.application)
    await update.message.reply_text(f"Nightly check-in set to {context.args[0]}")


@owner_only
async def add_context(update: Update, context: ContextTypes.DEFAULT_TYPE):
    note = " ".join(context.args)
    if not note:
        await update.message.reply_text("Usage: /context <tell me something about your life/schedule>")
        return
    db.add_context_note(note)
    await update.message.reply_text("Got it — I'll factor that in.")


@owner_only
async def logweight(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /logweight <kg>  e.g. /logweight 84.5")
        return
    try:
        w = float(context.args[0])
    except ValueError:
        await update.message.reply_text("That needs to be a number, e.g. /logweight 84.5")
        return
    today = date.today().isoformat()
    db.add_weight_log(today, w)
    await update.message.reply_text(f"Logged {w}kg for today.")


@owner_only
async def weighttrend(update: Update, context: ContextTypes.DEFAULT_TYPE):
    history = db.get_weight_history(limit=20)
    if not history:
        await update.message.reply_text("No weigh-ins logged yet. Use /logweight <kg> to start.")
        return
    lines = "\n".join(f"{h['log_date']}: {h['weight_kg']}kg" for h in history)
    comment = ai_coach.generate_weight_trend_comment(history)
    msg = lines if not comment else f"{lines}\n\n{comment}"
    await update.message.reply_text(msg)


@owner_only
async def mealplan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = " ".join(context.args)
    parts = [p.strip() for p in text.split("|")]
    if len(parts) < 1 or not parts[0]:
        await update.message.reply_text(
            "Usage: /mealplan <daily budget> | <currency, default NGN>\n"
            "Example: /mealplan 1500 | NGN"
        )
        return
    try:
        budget = float(parts[0])
    except ValueError:
        await update.message.reply_text("Budget needs to be a number, e.g. /mealplan 1500 | NGN")
        return
    currency = parts[1] if len(parts) > 1 else "NGN"

    profile = db.get_profile()
    target = profile["daily_calorie_target"]
    if not target:
        await update.message.reply_text(
            "Set your calorie target first with /setstats so the plan actually hits your goal."
        )
        return

    await update.message.reply_text("Building your plan, one sec...")
    plan = ai_coach.generate_meal_plan(budget, currency, target)
    await update.message.reply_text(plan)


@owner_only
async def setstats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = " ".join(context.args)
    parts = [p.strip() for p in text.split("|")]
    if len(parts) != 5:
        await update.message.reply_text(
            "Usage: /setstats <age> | <weight_kg> | <height_cm> | <m or f> | <activity>\n"
            "activity: sedentary, light, moderate, active, very_active\n"
            "Example: /setstats 20 | 85 | 175 | m | light"
        )
        return
    try:
        age = int(parts[0])
        weight = float(parts[1])
        height = float(parts[2])
        sex = parts[3]
        activity = parts[4]
    except ValueError:
        await update.message.reply_text("Age/weight/height need to be numbers.")
        return

    tdee, target = ai_coach.calculate_targets(age, weight, height, sex, activity)
    db.set_body_stats(age, weight, height, sex, activity, tdee, target)
    await update.message.reply_text(
        f"Maintenance (TDEE): ~{tdee} kcal/day\n"
        f"Suggested daily target: ~{target} kcal/day (moderate deficit, sustainable pace)\n\n"
        f"This uses your calorie target automatically now. Override any time with "
        f"/setcalorietarget <number> if you'd rather set your own."
    )


@owner_only
async def setcalorietarget(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: /setcalorietarget <number>")
        return
    try:
        target = int(context.args[0])
    except ValueError:
        await update.message.reply_text("That needs to be a number.")
        return
    db.set_calorie_target(target)
    await update.message.reply_text(f"Daily calorie target set to {target} kcal.")


@owner_only
async def caltoday(update: Update, context: ContextTypes.DEFAULT_TYPE):
    profile = db.get_profile()
    today = date.today().isoformat()
    total = db.get_daily_calories(today)
    target_line = f" / target {profile['daily_calorie_target']} kcal" if profile["daily_calorie_target"] else ""
    await update.message.reply_text(f"Today so far: ~{total} kcal{target_line}")


@owner_only
async def addschedule(update: Update, context: ContextTypes.DEFAULT_TYPE):
    db.set_pending_prompt("schedule", None, "schedule upload")
    await update.message.reply_text(
        "Send me a photo or PDF of your class/exam schedule now — I'll read it and "
        "set up the reminders automatically."
    )


@owner_only
async def skip(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pending = db.get_pending_prompt()
    if not pending or pending["kind"] != "task":
        await update.message.reply_text("Nothing pending to skip.")
        return
    db.skip_task_log(pending["ref_id"], note="skipped via /skip")
    db.clear_pending_prompt()
    await update.message.reply_text(f"Marked '{pending['ref_label']}' as skipped. No shame — reset for next time.")


@owner_only
async def skipmeal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pending = db.get_pending_prompt()
    if not pending or pending["kind"] != "meal":
        await update.message.reply_text("No meal check-in pending.")
        return
    today = date.today().isoformat()
    db.log_meal(today, pending["ref_label"], skipped=True)
    feedback = ai_coach.generate_meal_response(pending["ref_label"], None, skipped=True)
    db.clear_pending_prompt()
    await update.message.reply_text(feedback)


@owner_only
async def manual_checkin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    today = date.today().isoformat()
    msg = ai_coach.generate_nightly_checkin(today)
    db.save_checkin(today, "manual", msg)
    await update.message.reply_text(msg)


async def process_schedule_file(update, context, photo=None, document=None):
    """Downloads the uploaded schedule file, sends it to Claude for extraction,
    then auto-creates weekly class tasks and one-off exam reminders."""
    await update.message.reply_text("Reading it now, one sec...")

    if photo:
        tg_file = await context.bot.get_file(photo.file_id)
        media_type = "image/jpeg"
    else:
        tg_file = await context.bot.get_file(document.file_id)
        media_type = "application/pdf" if document.mime_type == "application/pdf" else document.mime_type
        if media_type not in ("application/pdf", "image/jpeg", "image/png"):
            await update.message.reply_text("Please send this as a PDF or an image (JPG/PNG).")
            db.clear_pending_prompt()
            return

    file_bytes = await tg_file.download_as_bytearray()
    b64 = base64.b64encode(bytes(file_bytes)).decode()

    raw = ai_coach.extract_schedule_from_file(b64, media_type)
    db.clear_pending_prompt()

    if raw.startswith("ERROR"):
        await update.message.reply_text(f"Couldn't read that: {raw}")
        return

    try:
        entries = json.loads(raw)
    except json.JSONDecodeError:
        await update.message.reply_text(
            "I read the file but couldn't structure it cleanly. Try a clearer photo, or add "
            "the entries manually with /addtask."
        )
        return

    if not entries:
        await update.message.reply_text("I couldn't confidently read any entries from that file.")
        return

    created = []
    for e in entries:
        title = e.get("title")
        time_str = e.get("time")
        if not title or not time_str:
            continue
        if e.get("type") == "exam" and e.get("date"):
            db.add_task(title, time_str, recurrence="once", mode="school", event_date=e["date"])
            created.append(f"📝 {title} — {e['date']} {time_str} (exam)")
        elif e.get("day_of_week"):
            db.add_task(title, time_str, recurrence="weekly", mode="school", day_of_week=e["day_of_week"])
            created.append(f"📚 {title} — every {e['day_of_week']} {time_str}")

    sched.reload_jobs(context.application)

    if created:
        await update.message.reply_text(
            "Set up these reminders:\n\n" + "\n".join(created) +
            "\n\nThey're tagged 'school' — switch to /setmode school (or both) when term starts "
            "so they actually fire."
        )
    else:
        await update.message.reply_text("I read the file but couldn't extract usable entries from it.")


async def handle_generic_document(update, context, document):
    await update.message.reply_text("Reading that now...")
    tg_file = await context.bot.get_file(document.file_id)
    file_bytes = bytes(await tg_file.download_as_bytearray())
    fname = document.file_name or "document"

    text = None
    if fname.lower().endswith(".pdf") or document.mime_type == "application/pdf":
        text = content_parser.extract_pdf_text(file_bytes)
    elif fname.lower().endswith(".docx"):
        text = content_parser.extract_docx_text(file_bytes)
    elif fname.lower().endswith(".txt"):
        text = file_bytes.decode(errors="ignore")

    if not text:
        await update.message.reply_text(
            "Couldn't pull readable text from that. If it's your class/exam timetable, try "
            "/addschedule first, or send it as a clear photo instead."
        )
        return

    result = ai_coach.analyze_document(text, fname)
    await update.message.reply_text(result)


async def handle_link(update, context, url):
    await update.message.reply_text("Checking that link...")
    title, content = content_parser.fetch_url_text(url)
    if title is None:
        await update.message.reply_text(content)  # content holds the error message here
        return
    result = ai_coach.analyze_link(title, content)
    await update.message.reply_text(result)

async def handle_natural_request(update, context, text):
    """Lets people just talk instead of memorizing slash commands. Tries to
    detect a clear action request; if none is found (or it's ambiguous),
    falls through to normal conversation."""
    intent = ai_coach.parse_intent(text)
    kind = intent.get("intent", "chat")

    if kind == "add_task":
        tid = db.add_task(
            intent.get("title", "Task"), intent.get("time", "09:00"),
            recurrence=intent.get("recurrence", "daily"), mode=intent.get("mode", "both"),
            day_of_week=intent.get("day_of_week"), event_date=intent.get("event_date"),
        )
        sched.reload_jobs(context.application)
        await update.message.reply_text(f"Got it — set up: {intent.get('title')} at {intent.get('time')} (#{tid})")
        return True

    if kind == "add_goal":
        gid = db.add_goal(intent.get("title", "Goal"), intent.get("category"))
        await update.message.reply_text(f"Added that as a goal (#{gid}): {intent.get('title')}")
        return True

    if kind == "set_mode":
        db.set_mode(intent["mode"])
        sched.reload_jobs(context.application)
        await update.message.reply_text(f"Switched to {intent['mode']} mode.")
        return True

    if kind == "set_calorie_target":
        db.set_calorie_target(int(intent["target"]))
        await update.message.reply_text(f"Daily calorie target set to {intent['target']} kcal.")
        return True

    if kind == "set_stats":
        tdee, target = ai_coach.calculate_targets(
            intent["age"], intent["weight_kg"], intent["height_cm"], intent["sex"], intent["activity_level"]
        )
        db.set_body_stats(intent["age"], intent["weight_kg"], intent["height_cm"], intent["sex"], intent["activity_level"], tdee, target)
        await update.message.reply_text(f"Maintenance ~{tdee} kcal/day, target set to ~{target} kcal/day.")
        return True

    if kind == "log_weight":
        today = date.today().isoformat()
        db.add_weight_log(today, intent["weight_kg"])
        await update.message.reply_text(f"Logged {intent['weight_kg']}kg for today.")
        return True

    if kind == "set_meal_times":
        db.set_meal_times(intent["times"])
        sched.reload_jobs(context.application)
        await update.message.reply_text(f"Meal check-ins set: {', '.join(intent['times'])}")
        return True

    if kind == "set_checkin_time":
        db.set_checkin_time(intent["time"])
        sched.reload_jobs(context.application)
        await update.message.reply_text(f"Nightly check-in set to {intent['time']}")
        return True

    if kind == "add_context":
        db.add_context_note(intent["note"])
        await update.message.reply_text("Got it — I'll factor that in.")
        return True

    if kind == "mealplan":
        profile = db.get_profile()
        target = profile["daily_calorie_target"]
        if not target:
            await update.message.reply_text("Tell me your age/weight/height/sex/activity level first so I can set a calorie target.")
            return True
        await update.message.reply_text("Building your plan, one sec...")
        plan = ai_coach.generate_meal_plan(intent.get("budget", 1500), intent.get("currency", "NGN"), target)
        await update.message.reply_text(plan)
        return True

    if kind == "weighttrend":
        history = db.get_weight_history(limit=20)
        if not history:
            await update.message.reply_text("No weigh-ins logged yet — tell me your weight to start.")
            return True
        lines = "\n".join(f"{h['log_date']}: {h['weight_kg']}kg" for h in history)
        comment = ai_coach.generate_weight_trend_comment(history)
        await update.message.reply_text(lines if not comment else f"{lines}\n\n{comment}")
        return True

    if kind == "caltoday":
        profile = db.get_profile()
        today = date.today().isoformat()
        total = db.get_daily_calories(today)
        target_line = f" / target {profile['daily_calorie_target']} kcal" if profile["daily_calorie_target"] else ""
        await update.message.reply_text(f"Today so far: ~{total} kcal{target_line}")
        return True

    if kind == "list_tasks":
        tasks = db.list_tasks()
        if not tasks:
            await update.message.reply_text("No active tasks yet — tell me something you want reminders for.")
            return True
        lines = [f"{t['time']} — {t['title']} [{t['mode']}]" for t in tasks]
        await update.message.reply_text("\n".join(lines))
        return True

    if kind == "list_goals":
        goals = db.list_goals()
        if not goals:
            await update.message.reply_text("No active goals yet — tell me one to add.")
            return True
        lines = [f"{g['title']} ({g['category'] or 'general'})" for g in goals]
        await update.message.reply_text("\n".join(lines))
        return True

    return False  # nothing matched, fall through to normal chat

@owner_only
async def handle_evidence(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Catches any photo/document/text and routes it to whatever is pending,
    or into free conversation if nothing is pending."""
    pending = db.get_pending_prompt()
    photo = update.message.photo[-1] if update.message.photo else None
    document = update.message.document if update.message.document else None
    text = update.message.text or update.message.caption or ""

    if pending and pending["kind"] == "schedule":
        await process_schedule_file(update, context, photo=photo, document=document)
        return

    if not pending:
        if document:
            await handle_generic_document(update, context, document)
            return
        if photo:
            await update.message.reply_text(
                "If that's your class/exam schedule, send /addschedule first so I know to read it. "
                "Otherwise, just tell me what this is."
            )
            return
        url_match = URL_RE.search(text)
        if url_match:
            await handle_link(update, context, url_match.group())
            return
        handled = await handle_natural_request(update, context, text)
        if handled:
            return
        reply = ai_coach.chat_reply(text)
        await update.message.reply_text(reply)
        return

    if pending["kind"] == "task":
        log_id = pending["ref_id"]
        task = db.get_task(db.get_log(log_id)["task_id"])
        evidence_type = "photo" if photo else "text"
        evidence_ref = photo.file_id if photo else text
        feedback = ai_coach.generate_task_feedback(task["title"], text, has_evidence=bool(photo))
        db.complete_task_log(log_id, evidence_type, evidence_ref, text, feedback)
        db.clear_pending_prompt()
        await update.message.reply_text(f"✅ Logged: {task['title']}\n\n{feedback}")

    elif pending["kind"] == "meal":
        today = date.today().isoformat()
        photo_ref = None
        photo_b64 = None
        media_type = None
        if photo:
            photo_ref = photo.file_id
            tg_file = await context.bot.get_file(photo.file_id)
            file_bytes = await tg_file.download_as_bytearray()
            photo_b64 = base64.b64encode(bytes(file_bytes)).decode()
            media_type = "image/jpeg"

        calories, note = ai_coach.estimate_calories(text, photo_b64=photo_b64, media_type=media_type)
        db.log_meal(today, pending["ref_label"], description=text, photo_ref=photo_ref, calories=calories)

        profile = db.get_profile()
        daily_total = db.get_daily_calories(today)
        feedback = ai_coach.generate_meal_response(
            pending["ref_label"], text, skipped=False,
            calories=calories, daily_total=daily_total, daily_target=profile["daily_calorie_target"],
        )
        db.clear_pending_prompt()
        await update.message.reply_text(feedback)


async def _post_init(app):
    """Runs inside PTB's event loop once it's up - APScheduler needs a running
    loop to attach to, so it can't be started before this point."""
    sched.start(app)
    log.info("Scheduler started.")


def main():
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        asyncio.set_event_loop(asyncio.new_event_loop())
    db.init_db()
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).post_init(_post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("setmode", setmode))
    app.add_handler(CommandHandler("addgoal", addgoal))
    app.add_handler(CommandHandler("mygoals", mygoals))
    app.add_handler(CommandHandler("addtask", addtask))
    app.add_handler(CommandHandler("mytasks", mytasks))
    app.add_handler(CommandHandler("removetask", removetask))
    app.add_handler(CommandHandler("setmeals", setmeals))
    app.add_handler(CommandHandler("setcheckin", setcheckin))
    app.add_handler(CommandHandler("context", add_context))
    app.add_handler(CommandHandler("setstats", setstats))
    app.add_handler(CommandHandler("setcalorietarget", setcalorietarget))
    app.add_handler(CommandHandler("caltoday", caltoday))
    app.add_handler(CommandHandler("logweight", logweight))
    app.add_handler(CommandHandler("weighttrend", weighttrend))
    app.add_handler(CommandHandler("mealplan", mealplan))
    app.add_handler(CommandHandler("addschedule", addschedule))
    app.add_handler(CommandHandler("skip", skip))
    app.add_handler(CommandHandler("skipmeal", skipmeal))
    app.add_handler(CommandHandler("checkin", manual_checkin))
    app.add_handler(
        MessageHandler((filters.PHOTO | filters.Document.ALL | filters.TEXT) & ~filters.COMMAND, handle_evidence)
    )
    log.info("Jarvis bot starting...")
    app.run_polling()

if __name__ == "__main__":
    main()
