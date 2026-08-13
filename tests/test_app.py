"""
caffeine-clock unit tests.

Run: python -m unittest tests.test_app -v
"""

import json
import math
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

# make parent importable
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_module  # noqa: E402


class CaffeineMathTests(unittest.TestCase):
    def test_decay_at_zero(self):
        self.assertAlmostEqual(app_module.caffeine_at(0, 100, 5.0), 100.0)

    def test_decay_one_half_life(self):
        self.assertAlmostEqual(app_module.caffeine_at(5, 100, 5.0), 50.0)

    def test_decay_two_half_lives(self):
        self.assertAlmostEqual(app_module.caffeine_at(10, 100, 5.0), 25.0)

    def test_decay_negative_time_is_zero(self):
        self.assertEqual(app_module.caffeine_at(-2, 100, 5.0), 0.0)

    def test_decay_long_horizon(self):
        # After 24 hours with 5h half-life: ~7.6mg
        val = app_module.caffeine_at(24, 100, 5.0)
        self.assertAlmostEqual(val, 100 * (0.5 ** (24 / 5)), places=5)

    def test_slow_vs_fast(self):
        # Slow metabolizer has more caffeine at same time
        fast = app_module.caffeine_at(8, 200, 4.0)
        slow = app_module.caffeine_at(8, 200, 7.0)
        self.assertGreater(slow, fast)


class ProfileSensitivityTests(unittest.TestCase):
    def test_all_sensitivities_have_half_life(self):
        for s in ("fast", "normal", "slow"):
            self.assertIn(s, app_module.HALF_LIFE_BY_SENSITIVITY)
            self.assertGreater(app_module.HALF_LIFE_BY_SENSITIVITY[s], 0)

    def test_slow_greater_than_normal_greater_than_fast(self):
        self.assertLess(
            app_module.HALF_LIFE_BY_SENSITIVITY["fast"],
            app_module.HALF_LIFE_BY_SENSITIVITY["normal"],
        )
        self.assertLess(
            app_module.HALF_LIFE_BY_SENSITIVITY["normal"],
            app_module.HALF_LIFE_BY_SENSITIVITY["slow"],
        )


class CategoryDefaultsTests(unittest.TestCase):
    def test_all_categories_have_required_fields(self):
        for cat, spec in app_module.CATEGORY_DEFAULTS.items():
            self.assertIn("mg", spec)
            self.assertIn("oz", spec)
            self.assertIn("label", spec)
            self.assertGreater(spec["mg"], 0)

    def test_espresso_smaller_than_coffee(self):
        self.assertLess(
            app_module.CATEGORY_DEFAULTS["espresso"]["mg"],
            app_module.CATEGORY_DEFAULTS["coffee"]["mg"],
        )

    def test_decaf_minimal(self):
        self.assertLess(app_module.CATEGORY_DEFAULTS["decaf"]["mg"], 10)

    def test_pre_workout_strong(self):
        self.assertGreater(app_module.CATEGORY_DEFAULTS["pre_workout"]["mg"], 150)


class CurrentTotalTests(unittest.TestCase):
    def test_zero_drinks_zero_mg(self):
        now = datetime(2026, 8, 12, 10, 0, tzinfo=timezone.utc)
        self.assertEqual(app_module.current_total_mg([], now, 5.0), 0.0)

    def test_sum_of_independent_drinks(self):
        now = datetime(2026, 8, 12, 10, 0, tzinfo=timezone.utc)
        drinks = [
            {"caffeine_mg": 100, "consumed_at": now.isoformat()},
            {"caffeine_mg": 50, "consumed_at": now.isoformat()},
        ]
        self.assertAlmostEqual(app_module.current_total_mg(drinks, now, 5.0), 150.0)

    def test_decay_applied_per_drink(self):
        now = datetime(2026, 8, 12, 10, 0, tzinfo=timezone.utc)
        drinks = [
            {"caffeine_mg": 100, "consumed_at": (now - timedelta(hours=5)).isoformat()},
        ]
        self.assertAlmostEqual(app_module.current_total_mg(drinks, now, 5.0), 50.0)


class BedtimeProjectionTests(unittest.TestCase):
    def test_no_drinks_zero_bedtime(self):
        now = datetime(2026, 8, 12, 20, 0, tzinfo=timezone.utc)
        bed = datetime(2026, 8, 12, 23, 0, tzinfo=timezone.utc)
        proj = app_module.project_at_bedtime([], now, bed, 5.0)
        self.assertEqual(proj["mg_at_bedtime"], 0.0)
        self.assertAlmostEqual(proj["hours_to_bed"], 3.0)

    def test_post_bedtime_drink_doesnt_count(self):
        now = datetime(2026, 8, 12, 22, 0, tzinfo=timezone.utc)
        bed = datetime(2026, 8, 12, 23, 0, tzinfo=timezone.utc)
        # drink after bedtime
        drinks = [{"caffeine_mg": 200, "consumed_at": (now + timedelta(hours=2)).isoformat()}]
        proj = app_module.project_at_bedtime(drinks, now, bed, 5.0)
        self.assertEqual(proj["mg_at_bedtime"], 0.0)

    def test_decay_through_night(self):
        # coffee at 8am, sleep at 11pm (15h later), 5h half-life
        now = datetime(2026, 8, 12, 8, 0, tzinfo=timezone.utc)
        bed = datetime(2026, 8, 12, 23, 0, tzinfo=timezone.utc)
        drinks = [{"caffeine_mg": 100, "consumed_at": now.isoformat()}]
        proj = app_module.project_at_bedtime(drinks, now, bed, 5.0)
        expected = 100 * (0.5 ** (15 / 5))  # 12.5mg
        self.assertAlmostEqual(proj["mg_at_bedtime"], expected, places=5)


class TodayIntakeTests(unittest.TestCase):
    def test_today_only(self):
        now = datetime(2026, 8, 12, 14, 0)
        drinks = [
            {"caffeine_mg": 100, "consumed_at": now.replace(hour=8).isoformat()},
            {"caffeine_mg": 50, "consumed_at": (now - timedelta(days=1)).isoformat()},
        ]
        # The yesterday drink has tzinfo None → treated as UTC; should be excluded
        self.assertEqual(app_module.today_intake_mg(drinks, now), 100.0)


class CutoffTests(unittest.TestCase):
    def test_cutoff_solves_decay_equation(self):
        prof = {
            "bedtime_hour": 23, "bedtime_minute": 0,
            "target_sleep_mg": 50, "half_life_hours": 5.0,
        }
        cutoff = app_module.optimal_cutoff(prof, dose_mg=100)
        # cutoff should be 5h before bedtime (log2(100/50) = 1, * 5h = 5h)
        today = datetime.now()
        expected_bed = today.replace(hour=23, minute=0, second=0, microsecond=0)
        if expected_bed < today:
            expected_bed += timedelta(days=1)
        expected_cutoff = expected_bed - timedelta(hours=5)
        self.assertAlmostEqual(
            (cutoff - expected_cutoff).total_seconds(), 0, delta=2
        )

    def test_larger_dose_earlier_cutoff(self):
        prof = {
            "bedtime_hour": 23, "bedtime_minute": 0,
            "target_sleep_mg": 50, "half_life_hours": 5.0,
        }
        c_small = app_module.optimal_cutoff(prof, dose_mg=100)
        c_large = app_module.optimal_cutoff(prof, dose_mg=200)
        self.assertLess(c_large, c_small)  # earlier cutoff for bigger dose


class DecayCurveTests(unittest.TestCase):
    def test_curve_has_correct_point_count(self):
        start = datetime(2026, 8, 12, 8, 0)
        end = datetime(2026, 8, 12, 22, 0)
        drinks = []
        curve = app_module.decay_curve(drinks, start, end, 5.0, points=50)
        self.assertEqual(len(curve), 50)

    def test_curve_monotone_after_consumption(self):
        # After consumption with no further doses, curve should be monotonically decreasing
        start = datetime(2026, 8, 12, 8, 0)
        end = datetime(2026, 8, 12, 22, 0)
        drinks = [{"caffeine_mg": 200, "consumed_at": start.isoformat()}]
        curve = app_module.decay_curve(drinks, start, end, 5.0, points=50)
        for i in range(1, len(curve)):
            self.assertGreaterEqual(curve[i-1]["mg"], curve[i]["mg"])

    def test_curve_inverted_range(self):
        # If end <= start, return empty
        start = datetime(2026, 8, 12, 12, 0)
        end = datetime(2026, 8, 12, 8, 0)
        self.assertEqual(app_module.decay_curve([], start, end, 5.0), [])


class ScoreTests(unittest.TestCase):
    def test_clean_state_high_score(self):
        prof = {
            "bedtime_hour": 23, "bedtime_minute": 0,
            "sensitivity": "normal", "half_life_hours": 5.0,
            "target_sleep_mg": 50, "daily_limit_mg": 400,
        }
        now = datetime(2026, 8, 12, 14, 0)
        score = app_module.daily_wellness_score(prof, [], now, 0.0)
        self.assertGreaterEqual(score["overall"], 70)

    def test_overload_low_score(self):
        prof = {
            "bedtime_hour": 23, "bedtime_minute": 0,
            "sensitivity": "normal", "half_life_hours": 5.0,
            "target_sleep_mg": 50, "daily_limit_mg": 400,
        }
        now = datetime(2026, 8, 12, 21, 0)
        # 5 drinks totaling 800mg in last 6 hours
        drinks = [
            {"caffeine_mg": 200, "consumed_at": (now - timedelta(hours=2)).isoformat()},
            {"caffeine_mg": 200, "consumed_at": (now - timedelta(hours=3)).isoformat()},
            {"caffeine_mg": 200, "consumed_at": (now - timedelta(hours=4)).isoformat()},
            {"caffeine_mg": 200, "consumed_at": (now - timedelta(hours=5)).isoformat()},
        ]
        score = app_module.daily_wellness_score(prof, drinks, now, 700)
        self.assertLess(score["overall"], 50)

    def test_axes_all_present(self):
        prof = {
            "bedtime_hour": 23, "bedtime_minute": 0,
            "sensitivity": "normal", "half_life_hours": 5.0,
            "target_sleep_mg": 50, "daily_limit_mg": 400,
        }
        now = datetime(2026, 8, 12, 14, 0)
        score = app_module.daily_wellness_score(prof, [], now, 0.0)
        for k in ("daily_total", "sleep_hygiene", "timing", "crash_risk", "consistency"):
            self.assertIn(k, score["axes"])
            self.assertGreaterEqual(score["axes"][k], 0)
            self.assertLessEqual(score["axes"][k], 100)


class FlaskRoutesTests(unittest.TestCase):
    """Use a fresh DB per test class."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        cls._tmp.close()
        app_module.DB_PATH = cls._tmp.name
        app_module.init_db()
        cls.client = app_module.app.test_client()

    @classmethod
    def tearDownClass(cls):
        os.unlink(cls._tmp.name)

    def test_index_renders(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"caffeine-clock", r.data)

    def test_history_renders(self):
        r = self.client.get("/history")
        self.assertEqual(r.status_code, 200)

    def test_settings_renders(self):
        r = self.client.get("/settings")
        self.assertEqual(r.status_code, 200)

    def test_log_and_list_drinks(self):
        r = self.client.post("/api/drinks", json={
            "name": "Test coffee",
            "category": "coffee",
            "caffeine_mg": 95,
            "volume_oz": 8,
        })
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])

        r = self.client.get("/api/drinks")
        self.assertEqual(r.status_code, 200)
        drinks = r.get_json()
        self.assertGreater(len(drinks), 0)
        self.assertEqual(drinks[0]["caffeine_mg"], 95)

    def test_log_negative_caffeine_rejected(self):
        r = self.client.post("/api/drinks", json={
            "name": "Bad", "category": "coffee", "caffeine_mg": -10,
        })
        self.assertEqual(r.status_code, 400)

    def test_log_over_1000_rejected(self):
        r = self.client.post("/api/drinks", json={
            "name": "Bad", "category": "coffee", "caffeine_mg": 9999,
        })
        self.assertEqual(r.status_code, 400)

    def test_delete_drink(self):
        r = self.client.post("/api/drinks", json={
            "name": "Temp", "category": "tea_green", "caffeine_mg": 28,
        })
        did = r.get_json()["id"]
        r = self.client.delete(f"/api/drinks/{did}")
        self.assertEqual(r.status_code, 200)

    def test_profile_default(self):
        r = self.client.get("/api/profile")
        self.assertEqual(r.status_code, 200)
        p = r.get_json()
        self.assertEqual(p["sensitivity"], "normal")
        self.assertEqual(p["bedtime_hour"], 23)

    def test_profile_update(self):
        r = self.client.put("/api/profile", json={
            "bedtime_hour": 22, "bedtime_minute": 30,
            "sensitivity": "slow",
            "target_sleep_mg": 30, "half_life_hours": 7.0,
            "daily_limit_mg": 300, "weight_kg": 70,
        })
        self.assertEqual(r.status_code, 200)
        r = self.client.get("/api/profile")
        p = r.get_json()
        self.assertEqual(p["bedtime_hour"], 22)
        self.assertEqual(p["sensitivity"], "slow")
        self.assertEqual(p["half_life_hours"], 7.0)

    def test_profile_invalid_sensitivity(self):
        r = self.client.put("/api/profile", json={"sensitivity": "extreme"})
        self.assertEqual(r.status_code, 400)

    def test_profile_invalid_bedtime(self):
        r = self.client.put("/api/profile", json={"bedtime_hour": 99})
        self.assertEqual(r.status_code, 400)

    def test_state_returns_composite(self):
        # log a drink first
        self.client.post("/api/drinks", json={
            "name": "Morning cup", "category": "coffee", "caffeine_mg": 95,
        })
        r = self.client.get("/api/state")
        self.assertEqual(r.status_code, 200)
        s = r.get_json()
        for key in ("now", "bedtime", "profile", "current_mg", "today_mg",
                    "bedtime_mg", "score", "cutoff_100mg_iso", "curve"):
            self.assertIn(key, s)

    def test_state_curve_is_ordered(self):
        r = self.client.get("/api/state")
        s = r.get_json()
        ts = [p["t"] for p in s["curve"]]
        self.assertEqual(ts, sorted(ts))

    def test_insights_returns_list(self):
        r = self.client.get("/api/insights")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertIsInstance(data["insights"], list)

    def test_stats_has_7_days(self):
        r = self.client.get("/api/stats")
        self.assertEqual(r.status_code, 200)
        s = r.get_json()
        self.assertEqual(len(s["days"]), 7)
        for d in s["days"]:
            self.assertIn("date", d)
            self.assertIn("mg", d)
            self.assertIn("count", d)

    def test_export_json(self):
        r = self.client.get("/api/export?format=json")
        self.assertEqual(r.status_code, 200)
        data = json.loads(r.data)
        self.assertIn("profile", data)
        self.assertIn("drinks", data)

    def test_export_md(self):
        r = self.client.get("/api/export?format=md")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"caffeine-clock export", r.data)

    def test_export_bad_format(self):
        r = self.client.get("/api/export?format=xml")
        self.assertEqual(r.status_code, 400)

    def test_update_drink(self):
        r = self.client.post("/api/drinks", json={
            "name": "Update me", "category": "coffee", "caffeine_mg": 95,
        })
        did = r.get_json()["id"]
        r = self.client.patch(f"/api/drinks/{did}", json={"caffeine_mg": 50})
        self.assertEqual(r.status_code, 200)
        r = self.client.get("/api/drinks")
        drink = next(d for d in r.get_json() if d["id"] == did)
        self.assertEqual(drink["caffeine_mg"], 50.0)


if __name__ == "__main__":
    unittest.main()
