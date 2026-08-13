// caffeine-clock — settings

async function fetchJSON(url, opts) {
  const res = await fetch(url, opts);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

async function load() {
  const prof = await fetchJSON("/api/profile");
  const form = document.getElementById("profile-form");
  form.bedtime_hour.value = prof.bedtime_hour;
  form.bedtime_minute.value = prof.bedtime_minute;
  form.sensitivity.value = prof.sensitivity;
  form.half_life_hours.value = prof.half_life_hours;
  form.target_sleep_mg.value = prof.target_sleep_mg;
  form.daily_limit_mg.value = prof.daily_limit_mg;
  form.weight_kg.value = prof.weight_kg || "";
}

document.getElementById("profile-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const body = {
    bedtime_hour: parseInt(fd.get("bedtime_hour")),
    bedtime_minute: parseInt(fd.get("bedtime_minute")),
    sensitivity: fd.get("sensitivity"),
    half_life_hours: parseFloat(fd.get("half_life_hours")),
    target_sleep_mg: parseFloat(fd.get("target_sleep_mg")),
    daily_limit_mg: parseFloat(fd.get("daily_limit_mg")),
    weight_kg: fd.get("weight_kg") ? parseFloat(fd.get("weight_kg")) : null,
  };
  await fetchJSON("/api/profile", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const status = document.getElementById("profile-status");
  status.textContent = "Saved.";
  setTimeout(() => (status.textContent = ""), 2000);
});

load();
