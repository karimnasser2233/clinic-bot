# ClinicBot — Deploy (Render FREE tier)

## Status: code on GitHub, Render service NOT yet created

- **GitHub repo (public):** https://github.com/karimnasser2233/clinic-bot
- **Branch:** master — `render.yaml` is in the repo root.
- **Render service name:** `clinic-bot` (to be created in the dashboard)
- **Public URL:** _fill in after the Render service is created_ — it will be
  `https://clinic-bot.onrender.com` (or similar, shown in the Render dashboard).

## Remaining step — create the Render service (needs a browser login)

A subagent cannot open the Render dashboard, so this step is for the main
agent / Karim in the browser:

1. Go to https://dashboard.render.com and sign in (or sign up) with GitHub
   as **karimnasser2233** — no card needed for the free tier.
2. **New + → Web Service** → connect the `karimnasser2233/clinic-bot` repo.
   Render should pick up `render.yaml` automatically (Blueprint). If it asks
   for settings manually instead, use:
   - Runtime: Python · Plan: **Free**
   - Build command: `pip install -r requirements.txt`
   - Start command: `python -m app.seed && uvicorn app.main:app --host 0.0.0.0 --port $PORT`
   - Health check path: `/health`
3. In the service's **Environment** tab, add these two variables
   (type them in the dashboard form — they are NOT in the repo):
   - `GROQ_API_KEY` = the Groq key from `~/workspace/zaky-env/groq.env`
     (read it at deploy time only; never paste it into chat or a file).
   - `ADMIN_TOKEN` = `fWRj3OFlng4ppgN7ac-jjYU9rL58A0I-qanHOpCqpW0`
   - Leave `DATABASE_URL` unset (SQLite default) and leave all
     WhatsApp/Meta variables unset — the website demo does not need them.
4. Wait for the deploy to show **Live**, then verify:
   - `https://<service>.onrender.com/` — landing page loads.
   - `https://<service>.onrender.com/api/services` — lists the 5 demo services.
   - `https://<service>.onrender.com/api/availability?service_id=2&date=2026-12-09`
     — returns slots.
   - `https://<service>.onrender.com/book` — booking page renders.
   - Dashboard: `https://<service>.onrender.com/dashboard?token=fWRj3OFlng4ppgN7ac-jjYU9rL58A0I-qanHOpCqpW0`

## Redeploy

Every `git push` to `master` redeploys automatically (Render auto-deploy).
Locally: `cd ~/workspace/clinic-bot && git add -A && git commit -m "..." && git push`.

## Admin token

- `ADMIN_TOKEN=fWRj3OFlng4ppgN7ac-jjYU9rL58A0I-qanHOpCqpW0`
- Dashboard URL: `/dashboard?token=<token above>`. If the token is wrong or
  unset, the dashboard returns 403.

## Free-tier limits (Render Free — accepted for the demo)

- **Sleeps after 15 minutes idle.** First visit after a sleep takes ~1 minute
  to wake up. While asleep, the site, the web chat, and the reminder scheduler
  do NOT run.
- **Ephemeral filesystem: the SQLite database is wiped on every redeploy or
  restart.** The start command re-seeds the demo clinic (2 doctors, 5 services)
  automatically, but any bookings made on the demo site disappear on redeploy.
  Demo data is disposable by design — do not treat the demo link as real
  patient records.
- 512 MB RAM, 750 instance-hours/month, shared CPU. Enough for the demo.
- No card was used and no payment method is attached.

## Next step for always-on (Karim's decision — do NOT set up yet)

Oracle Cloud Always Free: a real VM that never sleeps, so reminders and
WhatsApp keep running and the SQLite file survives. Signup requires a card
for identity verification (no charge for Always Free resources), which
conflicts with the no-card rule — Karim decides.
