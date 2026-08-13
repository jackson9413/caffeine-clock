"""
caffeine-clock — Local-first caffeine half-life tracker.

Log coffee, espresso, energy drinks, tea, pre-workout, etc.
Get a 24-hour decay curve, current caffeine in your system (mg),
projected sleep impact (mg remaining at bedtime), and a
personalized "stop drinking after" cutoff based on your bedtime
and sensitivity.

No API keys, no network calls. Flask + SQLite + vanilla JS.
"""

import json
import math
import os
import sqlite3
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any

from flask import Flask, g, jsonify, render_template, request

# --------------------------------------------------------------------------
# Config
# --------------------------------------------------------------------------

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "caffeine.db")

app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False


# --------------------------------------------------------------------------
# DB
# --------------------------------------------------------------------------


def get_db() -> sqlite3.Connection:
    db = getattr(g, "_db", None)
    if db is None:
        db = sqlite3.connect(DB_PATH)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        g._db = db
    return db


@app.teardown_appcontext
def close_db(_exc):
    db = getattr(g, "_db", None)
    if db is not None:
        db.close()


def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS drinks (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            name          TEXT NOT NULL,
            category      TEXT NOT NULL,        -- coffee, espresso, tea, energy, pre_workout, soda, custom
            caffeine_mg   REAL NOT NULL,        -- caffeine content (mg)
            volume_oz     REAL,                 -- serving size (oz)
            consumed_at   TEXT NOT NULL,        -- ISO timestamp
            notes         TEXT,
            created_at    TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS profile (
            id              INTEGER PRIMARY KEY CHECK (id = 1),
            bedtime_hour    INTEGER NOT NULL DEFAULT 23,
            bedtime_minute  INTEGER NOT NULL DEFAULT 0,
            sensitivity     TEXT NOT NULL DEFAULT 'normal',  -- fast / normal / slow
            target_sleep_mg REAL NOT NULL DEFAULT 50,
            half_life_hours REAL NOT NULL DEFAULT 5.0,       -- override if user knows
            daily_limit_mg  REAL NOT NULL DEFAULT 400,
            weight_kg       REAL,
            updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE INDEX IF NOT EXISTS idx_drinks_consumed_at ON drinks(consumed_at);

        INSERT OR IGNORE INTO profile (id) VALUES (1);
        """
    )
    conn.commit()
    conn.close()


# --------------------------------------------------------------------------
# Caffeine math
# --------------------------------------------------------------------------

# Default half-life by sensitivity (hours)
HALF_LIFE_BY_SENSITIVITY = {
    "fast": 4.0,    # fast metabolizer (e.g., CYP1A2 *1F/*1F carriers, smokers)
    "normal": 5.0,  # typical adult
    "slow": 7.0,    # slow metabolizer, pregnant, on hormonal BC, liver issues
}

# Daily recommended caffeine limits (mg) by population
DAILY_LIMIT_DEFAULT = 400

# Category defaults — typical mg per standard serving
CATEGORY_DEFAULTS = {
    "coffee":      {"mg": 95,  "oz": 8,  "label": "Brewed coffee"},
    "espresso":    {"mg": 64,  "oz": 1,  "label": "Espresso shot"},
    "latte":       {"mg": 75,  "oz": 8,  "label": "Latte / milk coffee"},
    "cold_brew":   {"mg": 200, "oz": 12, "label": "Cold brew"},
    "tea_green":   {"mg": 28,  "oz": 8,  "label": "Green tea"},
    "tea_black":   {"mg": 47,  "oz": 8,  "label": "Black tea"},
    "tea_oolong":  {"mg": 37,  "oz": 8,  "label": "Oolong tea"},
    "matcha":      {"mg": 70,  "oz": 4,  "label": "Matcha"},
    "energy_drink":{"mg": 80,  "oz": 8,  "label": "Energy drink"},
    "pre_workout": {"mg": 200, "oz": 8,  "label": "Pre-workout scoop"},
    "soda":        {"mg": 34,  "oz": 12, "label": "Cola"},
    "dark_choc":   {"mg": 25,  "oz": 1,  "label": "Dark chocolate (1 oz)"},
    "decaf":       {"mg": 2,   "oz": 8,  "label": "Decaf coffee"},
    "custom":      {"mg": 100, "oz": 8,  "label": "Custom"},
}


def caffeine_at(t_hours_since: float, dose_mg: float, half_life_hours: float) -> float:
    """Caffeine remaining after t hours using exponential decay.

    C(t) = dose * 0.5^(t / half_life)
    """
    if t_hours_since < 0:
        return 0.0
    return dose_mg * (0.5 ** (t_hours_since / half_life_hours))


def current_total_mg(drinks: list[dict], now: datetime, half_life_hours: float) -> float:
    total = 0.0
    for d in drinks:
        consumed = _parse_iso(d["consumed_at"])
        if consumed.tzinfo is None:
            consumed = consumed.replace(tzinfo=timezone.utc)
        now_utc = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
        dt = (now_utc - consumed).total_seconds() / 3600.0
        if dt < 0:
            # future-dated log — assume full dose pending
            total += float(d["caffeine_mg"])
        else:
            total += caffeine_at(dt, float(d["caffeine_mg"]), half_life_hours)
    return total


def project_at_bedtime(drinks: list[dict], now: datetime, bedtime: datetime,
                       half_life_hours: float) -> dict:
    """Return bedtime-state: hours from now, mg remaining, verdict."""
    now_utc = now if now.tzinfo else now.replace(tzinfo=timezone.utc)
    bed_utc = bedtime if bedtime.tzinfo else bedtime.replace(tzinfo=timezone.utc)
    hours_to_bed = (bed_utc - now_utc).total_seconds() / 3600.0
    if hours_to_bed <= 0:
        hours_to_bed = 0.0

    remaining = 0.0
    for d in drinks:
        consumed = _parse_iso(d["consumed_at"])
        if consumed.tzinfo is None:
            consumed = consumed.replace(tzinfo=timezone.utc)
        dt_bed = (bed_utc - consumed).total_seconds() / 3600.0
        if dt_bed < 0:
            remaining += 0.0  # consumed after bedtime — irrelevant for sleep
        else:
            remaining += caffeine_at(dt_bed, float(d["caffeine_mg"]), half_life_hours)
    return {"hours_to_bed": hours_to_bed, "mg_at_bedtime": remaining}


def today_intake_mg(drinks: list[dict], now: datetime) -> float:
    """Sum caffeine consumed since local 00:00 today."""
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    total = 0.0
    for d in drinks:
        consumed_local = _aware_utc(d["consumed_at"]).astimezone().replace(tzinfo=None)
        if consumed_local >= today_start:
            total += float(d["caffeine_mg"])
    return total


def optimal_cutoff(profile: dict, dose_mg: float = 100) -> datetime:
    """Latest time to drink `dose_mg` and still drop below target_mg by bedtime.

    Solve: dose * 0.5^((bed - t)/HL) = target
    (bed - t) = HL * log2(dose / target)
    """
    hl = float(profile["half_life_hours"])
    target = float(profile["target_sleep_mg"])
    if dose_mg <= 0 or hl <= 0 or target <= 0:
        return None
    hours_before_bed = hl * math.log2(dose_mg / target)
    bedtime = _today_bedtime(profile)
    return bedtime - timedelta(hours=hours_before_bed)


def _today_bedtime(profile: dict) -> datetime:
    h = int(profile["bedtime_hour"])
    m = int(profile["bedtime_minute"])
    today = datetime.now()
    bed = today.replace(hour=h, minute=m, second=0, microsecond=0)
    if bed < today:
        bed += timedelta(days=1)
    return bed


def decay_curve(drinks: list[dict], start: datetime, end: datetime,
                half_life_hours: float, points: int = 96) -> list[dict]:
    """Sample the total caffeine curve from start..end at `points` evenly spaced points."""
    if end <= start:
        return []
    delta = (end - start).total_seconds() / (points - 1)
    out = []
    for i in range(points):
        t = start + timedelta(seconds=delta * i)
        t_aware = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
        total = 0.0
        for d in drinks:
            consumed = _aware_utc(d["consumed_at"])
            dt = (t_aware - consumed).total_seconds() / 3600.0
            if dt < 0:
                total += 0.0
            else:
                total += caffeine_at(dt, float(d["caffeine_mg"]), half_life_hours)
        out.append({"t": t.isoformat(), "mg": round(total, 2)})
    return out


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------


def _parse_iso(s: str) -> datetime:
    s = s.replace("Z", "+00:00")
    return datetime.fromisoformat(s)


def _aware_utc(s: str) -> datetime:
    """Parse ISO string, normalize naive datetimes to UTC."""
    d = _parse_iso(s)
    if d.tzinfo is None:
        return d.replace(tzinfo=timezone.utc)
    return d


def _row_to_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    return {k: row[k] for k in row.keys()}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# --------------------------------------------------------------------------
# Score: 0-100 daily caffeine wellness score
# --------------------------------------------------------------------------

def daily_wellness_score(profile: dict, drinks_today: list[dict], now: datetime,
                         current_mg: float) -> dict:
    """Returns a 0-100 score across 5 axes with explanations."""
    today_mg = today_intake_mg(drinks_today, now)
    bedtime = _today_bedtime(profile)
    bed_proj = project_at_bedtime(drinks_today, now, bedtime, profile["half_life_hours"])
    target = float(profile["target_sleep_mg"])
    limit = float(profile["daily_limit_mg"])

    # Axis 1: Daily total — penalize going over limit
    if today_mg <= limit * 0.5:
        a1 = 100
    elif today_mg <= limit * 0.75:
        a1 = 85
    elif today_mg <= limit:
        a1 = 70
    elif today_mg <= limit * 1.25:
        a1 = 45
    else:
        a1 = max(0, 25 - (today_mg - limit * 1.25) / 5)

    # Axis 2: Sleep hygiene — bedtime mg vs target
    bed_mg = bed_proj["mg_at_bedtime"]
    if bed_mg <= target:
        a2 = 100
    elif bed_mg <= target * 2:
        a2 = 75
    elif bed_mg <= target * 4:
        a2 = 45
    elif bed_mg <= target * 8:
        a2 = 20
    else:
        a2 = max(0, 5 - (bed_mg - target * 8) / 50)

    # Axis 3: Distribution — penalize late-day doses
    late_doses = []
    bed_aware = bedtime if bedtime.tzinfo else bedtime.replace(tzinfo=timezone.utc)
    for d in drinks_today:
        consumed = _aware_utc(d["consumed_at"])
        hours_to_bed = (bed_aware - consumed).total_seconds() / 3600.0
        if 0 <= hours_to_bed <= 6:
            late_doses.append((float(d["caffeine_mg"]), hours_to_bed))
    if not late_doses:
        a3 = 100
    else:
        late_mg = sum(m for m, _ in late_doses)
        # 100mg in the last 6 hours loses ~10 points per 50mg, capped
        a3 = max(0, 100 - (late_mg / 5))

    # Axis 4: Crash risk — current high spike
    if current_mg <= 100:
        a4 = 100
    elif current_mg <= 200:
        a4 = 80
    elif current_mg <= 300:
        a4 = 55
    else:
        a4 = max(20, 55 - (current_mg - 300) / 8)

    # Axis 5: Consistency — regular daily intake is healthier than zero one day + 800mg the next
    # We don't have historical context in this call; use spread as proxy
    if not drinks_today:
        a5 = 80  # no caffeine is fine
    else:
        amounts = [float(d["caffeine_mg"]) for d in drinks_today]
        stdev = statistics.pstdev(amounts) if len(amounts) > 1 else 0
        # Lower variance → better. ~50mg stdev is ideal for moderate users.
        if stdev <= 60:
            a5 = 100
        elif stdev <= 120:
            a5 = 80
        else:
            a5 = max(40, 80 - (stdev - 120) / 4)

    axes = {
        "daily_total":   round(a1),
        "sleep_hygiene": round(a2),
        "timing":        round(a3),
        "crash_risk":    round(a4),
        "consistency":   round(a5),
    }
    overall = round(sum(axes.values()) / len(axes))

    if overall >= 85:
        verdict = "Optimal — your caffeine timing and totals support steady energy and good sleep."
    elif overall >= 70:
        verdict = "Good — minor tweaks (earlier cutoff or smaller late doses) could help."
    elif overall >= 50:
        verdict = "Mixed — at least one axis (sleep hygiene, total, or timing) is hurting you today."
    elif overall >= 30:
        verdict = "Poor — expect a rough crash or rough sleep tonight. Plan a caffeine-free day soon."
    else:
        verdict = "Critical — your system is overloaded. Skip caffeine for the next 12-18 hours."

    return {
        "overall": overall,
        "axes": axes,
        "verdict": verdict,
        "today_mg": round(today_mg),
        "current_mg": round(current_mg),
        "bedtime_mg": round(bed_mg),
        "hours_to_bed": round(bed_proj["hours_to_bed"], 1),
    }


# --------------------------------------------------------------------------
# Routes — pages
# --------------------------------------------------------------------------

@app.route("/")
def index():
    return render_template("index.html", categories=CATEGORY_DEFAULTS)


@app.route("/history")
def history():
    return render_template("history.html", categories=CATEGORY_DEFAULTS)


@app.route("/settings")
def settings():
    return render_template("settings.html")


# --------------------------------------------------------------------------
# Routes — API
# --------------------------------------------------------------------------

@app.route("/api/drinks", methods=["GET", "POST"])
def drinks():
    db = get_db()
    if request.method == "POST":
        body = request.get_json(force=True, silent=True) or {}
        try:
            name = str(body.get("name", "")).strip()[:80] or "Untitled drink"
            category = str(body.get("category", "custom")).strip()[:32]
            caffeine_mg = float(body.get("caffeine_mg", 0))
            volume_oz = body.get("volume_oz")
            volume_oz = float(volume_oz) if volume_oz not in (None, "") else None
            consumed_at = str(body.get("consumed_at") or _now_iso())
            notes = str(body.get("notes", "")).strip()[:500]
            if caffeine_mg < 0 or caffeine_mg > 1000:
                return jsonify({"error": "caffeine_mg must be 0..1000"}), 400
        except (TypeError, ValueError) as e:
            return jsonify({"error": f"bad input: {e}"}), 400
        cur = db.execute(
            """INSERT INTO drinks (name, category, caffeine_mg, volume_oz, consumed_at, notes)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (name, category, caffeine_mg, volume_oz, consumed_at, notes),
        )
        db.commit()
        return jsonify({"id": cur.lastrowid, "ok": True})
    else:
        rows = db.execute(
            "SELECT * FROM drinks ORDER BY consumed_at DESC LIMIT 200"
        ).fetchall()
        return jsonify([dict(r) for r in rows])


@app.route("/api/drinks/<int:drink_id>", methods=["DELETE"])
def delete_drink(drink_id):
    db = get_db()
    db.execute("DELETE FROM drinks WHERE id = ?", (drink_id,))
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/drinks/<int:drink_id>", methods=["PATCH"])
def update_drink(drink_id):
    db = get_db()
    body = request.get_json(force=True, silent=True) or {}
    fields = []
    values = []
    for key in ("name", "category", "notes"):
        if key in body:
            fields.append(f"{key} = ?")
            values.append(str(body[key])[:500])
    if "caffeine_mg" in body:
        fields.append("caffeine_mg = ?")
        values.append(float(body["caffeine_mg"]))
    if "consumed_at" in body:
        fields.append("consumed_at = ?")
        values.append(str(body["consumed_at"]))
    if not fields:
        return jsonify({"error": "no fields"}), 400
    values.append(drink_id)
    db.execute(f"UPDATE drinks SET {', '.join(fields)} WHERE id = ?", values)
    db.commit()
    return jsonify({"ok": True})


@app.route("/api/profile", methods=["GET", "PUT"])
def profile_api():
    db = get_db()
    if request.method == "PUT":
        body = request.get_json(force=True, silent=True) or {}
        try:
            bedtime_hour = int(body.get("bedtime_hour", 23))
            bedtime_minute = int(body.get("bedtime_minute", 0))
            sensitivity = str(body.get("sensitivity", "normal"))
            target_sleep_mg = float(body.get("target_sleep_mg", 50))
            half_life_hours = float(body.get("half_life_hours", HALF_LIFE_BY_SENSITIVITY.get(sensitivity, 5.0)))
            daily_limit_mg = float(body.get("daily_limit_mg", 400))
            weight_kg = body.get("weight_kg")
            weight_kg = float(weight_kg) if weight_kg not in (None, "") else None
        except (TypeError, ValueError) as e:
            return jsonify({"error": f"bad input: {e}"}), 400
        if sensitivity not in HALF_LIFE_BY_SENSITIVITY:
            return jsonify({"error": "invalid sensitivity"}), 400
        if not (0 <= bedtime_hour <= 23) or not (0 <= bedtime_minute <= 59):
            return jsonify({"error": "bad bedtime"}), 400
        db.execute(
            """UPDATE profile SET
                 bedtime_hour=?, bedtime_minute=?, sensitivity=?, target_sleep_mg=?,
                 half_life_hours=?, daily_limit_mg=?, weight_kg=?, updated_at=?
               WHERE id=1""",
            (bedtime_hour, bedtime_minute, sensitivity, target_sleep_mg,
             half_life_hours, daily_limit_mg, weight_kg, _now_iso()),
        )
        db.commit()
    row = db.execute("SELECT * FROM profile WHERE id=1").fetchone()
    prof = dict(row)
    # auto-fill half_life from sensitivity if user left default
    if prof["half_life_hours"] in (None, 0):
        prof["half_life_hours"] = HALF_LIFE_BY_SENSITIVITY[prof["sensitivity"]]
    return jsonify(prof)


@app.route("/api/state")
def state():
    """Composite state — current mg, today's drinks, score, curve, cutoff."""
    db = get_db()
    prof_row = db.execute("SELECT * FROM profile WHERE id=1").fetchone()
    prof = dict(prof_row)
    if prof["half_life_hours"] in (None, 0):
        prof["half_life_hours"] = HALF_LIFE_BY_SENSITIVITY[prof["sensitivity"]]

    now = datetime.now()
    # drinks in the last 36 hours (curve horizon)
    horizon_start = now - timedelta(hours=36)
    drinks = db.execute(
        "SELECT * FROM drinks WHERE consumed_at >= ? ORDER BY consumed_at ASC",
        (horizon_start.isoformat(),),
    ).fetchall()
    drinks_list = [dict(r) for r in drinks]

    current_mg = current_total_mg(drinks_list, now, prof["half_life_hours"])
    bedtime = _today_bedtime(prof)
    bed_proj = project_at_bedtime(drinks_list, now, bedtime, prof["half_life_hours"])
    score = daily_wellness_score(prof, drinks_list, now, current_mg)

    # cutoff for a standard 100mg dose
    cutoff = optimal_cutoff(prof, dose_mg=100)

    # curve from 12h ago to bedtime+2h
    curve_start = now - timedelta(hours=12)
    curve_end = bedtime + timedelta(hours=2)
    curve = decay_curve(drinks_list, curve_start, curve_end, prof["half_life_hours"], points=120)

    # today's drinks only (local time)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_drinks = []
    for d in drinks_list:
        consumed_local = _aware_utc(d["consumed_at"]).astimezone().replace(tzinfo=None)
        if consumed_local >= today_start:
            today_drinks.append(d)

    return jsonify({
        "now": now.isoformat(),
        "bedtime": bedtime.isoformat(),
        "profile": prof,
        "current_mg": round(current_mg, 1),
        "today_mg": round(today_intake_mg(drinks_list, now), 1),
        "bedtime_mg": round(bed_proj["mg_at_bedtime"], 1),
        "hours_to_bed": round(bed_proj["hours_to_bed"], 1),
        "score": score,
        "cutoff_100mg_iso": cutoff.isoformat() if cutoff else None,
        "cutoff_100mg_hours_before_bed": round((bedtime - cutoff).total_seconds() / 3600, 1) if cutoff else None,
        "drinks_today": today_drinks,
        "drinks_recent": drinks_list,
        "curve": curve,
        "curve_start": curve_start.isoformat(),
        "curve_end": curve_end.isoformat(),
        "categories": CATEGORY_DEFAULTS,
    })


@app.route("/api/insights")
def insights():
    """Generate 3-5 contextual insights based on current state."""
    db = get_db()
    prof = dict(db.execute("SELECT * FROM profile WHERE id=1").fetchone())
    if prof["half_life_hours"] in (None, 0):
        prof["half_life_hours"] = HALF_LIFE_BY_SENSITIVITY[prof["sensitivity"]]
    now = datetime.now()
    horizon = now - timedelta(hours=36)
    drinks = [dict(r) for r in db.execute(
        "SELECT * FROM drinks WHERE consumed_at >= ? ORDER BY consumed_at ASC",
        (horizon.isoformat(),),
    ).fetchall()]
    out = []
    bedtime = _today_bedtime(prof)
    bed_proj = project_at_bedtime(drinks, now, bedtime, prof["half_life_hours"])
    current_mg = current_total_mg(drinks, now, prof["half_life_hours"])
    today_mg = today_intake_mg(drinks, now)
    target = float(prof["target_sleep_mg"])

    # Sleep insight
    if bed_proj["mg_at_bedtime"] > target:
        diff = bed_proj["mg_at_bedtime"] - target
        out.append({
            "kind": "warning",
            "title": f"{round(bed_proj['mg_at_bedtime'])}mg at bedtime",
            "body": f"That's {round(diff)}mg over your {round(target)}mg sleep target. Expect delayed sleep onset and shallower deep sleep.",
        })
    elif bed_proj["mg_at_bedtime"] > 0:
        out.append({
            "kind": "good",
            "title": "Sleep-safe",
            "body": f"Projected {round(bed_proj['mg_at_bedtime'])}mg at bedtime — under your {round(target)}mg target.",
        })

    # Total intake insight
    if today_mg > prof["daily_limit_mg"]:
        out.append({
            "kind": "warning",
            "title": f"Over daily limit ({round(today_mg)}mg)",
            "body": f"You've crossed {round(prof['daily_limit_mg'])}mg. Consider skipping tomorrow's morning cup.",
        })
    elif today_mg > prof["daily_limit_mg"] * 0.75 and now.hour < 18:
        out.append({
            "kind": "info",
            "title": "Approaching daily limit",
            "body": f"{round(today_mg)}mg of {round(prof['daily_limit_mg'])}mg used. Switch to decaf or water after this.",
        })

    # Cutoff insight
    cutoff = optimal_cutoff(prof, dose_mg=100)
    if cutoff:
        if now < cutoff:
            out.append({
                "kind": "info",
                "title": "Cutoff window",
                "body": f"For a standard 100mg dose, drink before {cutoff.strftime('%H:%M')} to clear by bedtime.",
            })
        else:
            out.append({
                "kind": "warning",
                "title": "Past today's cutoff",
                "body": "You're past the window where a normal dose clears by bedtime. Stick to decaf (<10mg) now.",
            })

    # Current peak
    if current_mg > 200:
        out.append({
            "kind": "info",
            "title": f"Currently {round(current_mg)}mg",
            "body": "You're at peak stimulation. Avoid stacking more caffeine for at least 90 minutes.",
        })

    # Late-dose insight
    late = []
    for d in drinks:
        consumed = _parse_iso(d["consumed_at"])
        if consumed.tzinfo is None:
            consumed = consumed.replace(tzinfo=timezone.utc)
        hours_to_bed = (bedtime - consumed).total_seconds() / 3600.0
        if 0 <= hours_to_bed <= 6:
            late.append((d["name"], float(d["caffeine_mg"]), round(hours_to_bed, 1)))
    if late:
        names = ", ".join(f"{n} ({m}mg, {h}h before bed)" for n, m, h in late)
        out.append({
            "kind": "info",
            "title": "Late doses detected",
            "body": f"You had: {names}. These still contribute to bedtime load.",
        })

    # Empty-day nudge
    if not drinks:
        out.append({
            "kind": "good",
            "title": "Caffeine-free window",
            "body": "No caffeine logged in the last 36 hours — perfect recovery for adenosine receptors.",
        })

    # Sensitivity note
    if prof["sensitivity"] == "slow":
        out.append({
            "kind": "info",
            "title": "Slow metabolizer",
            "body": f"Your {prof['half_life_hours']}h half-life means caffeine sticks around longer. Tighten your cutoff.",
        })

    return jsonify({"insights": out[:6]})


@app.route("/api/stats")
def stats():
    """7-day rolling stats: daily totals, daily averages, peak day."""
    db = get_db()
    now = datetime.now()
    cutoff = now - timedelta(days=7)
    rows = db.execute(
        "SELECT * FROM drinks WHERE consumed_at >= ? ORDER BY consumed_at ASC",
        (cutoff.isoformat(),),
    ).fetchall()
    by_day: dict[str, float] = {}
    counts_by_day: dict[str, int] = {}
    for r in rows:
        consumed = _parse_iso(r["consumed_at"])
        if consumed.tzinfo is None:
            consumed = consumed.replace(tzinfo=timezone.utc)
        local = consumed.astimezone().replace(tzinfo=None)
        key = local.strftime("%Y-%m-%d")
        by_day[key] = by_day.get(key, 0.0) + float(r["caffeine_mg"])
        counts_by_day[key] = counts_by_day.get(key, 0) + 1
    # fill missing days
    days = []
    for i in range(7):
        d = (now - timedelta(days=i)).strftime("%Y-%m-%d")
        days.append({
            "date": d,
            "mg": round(by_day.get(d, 0.0), 1),
            "count": counts_by_day.get(d, 0),
        })
    days.reverse()
    total = sum(d["mg"] for d in days)
    peak = max(days, key=lambda x: x["mg"]) if days else None
    avg = total / 7.0
    return jsonify({
        "days": days,
        "weekly_total_mg": round(total, 1),
        "weekly_avg_mg_per_day": round(avg, 1),
        "peak_day": peak,
    })


@app.route("/api/export")
def export():
    fmt = request.args.get("format", "json")
    db = get_db()
    prof = dict(db.execute("SELECT * FROM profile WHERE id=1").fetchone())
    drinks = [dict(r) for r in db.execute("SELECT * FROM drinks ORDER BY consumed_at DESC").fetchall()]
    if fmt == "json":
        return app.response_class(
            json.dumps({"profile": prof, "drinks": drinks}, indent=2, default=str),
            mimetype="application/json",
        )
    if fmt == "md":
        lines = ["# caffeine-clock export\n",
                 f"Generated: {datetime.now().isoformat()}\n",
                 f"## Profile\n",
                 f"- Bedtime: {prof['bedtime_hour']:02d}:{prof['bedtime_minute']:02d}",
                 f"- Sensitivity: {prof['sensitivity']} (HL {prof['half_life_hours']}h)",
                 f"- Sleep target: {prof['target_sleep_mg']}mg",
                 f"- Daily limit: {prof['daily_limit_mg']}mg\n",
                 f"## Drinks ({len(drinks)})\n"]
        for d in drinks:
            lines.append(f"- **{d['consumed_at']}** — {d['name']} ({d['category']}): {d['caffeine_mg']}mg"
                         + (f" [{d['volume_oz']}oz]" if d.get('volume_oz') else "")
                         + (f" — {d['notes']}" if d.get('notes') else ""))
        return app.response_class("\n".join(lines), mimetype="text/markdown")
    return jsonify({"error": "unsupported format"}), 400


# --------------------------------------------------------------------------
# Entry
# --------------------------------------------------------------------------

if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", "5071"))
    app.run(host="127.0.0.1", port=port, debug=True)
