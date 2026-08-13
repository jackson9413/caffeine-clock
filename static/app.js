// caffeine-clock — live dashboard

const CIRC = 2 * Math.PI * 52; // r=52

async function fetchJSON(url, opts) {
  const res = await fetch(url, opts);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

function fmtLocal(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" });
}
function fmtTime(iso) {
  if (!iso) return "—";
  return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
function relTime(iso) {
  if (!iso) return "—";
  const ms = Date.now() - new Date(iso).getTime();
  const min = Math.round(ms / 60000);
  if (min < 1) return "just now";
  if (min < 60) return `${min}m ago`;
  const h = Math.floor(min / 60);
  if (h < 24) return `${h}h ago`;
  return `${Math.floor(h / 24)}d ago`;
}

function scoreColor(s) {
  if (s >= 85) return "var(--good)";
  if (s >= 70) return "var(--accent)";
  if (s >= 50) return "var(--warn)";
  return "var(--bad)";
}

function renderScore(score) {
  const num = document.getElementById("score-num");
  const ring = document.getElementById("score-ring-fg");
  const verdict = document.getElementById("verdict");
  num.textContent = score.overall;
  num.style.color = scoreColor(score.overall);
  ring.style.stroke = scoreColor(score.overall);
  ring.style.strokeDashoffset = CIRC * (1 - score.overall / 100);
  verdict.textContent = score.verdict;

  document.getElementById("current-mg").textContent = score.current_mg;
  document.getElementById("bedtime-mg").textContent = score.bedtime_mg;
  document.getElementById("today-mg").textContent = score.today_mg;
  document.getElementById("hours-to-bed").textContent = score.hours_to_bed;
}

function renderAxes(score) {
  const ul = document.getElementById("axes");
  ul.innerHTML = "";
  const labels = {
    daily_total:   "Daily total",
    sleep_hygiene: "Sleep hygiene",
    timing:        "Timing",
    crash_risk:    "Crash risk",
    consistency:   "Consistency",
  };
  for (const [k, v] of Object.entries(score.axes)) {
    const li = document.createElement("li");
    li.innerHTML = `
      <span class="label">${labels[k] || k}</span>
      <span class="bar"><span class="fill" style="width:${v}%; background:${scoreColor(v)}"></span></span>
      <span class="val" style="color:${scoreColor(v)}">${v}</span>
    `;
    ul.appendChild(li);
  }
}

function renderCutoff(state) {
  const body = document.getElementById("cutoff-body");
  if (!state.cutoff_100mg_iso) {
    body.innerHTML = "Adjust bedtime and target in Settings to see your cutoff window.";
    return;
  }
  const cut = new Date(state.cutoff_100mg_iso);
  const hours = state.cutoff_100mg_hours_before_bed;
  const nowMs = Date.now();
  if (cut.getTime() < nowMs) {
    body.innerHTML = `Past today's cutoff. <strong>${fmtTime(state.cutoff_100mg_iso)}</strong> was the last call for a 100mg dose (${hours}h before bed).`;
  } else {
    body.innerHTML = `For a standard 100mg dose, drink by <strong>${fmtTime(state.cutoff_100mg_iso)}</strong> (${hours}h before bed).`;
  }
}

function renderInsights(items) {
  const ul = document.getElementById("insights");
  ul.innerHTML = "";
  if (!items.length) {
    ul.innerHTML = '<li class="good"><div class="title">All quiet</div><div class="body">No red flags right now.</div></li>';
    return;
  }
  for (const it of items) {
    const li = document.createElement("li");
    li.className = it.kind;
    li.innerHTML = `<div class="title">${escapeHtml(it.title)}</div><div class="body">${escapeHtml(it.body)}</div>`;
    ul.appendChild(li);
  }
}

function renderTodayDrinks(drinks) {
  const wrap = document.getElementById("drinks-today");
  if (!drinks.length) {
    wrap.innerHTML = '<p class="muted">Nothing logged yet today.</p>';
    return;
  }
  wrap.innerHTML = "";
  for (const d of drinks) {
    const row = document.createElement("div");
    row.className = "drink-row";
    row.innerHTML = `
      <span class="when">${fmtTime(d.consumed_at)}</span>
      <span class="name">${escapeHtml(d.name)} <span class="muted small">${d.category}</span></span>
      <span class="mg-val">${d.caffeine_mg}mg</span>
      <button class="del" data-id="${d.id}" title="Delete">×</button>
    `;
    wrap.appendChild(row);
  }
  wrap.querySelectorAll(".del").forEach(btn => {
    btn.addEventListener("click", async () => {
      const id = btn.dataset.id;
      if (!confirm("Delete this drink?")) return;
      await fetchJSON(`/api/drinks/${id}`, { method: "DELETE" });
      await refreshAll();
    });
  });
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}

function drawCurve(state) {
  const canvas = document.getElementById("curve");
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.clientWidth;
  const H = 320;
  canvas.width = W * dpr;
  canvas.height = H * dpr;
  canvas.style.height = H + "px";
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, W, H);

  const pts = state.curve;
  if (!pts.length) return;

  const t0 = new Date(state.curve_start).getTime();
  const t1 = new Date(state.curve_end).getTime();
  const tNow = new Date(state.now).getTime();
  const tBed = new Date(state.bedtime).getTime();

  let maxMg = Math.max(
    state.profile.daily_limit_mg,
    ...pts.map(p => p.mg),
    50
  );
  maxMg = Math.ceil(maxMg / 50) * 50;

  const xMap = t => 50 + ((t - t0) / (t1 - t0)) * (W - 70);
  const yMap = mg => H - 40 - (mg / maxMg) * (H - 60);

  // grid
  ctx.strokeStyle = "var(--border)";
  ctx.lineWidth = 1;
  ctx.fillStyle = "var(--muted)";
  ctx.font = "11px sans-serif";
  for (let g = 0; g <= maxMg; g += 100) {
    const y = yMap(g);
    ctx.beginPath();
    ctx.moveTo(50, y); ctx.lineTo(W - 20, y); ctx.stroke();
    ctx.fillText(`${g}mg`, 8, y + 4);
  }

  // daily limit
  ctx.strokeStyle = "rgba(214,90,74,0.5)";
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  ctx.moveTo(50, yMap(state.profile.daily_limit_mg));
  ctx.lineTo(W - 20, yMap(state.profile.daily_limit_mg));
  ctx.stroke();
  ctx.fillStyle = "var(--bad)";
  ctx.fillText("limit", W - 50, yMap(state.profile.daily_limit_mg) - 4);

  // target line
  ctx.strokeStyle = "rgba(106,169,212,0.6)";
  ctx.setLineDash([3, 3]);
  ctx.beginPath();
  ctx.moveTo(50, yMap(state.profile.target_sleep_mg));
  ctx.lineTo(W - 20, yMap(state.profile.target_sleep_mg));
  ctx.stroke();
  ctx.fillStyle = "var(--info)";
  ctx.fillText("target", W - 60, yMap(state.profile.target_sleep_mg) - 4);

  ctx.setLineDash([]);

  // bedtime vertical
  if (tBed >= t0 && tBed <= t1) {
    ctx.strokeStyle = "rgba(138,122,212,0.7)";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(xMap(tBed), 20); ctx.lineTo(xMap(tBed), H - 20); ctx.stroke();
    ctx.fillStyle = "var(--sleep)";
    ctx.fillText("bedtime", xMap(tBed) - 24, 14);
  }

  // now vertical
  ctx.strokeStyle = "rgba(243,231,211,0.35)";
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(xMap(tNow), 20); ctx.lineTo(xMap(tNow), H - 20); ctx.stroke();
  ctx.fillStyle = "var(--text)";
  ctx.fillText("now", xMap(tNow) - 12, H - 6);

  // drink markers
  for (const d of state.drinks_recent) {
    const t = new Date(d.consumed_at).getTime();
    if (t < t0 || t > t1) continue;
    const x = xMap(t);
    ctx.fillStyle = "var(--accent2)";
    ctx.beginPath();
    ctx.arc(x, H - 20, 4, 0, 2 * Math.PI);
    ctx.fill();
  }

  // curve
  ctx.strokeStyle = "var(--accent)";
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  pts.forEach((p, i) => {
    const t = new Date(p.t).getTime();
    const x = xMap(t);
    const y = yMap(p.mg);
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  // fill
  ctx.fillStyle = "rgba(212,160,92,0.12)";
  ctx.lineTo(xMap(t1), H - 20);
  ctx.lineTo(xMap(t0), H - 20);
  ctx.closePath();
  ctx.fill();

  // current dot
  const curPts = pts.filter(p => Math.abs(new Date(p.t).getTime() - tNow) < 60000);
  if (curPts.length) {
    const p = curPts[0];
    const x = xMap(new Date(p.t).getTime());
    const y = yMap(p.mg);
    ctx.fillStyle = "var(--accent)";
    ctx.beginPath();
    ctx.arc(x, y, 6, 0, 2 * Math.PI);
    ctx.fill();
    ctx.fillStyle = "var(--bg)";
    ctx.beginPath();
    ctx.arc(x, y, 2, 0, 2 * Math.PI);
    ctx.fill();
  }

  // x-axis labels (hours)
  ctx.fillStyle = "var(--muted)";
  const startH = new Date(t0);
  for (let h = 0; h <= 16; h += 2) {
    const t = startH.getTime() + h * 3600000;
    if (t > t1) break;
    const x = xMap(t);
    const label = new Date(t).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    ctx.fillText(label, x - 18, H - 4);
  }
}

async function refreshAll() {
  try {
    const [state, ins] = await Promise.all([
      fetchJSON("/api/state"),
      fetchJSON("/api/insights"),
    ]);
    renderScore(state.score);
    renderAxes(state.score);
    renderCutoff(state);
    renderInsights(ins.insights);
    renderTodayDrinks(state.drinks_today);
    drawCurve(state);
  } catch (e) {
    console.error(e);
  }
}

// Quick log buttons
document.querySelectorAll(".quick").forEach(btn => {
  btn.addEventListener("click", async () => {
    const cat = btn.dataset.cat;
    const mg = parseFloat(btn.dataset.mg);
    const oz = btn.dataset.oz ? parseFloat(btn.dataset.oz) : null;
    const label = btn.querySelector("div:nth-child(2)")?.textContent || cat;
    await fetchJSON("/api/drinks", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        name: label,
        category: cat,
        caffeine_mg: mg,
        volume_oz: oz,
        consumed_at: new Date().toISOString(),
      }),
    });
    await refreshAll();
  });
});

// Custom form
const form = document.getElementById("custom-form");
form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(form);
  let consumed = fd.get("consumed_at");
  if (!consumed) consumed = new Date().toISOString();
  else consumed = new Date(consumed).toISOString();
  await fetchJSON("/api/drinks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: fd.get("name") || "Custom drink",
      category: "custom",
      caffeine_mg: parseFloat(fd.get("caffeine_mg")),
      volume_oz: fd.get("volume_oz") ? parseFloat(fd.get("volume_oz")) : null,
      consumed_at: consumed,
      notes: fd.get("notes") || "",
    }),
  });
  form.reset();
  await refreshAll();
});

refreshAll();
setInterval(refreshAll, 30000);
window.addEventListener("resize", refreshAll);
