// caffeine-clock — history page

async function fetchJSON(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}

function fmtTime(iso) {
  return new Date(iso).toLocaleString([], {
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"
  });
}

function drawWeek(stats) {
  const canvas = document.getElementById("week");
  const ctx = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const W = canvas.clientWidth;
  const H = 240;
  canvas.width = W * dpr;
  canvas.height = H * dpr;
  canvas.style.height = H + "px";
  ctx.scale(dpr, dpr);
  ctx.clearRect(0, 0, W, H);

  const days = stats.days;
  if (!days.length) return;
  const maxMg = Math.max(400, ...days.map(d => d.mg));

  // bars
  const barW = Math.min(80, (W - 80) / days.length - 12);
  const gap = ((W - 80) - barW * days.length) / (days.length - 1);

  ctx.font = "11px sans-serif";
  ctx.fillStyle = "var(--muted)";
  // grid lines
  for (let g = 0; g <= 4; g++) {
    const y = 30 + (180 * g) / 4;
    const mg = Math.round((maxMg * (4 - g)) / 4);
    ctx.strokeStyle = "var(--border)";
    ctx.beginPath();
    ctx.moveTo(40, y); ctx.lineTo(W - 20, y); ctx.stroke();
    ctx.fillText(`${mg}mg`, 6, y + 4);
  }

  // limit line
  ctx.strokeStyle = "rgba(214,90,74,0.4)";
  ctx.setLineDash([3, 3]);
  const yLimit = 30 + 180 * (1 - 400 / maxMg);
  ctx.beginPath(); ctx.moveTo(40, yLimit); ctx.lineTo(W - 20, yLimit); ctx.stroke();
  ctx.fillStyle = "var(--bad)";
  ctx.fillText("400mg limit", W - 90, yLimit - 4);
  ctx.setLineDash([]);

  days.forEach((d, i) => {
    const x = 40 + i * (barW + gap);
    const barH = (d.mg / maxMg) * 180;
    const y = 30 + (180 - barH);
    const isPeak = stats.peak_day && stats.peak_day.date === d.date && d.mg > 0;
    ctx.fillStyle = isPeak ? "var(--accent)" : "var(--accent2)";
    ctx.fillRect(x, y, barW, barH);

    // value label
    ctx.fillStyle = "var(--text)";
    ctx.font = "12px sans-serif";
    ctx.fillText(`${d.mg}`, x + barW / 2 - 12, y - 6);

    // day label
    ctx.fillStyle = "var(--muted)";
    ctx.font = "11px sans-serif";
    const day = new Date(d.date + "T12:00:00");
    ctx.fillText(day.toLocaleDateString([], { weekday: "short" }), x + 4, 222);
    ctx.fillText(day.toLocaleDateString([], { month: "numeric", day: "numeric" }), x + 4, 234);
  });
}

async function load() {
  const [stats, drinks] = await Promise.all([
    fetchJSON("/api/stats"),
    fetchJSON("/api/drinks"),
  ]);

  document.getElementById("weekly-total").textContent = stats.weekly_total_mg;
  document.getElementById("weekly-avg").textContent = stats.weekly_avg_mg_per_day;
  if (stats.peak_day && stats.peak_day.mg > 0) {
    const pd = new Date(stats.peak_day.date + "T12:00:00");
    document.getElementById("peak-day").textContent =
      `${pd.toLocaleDateString([], { month: "short", day: "numeric" })} (${stats.peak_day.mg}mg)`;
  } else {
    document.getElementById("peak-day").textContent = "—";
  }

  drawWeek(stats);

  const tbody = document.querySelector("#all-drinks tbody");
  tbody.innerHTML = "";
  if (!drinks.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="muted">No drinks logged yet.</td></tr>';
    return;
  }
  for (const d of drinks) {
    const tr = document.createElement("tr");
    tr.innerHTML = `
      <td>${fmtTime(d.consumed_at)}</td>
      <td>${escapeHtml(d.name)}</td>
      <td>${escapeHtml(d.category)}</td>
      <td>${d.caffeine_mg}</td>
      <td>${d.volume_oz || "—"}</td>
      <td>${escapeHtml(d.notes || "")}</td>
      <td class="del"><button class="del-btn" data-id="${d.id}">Delete</button></td>
    `;
    tbody.appendChild(tr);
  }
  tbody.querySelectorAll(".del-btn").forEach(btn => {
    btn.addEventListener("click", async () => {
      if (!confirm("Delete this drink?")) return;
      await fetch(`/api/drinks/${btn.dataset.id}`, { method: "DELETE" });
      await load();
    });
  });
}

load();
