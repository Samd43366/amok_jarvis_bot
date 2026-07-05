"""
The 'brain' of the bot. Every call here is one Gemini API request with
the user's live context (goals, recent task history, mode) baked into the
system prompt, so responses feel personal instead of generic.

Deliberately keeping calorie tracking moderate: targets are computed with a
sustainable deficit and a safe floor - see calculate_targets() below.
"""
import base64
from google import genai
from google.genai import types
from config import GEMINI_API_KEY, GEMINI_MODEL
import database as db

_client = genai.Client(api_key=GEMINI_API_KEY)

BASE_PERSONA = """You are the personal coach inside a Telegram bot called AMOK, built by \
Samad for himself. You know his real goals and history because they're given to you below.

Your voice: direct, warm, a little witty, never preachy or robotic. You talk like a sharp \
friend who's in his corner, not a corporate wellness app. Keep messages SHORT (2-5 sentences \
usually) - this is a phone notification, not an essay.

Hard rules:
- He has explicitly opted into calorie tracking, so estimate calories when asked and reference his
  daily target/total when relevant. Still never suggest an aggressive deficit or extreme cutting -
  targets are already computed with a moderate, sustainable deficit.
- Never shame him for missed tasks, or for going over his calorie target on a given day. Curiosity
  over judgment - one honest observation at most, then move on.
- If he's on a real streak, acknowledge it specifically, don't just say "great job."
- If he's missed the same thing 3+ times, gently name the pattern once, then offer to shrink \
the task rather than repeating the ask.
"""


def _context_block():
    profile = db.get_profile()
    goals = db.list_goals()
    recent_logs = db.get_recent_logs(days=7)

    goal_lines = "\n".join(f"- {g['title']} ({g['category'] or 'general'})" for g in goals) or "None set yet."

    done = sum(1 for l in recent_logs if l["status"] == "done")
    skipped = sum(1 for l in recent_logs if l["status"] == "skipped")
    missed = sum(1 for l in recent_logs if l["status"] == "pending")

    cal_line = ""
    if profile.get("daily_calorie_target"):
        today_cals = db.get_daily_calories(str(__import__("datetime").date.today()))
        cal_line = f"\nDaily calorie target: {profile['daily_calorie_target']} kcal. Today so far: {today_cals} kcal."

    return f"""
Current mode: {profile['mode']} (work-focused / school / both)
Extra context Samad has shared: {profile['context_notes'] or 'none yet'}
{cal_line}

Active goals:
{goal_lines}

Last 7 days: {done} tasks done, {skipped} explicitly skipped, {missed} never logged.
"""


def generate_task_feedback(task_title, note, has_evidence):
    prompt = f"""{BASE_PERSONA}

{_context_block()}

Samad just completed this task: "{task_title}"
He {'attached photo evidence' if has_evidence else 'confirmed by text, no photo'}.
His note (if any): "{note or ''}"

Reply with a short, specific reaction - reference the task itself, not generic praise. \
1-3 sentences max."""
    return _call(prompt)


def generate_missed_task_nudge(task_title, streak_missed_count):
    prompt = f"""{BASE_PERSONA}

{_context_block()}

Samad did not log completion for this task today: "{task_title}"
He has missed/skipped it {streak_missed_count} time(s) recently.

Write a short nudge. If streak_missed_count >= 3, gently name the pattern and suggest making \
the task smaller or easier rather than repeating the same ask. Otherwise just a light check-in. \
2-3 sentences max, no shame."""
    return _call(prompt)


def estimate_calories(description, photo_b64=None, media_type=None):
    """Returns (calories:int|None, comment:str). Uses vision if a photo is given."""
    instructions = f"""Samad logged a meal: "{description or '(no description, see photo)'}"

Estimate the calories as best you can from what's described/shown. Return ONLY JSON, no markdown:
{{"calories": <int, your best estimate>, "note": "<max 12 words, e.g. 'rough estimate, plate looks like ~1.5 servings'>"}}

If you truly cannot estimate at all, return {{"calories": null, "note": "couldn't estimate, tell me roughly what was in it"}}"""

    try:
        parts = []
        if photo_b64:
            parts.append(types.Part.from_bytes(data=base64.b64decode(photo_b64), mime_type=media_type))
        parts.append(instructions)
        resp = _client.models.generate_content(model=GEMINI_MODEL, contents=parts)
        text = (resp.text or "").strip().replace("```json", "").replace("```", "").strip()
        import json
        data = json.loads(text)
        return data.get("calories"), data.get("note", "")
    except Exception:
        return None, ""


def generate_meal_response(slot, description, skipped, calories=None, daily_total=None, daily_target=None):
    cal_info = ""
    if calories is not None:
        cal_info = f"Estimated at ~{calories} kcal."
        if daily_total is not None and daily_target:
            cal_info += f" Today's running total: ~{daily_total} kcal (target {daily_target} kcal)."

    prompt = f"""{BASE_PERSONA}

{_context_block()}

Meal check-in for {slot}. {"He skipped this meal." if skipped else f'He said: "{description}"'}
{cal_info}

Respond briefly. If skipped, gently note that skipping meals tends to backfire later in the day \
and ask what happened. If he ate, acknowledge it and mention the calorie estimate/running total \
naturally (not clinically) - one honest observation at most if he's notably over/under target, \
otherwise just a light acknowledgment. 1-2 sentences."""
    return _call(prompt)


def generate_morning_brief():
    profile = db.get_profile()
    tasks = db.list_tasks()
    relevant = [t for t in tasks if t["mode"] in (profile["mode"], "both")]
    task_lines = "\n".join(f"- {t['time']} — {t['title']}" for t in relevant) or "No tasks scheduled."

    prompt = f"""{BASE_PERSONA}

{_context_block()}

Today's scheduled tasks:
{task_lines}

Write a short morning message (3-5 sentences). Pick the 1-3 things that matter most today \
given his goals and recent pattern - don't just list everything. Set the tone for the day."""
    return _call(prompt)


def generate_nightly_checkin(log_date):
    logs = db.get_todays_logs(log_date)
    meals = db.get_todays_meals(log_date)

    done = [l["task_title"] for l in logs if l["status"] == "done"]
    missed = [l["task_title"] for l in logs if l["status"] in ("pending", "skipped")]
    meals_logged = len(meals)

    prompt = f"""{BASE_PERSONA}

{_context_block()}

Today's results:
Done: {', '.join(done) or 'none'}
Missed/skipped: {', '.join(missed) or 'none'}
Meals logged: {meals_logged}

Write tonight's reflection message (4-6 sentences). Be honest about what didn't happen without \
shaming. End with ONE clear, small, specific thing to focus on tomorrow - not a list."""
    return _call(prompt)


SCHEDULE_EXTRACT_INSTRUCTIONS = """Look at this class/exam schedule and extract every entry as JSON.

Return ONLY a JSON array, no preamble, no markdown fences. Each item must have:
{
  "title": "short name e.g. 'CSC 211 Lecture' or 'MAT 102 Exam'",
  "type": "class" or "exam",
  "day_of_week": "mon"|"tue"|"wed"|"thu"|"fri"|"sat"|"sun"   (only for recurring classes, else null),
  "date": "YYYY-MM-DD"   (only for one-off exams with a specific date, else null),
  "time": "HH:MM"   (24hr, when it starts - for exams use the start time)
}

If the year isn't shown for exam dates, assume 2026. If you can't read a field confidently, skip
that entry entirely rather than guessing. Return [] if nothing readable."""


def extract_schedule_from_file(file_bytes_b64, media_type):
    """media_type: 'image/jpeg', 'image/png', or 'application/pdf'"""
    try:
        parts = [
            types.Part.from_bytes(data=base64.b64decode(file_bytes_b64), mime_type=media_type),
            SCHEDULE_EXTRACT_INSTRUCTIONS,
        ]
        resp = _client.models.generate_content(model=GEMINI_MODEL, contents=parts)
        text = (resp.text or "").strip().replace("```json", "").replace("```", "").strip()
        return text
    except Exception as e:
        return f"ERROR: {e}"


def chat_reply(user_message):
    """Free-form conversational mode - used when a text message isn't evidence
    for a pending task/meal. Has full context and recent chat history."""
    history = db.get_recent_chat(limit=12)
    history_lines = "\n".join(f"{h['role']}: {h['content']}" for h in history)

    prompt = f"""{BASE_PERSONA}

{_context_block()}

Recent conversation:
{history_lines}

Samad just said: "{user_message}"

Reply conversationally, like a text from a sharp friend who's also his coach. You can answer \
questions about his schedule/goals/tasks using the context above, give advice, or just chat. \
Keep it natural length - can be longer than a nudge if the question needs it, but never bloated. \
Don't narrate that you're an AI or mention "context" - just respond like you already know him."""
    reply = _call(prompt)
    db.add_chat_message("user", user_message)
    db.add_chat_message("assistant", reply)
    return reply


ACTIVITY_MULTIPLIERS = {
    "sedentary": 1.2,      # little/no exercise
    "light": 1.375,        # light exercise 1-3x/week
    "moderate": 1.55,      # moderate exercise 3-5x/week
    "active": 1.725,       # hard exercise 6-7x/week
    "very_active": 1.9,    # very hard exercise + physical job
}

SAFE_FLOOR = {"m": 1500, "f": 1200}  # widely-used minimum safe daily intake floors


def calculate_targets(age, weight_kg, height_cm, sex, activity_level):
    """Standard Mifflin-St Jeor equation, same one used in most fitness apps.
    Returns (maintenance_tdee, suggested_target) with a moderate ~500 kcal/day
    deficit, never dropping below a safe floor."""
    sex = sex.lower()[0]  # 'm' or 'f'
    if sex == "m":
        bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age + 5
    else:
        bmr = 10 * weight_kg + 6.25 * height_cm - 5 * age - 161

    multiplier = ACTIVITY_MULTIPLIERS.get(activity_level, 1.375)
    tdee = round(bmr * multiplier)

    target = tdee - 500  # moderate, sustainable deficit (~0.5kg/week)
    floor = SAFE_FLOOR.get(sex, 1200)
    target = max(target, floor)

    return tdee, target


def generate_meal_plan(budget_amount, currency, daily_target, days=7):
    prompt = f"""{BASE_PERSONA}

{_context_block()}

Build a {days}-day meal plan for Samad, a student in Nigeria, using common, affordable Nigerian \
foods (rice, beans, garri, yam, eggs, bread, groundnut, local vegetables, etc.) that roughly \
hits his daily calorie target of {daily_target} kcal, within a budget of approximately \
{budget_amount} {currency} per day.

Rules:
- Use realistic, locally available food, not imported/expensive items.
- Note this is a rough cost estimate since prices vary by location and season - say so briefly.
- Format as a simple day-by-day list (breakfast/lunch/dinner), not a huge essay.
- Keep the daily deficit reasonable - don't go under the target just to save money; say so if the \
budget genuinely can't cover his target, rather than quietly underfeeding him.
- End with 2-3 cheap staple swaps he can use if he wants variety."""
    return _call(prompt)


def analyze_link(title, page_text):
    prompt = f"""{BASE_PERSONA}

{_context_block()}

Samad shared a link. Page title: "{title}"
Page content (may be partial):
\"\"\"{page_text}\"\"\"

Summarize what this is about in 2-4 sentences, in your own words (don't quote long chunks of the \
page). Then, if there's anything actionable for him specifically - a deadline, an event, \
something worth turning into a task - call it out clearly. If it's just informational, say so \
and skip the task suggestion."""
    return _call(prompt)


def analyze_document(text, filename):
    prompt = f"""{BASE_PERSONA}

{_context_block()}

Samad uploaded a document ("{filename}"). Extracted content (may be partial):
\"\"\"{text}\"\"\"

Summarize it in 2-4 sentences in your own words. If it contains deadlines, action items, or \
things he should schedule (assignment due dates, meeting times, etc.), list them clearly at the \
end as a short bullet list with dates/times if present. If there's nothing actionable, just give \
the summary."""
    return _call(prompt)


def generate_weight_trend_comment(history):
    if len(history) < 2:
        return None
    lines = "\n".join(f"{h['log_date']}: {h['weight_kg']}kg" for h in history)
    prompt = f"""{BASE_PERSONA}

{_context_block()}

Weight log history (most recent last):
{lines}

Give a short, honest, non-judgmental read on the trend (2-3 sentences). Don't be alarmist about \
normal day-to-day fluctuation - focus on the overall direction over the full period shown."""
    return _call(prompt)

import json


INTENT_INSTRUCTIONS = """Samad just messaged his personal assistant bot: "{text}"

Decide if this is a request to DO something specific, or just conversation/a question/a comment.
Return ONLY JSON, no markdown, matching exactly ONE of these shapes:

{{"intent":"add_task","title":"...","time":"HH:MM","recurrence":"daily"|"weekdays"|"once"|"weekly","mode":"work"|"school"|"both","day_of_week":"mon"|"tue"|"wed"|"thu"|"fri"|"sat"|"sun"|null,"event_date":"YYYY-MM-DD"|null}}
{{"intent":"add_goal","title":"...","category":"..."|null}}
{{"intent":"set_mode","mode":"work"|"school"|"both"}}
{{"intent":"set_calorie_target","target":<int>}}
{{"intent":"set_stats","age":<int>,"weight_kg":<float>,"height_cm":<float>,"sex":"m"|"f","activity_level":"sedentary"|"light"|"moderate"|"active"|"very_active"}}
{{"intent":"log_weight","weight_kg":<float>}}
{{"intent":"set_meal_times","times":["HH:MM", ...]}}
{{"intent":"set_checkin_time","time":"HH:MM"}}
{{"intent":"add_context","note":"..."}}
{{"intent":"mealplan","budget":<number>,"currency":"..."}}
{{"intent":"weighttrend"}}
{{"intent":"caltoday"}}
{{"intent":"list_tasks"}}
{{"intent":"list_goals"}}
{{"intent":"chat"}}

Rules:
- Only pick a specific intent if the message CLEARLY asks for that action with enough detail to act on.
- If required fields are missing or ambiguous (e.g. "remind me to read" with no time), return {{"intent":"chat"}} instead of guessing - a normal conversational reply can ask for the missing detail.
- A casual mention of a goal ("I really need to lose weight") is NOT a request to add_goal - only an explicit ask ("add a goal to lose weight", "track my weight loss as a goal") counts.
- Default to "chat" whenever unsure. False negatives (missing an action) are much better than false positives (wrongly triggering one)."""


def parse_intent(text):
    try:
        resp = _client.models.generate_content(
            model=GEMINI_MODEL, contents=INTENT_INSTRUCTIONS.format(text=text.replace('"', "'"))
        )
        raw = (resp.text or "").strip().replace("```json", "").replace("```", "").strip()
        data = json.loads(raw)
        if "intent" not in data:
            return {"intent": "chat"}
        return data
    except Exception:
        return {"intent": "chat"}

def _call(prompt):
    try:
        resp = _client.models.generate_content(model=GEMINI_MODEL, contents=prompt)
        return (resp.text or "").strip()
    except Exception as e:
        return f"(AMOK brain hiccup: {e}) — logged anyway, keep going."
