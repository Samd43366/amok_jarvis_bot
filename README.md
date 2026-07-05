# Jarvis — your personal accountability bot

A Telegram bot that knows your goals, reminds you about tasks and meals at
scheduled times, accepts photo/text evidence when you complete something,
and gives you an AI-generated check-in every morning and night.

## What it does

- **Tasks**: schedule anything ("read for 20 min", "gym", "work on Amok AI")
  with a time and recurrence. It messages you at that time; you reply with
  a photo or a note to mark it done, or `/skip` if you didn't.
- **Meals**: fires check-ins at set times, asking if you ate. This is about
  *consistency* (not skipping meals), not calorie counting — the bot will
  never ask you to log calories or give you a diet plan.
- **Modes**: `/setmode work|school|both` — so tasks tagged for school only
  fire once you're back in school, and "work"-tagged ones (Amok AI, crypto
  project) fire now.
- **Morning brief**: picks 1-3 things that matter most today based on your
  goals and recent history, not a full task dump.
- **Nightly check-in**: honest recap of what got done, what didn't, no
  shaming, ends with one clear focus for tomorrow.
- **Context**: `/context <anything>` — tell it things about your life
  (exam dates, deadlines, how you're feeling) and it factors that into
  future messages.
- **Schedule upload**: `/addschedule`, then send a photo or PDF of your
  class/exam timetable. Claude reads it, extracts every class and exam,
  and auto-creates the reminders — weekly for recurring classes, one-off
  for exam dates. They're tagged `school`, so flip `/setmode school` (or
  `both`) when term starts.
- **Conversational**: just talk to it normally — anything you send that
  isn't a reply to a pending task/meal reminder goes to free-form chat.
  It remembers your goals, tasks, and recent conversation, so you can ask
  things like "what do I have today" or "how's my week looking."

## Setup

1. **Create the bot**: message [@BotFather](https://t.me/BotFather) on
   Telegram, `/newbot`, follow the prompts, copy the token it gives you.

2. **Get your Telegram user ID**: message
   [@userinfobot](https://t.me/userinfobot), it replies with your numeric ID.
   This locks the bot so only you can use it.

3. **Get a Gemini API key**: go to
   [aistudio.google.com/apikey](https://aistudio.google.com/apikey), sign in
   with a Google account, click "Create API key" — it's free to start.

4. **Configure**:
   ```bash
   cd amok_jarvis_bot
   cp .env.example .env
   # edit .env and fill in TELEGRAM_BOT_TOKEN, GEMINI_API_KEY, OWNER_TELEGRAM_ID
   ```

5. **Install & run**:
   ```bash
   python -m venv venv
   venv\Scripts\activate        # Windows
   pip install -r requirements.txt
   python bot.py
   ```

6. On Telegram, open your bot and send `/start`.

## First things to set up

```
/setmode work
/addgoal Lose weight | health
/addgoal Amok AI MVP | amok
/addgoal CompTIA Network+ | certification
/addtask Work on Amok AI | 15:00 | daily | work
/addtask Read 20 min | 21:00 | daily | both
/setmeals 08:00,13:00,19:30
/setcheckin 22:00
```

When school resumes: `/setmode school` (or `both`), and add school-tagged
tasks — they'll only start firing once mode matches.

## Accessing it on your phone

You don't need to do anything extra for this part — Telegram itself is the
phone interface. Once the bot is running *anywhere* (your laptop or a
server), you just open the Telegram app on your phone and message your bot
like any other chat. The "hosting" question below is only about making sure
it's running 24/7, not about how you access it.

## Hosting it 24/7 (so it works even when your laptop is off)

Cheapest → easiest path, roughly in order of how much setup they need:

1. **Railway.app** (recommended to start) — connect your GitHub repo (push
   this folder there), it detects Python, you just set the same environment
   variables from `.env` in its dashboard, and it stays running. Free trial
   credit, then a few dollars/month for a small always-on service.
2. **Render.com** — same idea, "Background Worker" service type (not "Web
   Service", since this bot doesn't serve HTTP). Similar pricing to Railway.
3. **A cheap VPS** (Hetzner, Contabo, DigitalOcean — $4-6/month) — more
   control, slightly more setup. SSH in, install Python, clone your repo,
   then run it persistently with either:
   ```bash
   # simplest: tmux/screen session that survives you disconnecting
   tmux new -s jarvis
   python bot.py
   # Ctrl+B then D to detach

   # more robust: systemd service so it restarts on crash/reboot
   ```
   I can write you the exact systemd unit file if you go this route.
4. **PythonAnywhere** — has a free tier with "Always-on tasks" on paid
   plans; simplest if you want to avoid the command line entirely.

For now, Railway is the least fiddly if you've never deployed anything
before — push to GitHub, connect the repo, paste your env vars, done.

## Notes on running this long-term

- All your data is in `data/jarvis.db` (SQLite) — it's just a file, easy to
  back up or inspect with any SQLite viewer.
- If you add/remove tasks while the bot is running, changes take effect
  immediately (the handlers call `reload_jobs`), no restart needed.
- Wherever you host it, `data/jarvis.db` needs to persist between restarts —
  on Railway/Render, make sure you attach a persistent volume rather than
  relying on the default ephemeral filesystem, or your history resets on
  every redeploy.
