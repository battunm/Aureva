/** Pure local SVG chart & knowledge-graph renderers (zero external CDN dependencies) */
const Charts = {
  esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  },

  renderHorizontalBars(containerId, items, labelKey, valueKey, color = "#2563eb", valueFormatter = (v) => v) {
    const el = document.getElementById(containerId);
    if (!el) return;
    if (!items || items.length === 0) {
      el.innerHTML = `<p class="muted">No data available.</p>`;
      return;
    }
    const maxVal = Math.max(...items.map((i) => Math.abs(Number(i[valueKey]) || 0)), 1e-6);
    const rowH = 30;
    const width = 560;
    const leftPad = 145;
    const rightPad = 95;
    const barArea = width - leftPad - rightPad;
    const height = items.length * rowH + 16;

    let svg = `<svg viewBox="0 0 ${width} ${height}" width="100%" style="max-width:100%;height:auto;">`;
    items.forEach((item, idx) => {
      const y = 8 + idx * rowH;
      const val = Number(item[valueKey]) || 0;
      const w = Math.max(2, (Math.abs(val) / maxVal) * barArea);
      const label = String(item[labelKey]).slice(0, 20);
      svg += `
        <text x="${leftPad - 8}" y="${y + 16}" text-anchor="end" font-size="11.5" fill="#334155">${this.esc(label)}</text>
        <rect x="${leftPad}" y="${y + 4}" width="${w.toFixed(1)}" height="16" rx="4" fill="${color}" opacity="0.88" />
        <text x="${leftPad + w + 6}" y="${y + 16}" font-size="11" font-weight="600" fill="#0f172a">${this.esc(valueFormatter(val))}</text>
      `;
    });
    svg += `</svg>`;
    el.innerHTML = svg;
  },

  renderGroupedStockChart(containerId, regions) {
    const el = document.getElementById(containerId);
    if (!el || !regions || regions.length === 0) return;
    const maxVal = Math.max(...regions.map((r) => r.physical_stock), 10);
    const width = 540;
    const height = 230;
    const padL = 45, padB = 34, padT = 24, padR = 15;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;
    const groupW = plotW / regions.length;

    let svg = `<svg viewBox="0 0 ${width} ${height}" width="100%">`;
    // Legend
    svg += `<rect x="${padL}" y="5" width="10" height="10" fill="#2563eb" rx="2"/><text x="${padL + 14}" y="14" font-size="11" fill="#334155">Physical Stock</text>`;
    svg += `<rect x="${padL + 115}" y="5" width="10" height="10" fill="#f59e0b" rx="2"/><text x="${padL + 129}" y="14" font-size="11" fill="#334155">Reserved Stock</text>`;

    regions.forEach((r, i) => {
      const x0 = padL + i * groupW + groupW * 0.18;
      const bw = Math.max(12, groupW * 0.28);
      const hPhys = (r.physical_stock / maxVal) * plotH;
      const hRes = (r.reserved_stock / maxVal) * plotH;
      const yPhys = padT + plotH - hPhys;
      const yRes = padT + plotH - hRes;

      svg += `
        <rect x="${x0}" y="${yPhys}" width="${bw}" height="${hPhys}" fill="#2563eb" rx="3" />
        <rect x="${x0 + bw + 3}" y="${yRes}" width="${bw}" height="${Math.max(2, hRes)}" fill="#f59e0b" rx="3" />
        <text x="${x0 + bw}" y="${height - 12}" text-anchor="middle" font-size="11" fill="#334155">${this.esc(r.city_name.slice(0, 9))}</text>
        <text x="${x0 + bw / 2}" y="${yPhys - 4}" text-anchor="middle" font-size="9.5" fill="#1e3a8a">${r.physical_stock}</text>
      `;
    });
    svg += `<line x1="${padL}" y1="${padT + plotH}" x2="${width - padR}" y2="${padT + plotH}" stroke="#cbd5e1"/>`;
    svg += `</svg>`;
    el.innerHTML = svg;
  },

  renderOptimizerSweep(containerId, candidates, recommendedDiscount) {
    const el = document.getElementById(containerId);
    if (!el || !candidates || candidates.length === 0) return;

    const width = 560, height = 240;
    const padL = 58, padR = 20, padT = 26, padB = 34;
    const plotW = width - padL - padR;
    const plotH = height - padT - padB;

    const profits = candidates.map((c) => c.incremental_profit);
    const minP = Math.min(0, ...profits);
    const maxP = Math.max(1000, ...profits);
    const span = Math.max(1, maxP - minP);

    const xFor = (i) => padL + (i / (candidates.length - 1)) * plotW;
    const yFor = (val) => padT + ((maxP - val) / span) * plotH;
    const yZero = yFor(0);

    let svg = `<svg viewBox="0 0 ${width} ${height}" width="100%">`;
    // Zero baseline
    svg += `<line x1="${padL}" y1="${yZero}" x2="${width - padR}" y2="${yZero}" stroke="#94a3b8" stroke-dasharray="4 3"/>`;
    svg += `<text x="${padL - 6}" y="${yZero + 4}" text-anchor="end" font-size="10" fill="#64748b">INR 0</text>`;
    svg += `<text x="${padL - 6}" y="${padT + 6}" text-anchor="end" font-size="10" fill="#64748b">${Math.round(maxP).toLocaleString()}</text>`;

    // Polyline for incremental profit
    const pts = candidates.map((c, i) => `${xFor(i).toFixed(1)},${yFor(c.incremental_profit).toFixed(1)}`).join(" ");
    svg += `<polyline fill="none" stroke="#2563eb" stroke-width="2.5" points="${pts}" />`;

    candidates.forEach((c, i) => {
      const cx = xFor(i);
      const cy = yFor(c.incremental_profit);
      const isRec = recommendedDiscount > 0 && Math.abs(c.discount_pct - recommendedDiscount) < 0.01;
      const fill = isRec ? "#059669" : c.guardrail_passed ? "#2563eb" : "#dc2626";
      const r = isRec ? 6.5 : 4.2;
      svg += `
        <circle cx="${cx}" cy="${cy}" r="${r}" fill="${fill}" stroke="#fff" stroke-width="1.5">
          <title>${c.discount_pct}%: Inc Profit INR ${c.incremental_profit.toLocaleString()} | Expected ${c.expected_demand_units} units</title>
        </circle>
        <text x="${cx}" y="${height - 12}" text-anchor="middle" font-size="10" fill="#475569">${c.discount_pct}%</text>
      `;
    });

    svg += `<text x="${padL}" y="14" font-size="10.5" fill="#059669">● Optimal Feasible</text>`;
    svg += `<text x="${padL + 115}" y="14" font-size="10.5" fill="#2563eb">● Guardrail Pass</text>`;
    svg += `<text x="${padL + 225}" y="14" font-size="10.5" fill="#dc2626">● Guardrail Rejected</text>`;
    svg += `</svg>`;
    el.innerHTML = svg;
  },

  renderKnowledgeGraph(containerId, graphData) {
    const el = document.getElementById(containerId);
    if (!el) return;
    const nodes = graphData.matched_nodes || [];
    const edges = graphData.edges || [];
    if (nodes.length === 0) {
      el.innerHTML = `<p class="muted">No graph nodes matched your query.</p>`;
      return;
    }

    const width = 560, height = 270;
    const cx = width / 2, cy = height / 2;
    const radius = Math.min(width, height) * 0.37;
    const pos = {};
    nodes.forEach((n, idx) => {
      const angle = (2 * Math.PI * idx) / nodes.length - Math.PI / 2;
      pos[n.id] = {
        x: cx + Math.cos(angle) * radius * (idx % 2 === 0 ? 1.05 : 0.72),
        y: cy + Math.sin(angle) * radius * (idx % 2 === 0 ? 0.95 : 0.75),
      };
    });

    const colorMap = {
      Region: "#0284c7",
      Category: "#7c3aed",
      Segment: "#059669",
      Product: "#d97706",
      Policy: "#dc2626",
    };

    let svg = `<svg viewBox="0 0 ${width} ${height}" width="100%" style="background:#f8fafc;border-radius:8px;border:1px solid #e2e8f0;">`;
    edges.forEach((e) => {
      const p1 = pos[e.source];
      const p2 = pos[e.target];
      if (!p1 || !p2) return;
      const mx = (p1.x + p2.x) / 2;
      const my = (p1.y + p2.y) / 2;
      svg += `
        <line x1="${p1.x}" y1="${p1.y}" x2="${p2.x}" y2="${p2.y}" stroke="#cbd5e1" stroke-width="1.3" />
        <text x="${mx}" y="${my - 2}" text-anchor="middle" font-size="8.5" fill="#64748b">${this.esc(String(e.relation).slice(0, 18))}</text>
      `;
    });

    nodes.forEach((n) => {
      const p = pos[n.id];
      const fill = colorMap[n.type] || "#334155";
      const lbl = String(n.label || n.id).slice(0, 18);
      svg += `
        <circle cx="${p.x}" cy="${p.y}" r="14" fill="${fill}" opacity="0.9" stroke="#fff" stroke-width="2">
          <title>${this.esc(n.type + ": " + (n.label || n.id))}</title>
        </circle>
        <text x="${p.x}" y="${p.y + 24}" text-anchor="middle" font-size="9.5" font-weight="600" fill="#0f172a">${this.esc(lbl)}</text>
      `;
    });
    svg += `</svg>`;
    el.innerHTML = svg;
  },
};
