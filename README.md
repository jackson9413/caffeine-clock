# caffeine-clock

Local-first caffeine half-life tracker. Log coffee, espresso, energy drinks, tea, pre-workout, etc. Get a 24-hour decay curve, current caffeine in your system (mg), projected sleep impact, and a personalized "stop drinking after" cutoff based on your bedtime and metabolism speed.

## What it does

- **Live dashboard** with a hand-rolled Canvas decay curve showing total caffeine in your system over the next ~12 hours
- **One-click quick log** for 12 common drinks (espresso, brewed coffee, latte, cold brew, green tea, black tea, matcha, energy drink, pre-workout, cola, dark chocolate, decaf)
- **Custom log** with full timing and notes for anything not in the quick grid
- **0-100 daily wellness score** across 5 axes: daily total, sleep hygiene, timing, crash risk, consistency
- **Cutoff window** — solves for the latest time you can drink a standard 100mg dose and still drop below your bedtime target. Tells you, e.g., "Drink by 6:00 PM to clear by 11 PM."
- **Insights engine** flags bedtime overload, late doses, approaching daily limits, post-cutoff windows, slow-metabolizer warnings
- **7-day rolling stats** with weekly total, daily average, peak day
- **Full history view** with JSON / Markdown export
- **3 sensitivity tiers**: fast (4h half-life), normal (5h), slow (7h) — plus a manual half-life override for users who know their number

## Tech stack

- **Backend:** Python 3.10+ / Flask 3 + SQLite (vanilla stdlib sqlite3, no ORM)
- **Frontend:** Vanilla JS + HTML, hand-rolled Canvas charts (no Chart.js, no build step)
- **Storage:** Local SQLite DB at `caffeine.db` next to `app.py`
- **Auth/Network:** None — runs on `127.0.0.1`, no API keys, no telemetry

## Why it matters

Most people underestimate how long caffeine stays in their system. A 5 PM espresso still has ~25mg at midnight for a normal metabolizer, ~50mg+ for a slow metabolizer — enough to delay sleep onset by 15-30 minutes and cut deep sleep by 15-20%. `caffeine-clock` makes the invisible visible: it shows the exponential decay curve so you can plan your last cup around your actual bedtime, not a vague "no caffeine after 2 PM" rule of thumb.

The score and cutoff window turn the math into actionable advice without requiring you to think about half-lives or decay constants.

## How to run it

```bash
cd caffeine-clock
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python app.py
# → http://127.0.0.1:5071
```

The DB initializes itself on first run. Open the dashboard, click a quick-log button to log an espresso, and watch the curve update.

### Run tests

```bash
python -m unittest tests.test_app -v
```

## Domain

Health / personal — caffeine-tracking. Distinct from existing health builds:
- `workout-forge` (exercise)
- `meal-forge` (food)
- `desk-wellness` (micro check-ins)
- `sleep-forge` (recovery)

This is the **stimulant** layer — fits between meal-forge and sleep-forge in the daily rhythm.

## Future variants to rotate through

- Energy-drink volume calculator (servings × caffeine density)
- Caffeine taper planner for quitting/reducing
- Pregnancy / hormonal-BC mode (auto-bumps sensitivity to slow)
- Per-drink mg-accuracy feedback (you log actual effect, it learns your personal HL)
- Sleep-cycle-aware cutoff (uses your sleep target + bedtime routine time)
- Multi-user profiles (split household coffee logging)
- Import from Apple Health / Fitbit caffeine logs
- Tolerance mode (regular high-intake users get shifted axis weights)
