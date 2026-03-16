/* ── Azure Resource Optimizer · charts.js ─────────────────────────── */

// ── State ────────────────────────────────────────────────────────────
let allResources      = [];
let allRecommendations = [];
let cpuChart          = null;
let activeVmId        = null;

// ── Init ─────────────────────────────────────────────────────────────
document.addEventListener("DOMContentLoaded", () => {
    loadAll();
});

async function loadAll() {
    setStatus("loading");
    setRefreshing(true);

    try {
        // Fire all three requests in parallel
        const [savingsData, resourcesData, recsData] = await Promise.all([
            fetchJSON("/api/savings"),
            fetchJSON("/api/resources"),
            fetchJSON("/api/recommendations"),
        ]);

        allResources       = resourcesData;
        allRecommendations = recsData;

        renderSummaryCards(savingsData);
        renderVmCards(resourcesData, recsData);
        renderRecsTable(recsData);
        setStatus("online");
        document.getElementById("lastUpdated").textContent =
            "Updated " + new Date().toLocaleTimeString();

        // Auto-select first VM for chart
        if (resourcesData.length > 0) {
            selectVm(resourcesData[0].resource_id, resourcesData[0].vm_name);
        }

    } catch (err) {
        setStatus("error");
        console.error("Dashboard load error:", err);
        showError("vmCards", "Failed to load VM data. Is the Flask server running?");
        showError("recsBody", "Failed to load recommendations.", 8);
    } finally {
        setRefreshing(false);
    }
}

// ── API helpers ──────────────────────────────────────────────────────
async function fetchJSON(url) {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`${url} returned ${res.status}`);
    return res.json();
}

// ── Summary Cards ────────────────────────────────────────────────────
function renderSummaryCards(savings) {
    setText("monthlySavings",  fmt.dollars(savings.total_monthly_savings));
    setText("annualSavings",   fmt.dollars(savings.total_annual_savings));
    setText("totalVms",        savings.total_vms);
    setText("avgConfidence",   fmt.pct(savings.avg_confidence));
}

// ── VM Cards ─────────────────────────────────────────────────────────
function renderVmCards(resources, recs) {
    const recMap = {};
    recs.forEach(r => { recMap[r.resource_id] = r; });

    const container = document.getElementById("vmCards");
    container.innerHTML = "";

    resources.forEach((vm, i) => {
        const rec     = recMap[vm.resource_id] || {};
        const cpuPct  = Math.max((vm.avg_cpu / 1.0) * 100, 0.5); // scale for bar visibility

        const col = document.createElement("div");
        col.className = "col-12 col-md-4 fade-in";
        col.style.animationDelay = `${i * 60}ms`;

        col.innerHTML = `
            <div class="vm-card" id="card-${vm.resource_id}"
                 onclick="selectVm('${vm.resource_id}', '${vm.vm_name}')">
                <div class="vm-card-header">
                    <div>
                        <div class="vm-name">${vm.vm_name}</div>
                        <div class="vm-size-tag">${vm.vm_size}</div>
                    </div>
                    <span class="badge-classification badge-${vm.classification}">
                        ${vm.classification}
                    </span>
                </div>
                <div class="vm-cpu-bar-wrap">
                    <div class="vm-cpu-label">
                        <span>avg CPU</span>
                        <span class="text-green">${fmt.cpu(vm.avg_cpu)}</span>
                    </div>
                    <div class="vm-cpu-bar">
                        <div class="vm-cpu-fill" style="width: ${cpuPct}%"></div>
                    </div>
                </div>
                <div class="vm-meta">
                    <span class="vm-datapoints">${vm.data_points} collections · ${vm.days_monitored}d</span>
                    <span class="badge-action badge-${rec.action || 'NO_ACTION'}">
                        ${rec.action || 'NO ACTION'}
                    </span>
                </div>
            </div>
        `;
        container.appendChild(col);
    });
}

// ── Recommendations Table ─────────────────────────────────────────────
function renderRecsTable(recs) {
    const tbody = document.getElementById("recsBody");
    if (!recs || recs.length === 0) {
        tbody.innerHTML = `<tr><td colspan="8" class="text-center text-muted py-4">No recommendations available.</td></tr>`;
        return;
    }

    tbody.innerHTML = recs.map(r => {
        const savingsClass = r.monthly_savings > 0 ? "savings-positive" : "savings-negative";
        const savingsStr   = r.monthly_savings > 0
            ? `+${fmt.dollars(r.monthly_savings)}/mo`
            : `${fmt.dollars(r.monthly_savings)}/mo`;

        return `
        <tr class="fade-in">
            <td class="mono">${r.vm_name}</td>
            <td><span class="badge-classification badge-${r.classification}">${r.classification}</span></td>
            <td><span class="badge-action badge-${r.action}">${r.action}</span></td>
            <td class="mono">${r.current_size}</td>
            <td class="mono">${r.action !== 'NO_ACTION' ? r.recommended_size : '—'}</td>
            <td class="${savingsClass}">${r.action !== 'NO_ACTION' ? savingsStr : '—'}</td>
            <td class="mono">${fmt.pct(r.confidence)}</td>
            <td><span class="badge-priority badge-${r.priority}">${r.priority}</span></td>
        </tr>
        `;
    }).join("");
}

// ── VM Selection & Detail Panel ───────────────────────────────────────
async function selectVm(resourceId, vmName) {
    // Highlight active card
    document.querySelectorAll(".vm-card").forEach(c => c.classList.remove("active"));
    const card = document.getElementById(`card-${resourceId}`);
    if (card) card.classList.add("active");

    activeVmId = resourceId;

    // Find matching recommendation for detail panel
    const rec = allRecommendations.find(r => r.resource_id === resourceId) || {};
    const vm  = allResources.find(r => r.resource_id === resourceId) || {};
    renderDetailPanel(vm, rec);

    // Load metrics and draw chart
    try {
        const history = await fetchJSON(`/api/metrics/${encodeURIComponent(vmName)}?limit=50`);
        drawCpuChart(history, vmName);
    } catch (err) {
        console.error("Failed to load metrics for", vmName, err);
    }
}

function renderDetailPanel(vm, rec) {
    const detail = document.getElementById("detailCard");

    const rows = [
        ["VM Name",      vm.vm_name || "—"],
        ["Size",         vm.vm_size || "—"],
        ["Status",       `<span class="badge-classification badge-${vm.classification}">${vm.classification || "—"}</span>`],
        ["Avg CPU",      fmt.cpu(vm.avg_cpu)],
        ["Max CPU",      fmt.cpu(vm.max_cpu)],
        ["Collections",  vm.data_points || "—"],
        ["Monitored",    `${vm.days_monitored || "—"}d`],
        ["Monthly Cost", fmt.dollars(vm.monthly_cost)],
    ];

    if (rec.action && rec.action !== "NO_ACTION") {
        rows.push(["Recommendation", `<span class="badge-action badge-${rec.action}">${rec.action}</span>`]);
        rows.push(["Target Size",    rec.recommended_size || "—"]);
        rows.push(["Monthly Save",   `<span class="savings-positive">${fmt.dollars(rec.monthly_savings)}</span>`]);
        rows.push(["Annual Save",    `<span class="savings-positive">${fmt.dollars(rec.annual_savings)}</span>`]);
    }

    const rationale = rec.rationale
        ? `<div class="rationale-box">${rec.rationale}</div>`
        : "";

    detail.innerHTML = `
        <div class="fade-in">
            ${rows.map(([k, v]) => `
                <div class="detail-row">
                    <span class="detail-key">${k}</span>
                    <span class="detail-val">${v}</span>
                </div>
            `).join("")}
            ${rationale}
        </div>
    `;
}

// ── CPU Chart ─────────────────────────────────────────────────────────
function drawCpuChart(history, vmName) {
    const ctx = document.getElementById("cpuChart").getContext("2d");

    const labels = history.map(d => {
        const dt = new Date(d.timestamp);
        return dt.toLocaleDateString("en-US", { month: "short", day: "numeric" })
               + " " + dt.toLocaleTimeString("en-US", { hour: "2-digit", minute: "2-digit" });
    });
    const values = history.map(d => d.cpu_percent ? (d.cpu_percent).toFixed(4) : 0);

    if (cpuChart) cpuChart.destroy();

    cpuChart = new Chart(ctx, {
        type: "line",
        data: {
            labels,
            datasets: [{
                label: `${vmName} — CPU %`,
                data: values,
                borderColor: "#388bfd",
                backgroundColor: "rgba(56, 139, 253, 0.08)",
                borderWidth: 1.5,
                pointRadius: 2,
                pointHoverRadius: 5,
                pointBackgroundColor: "#388bfd",
                tension: 0.3,
                fill: true,
            }]
        },
        options: {
            responsive: true,
            animation: { duration: 400 },
            plugins: {
                legend: {
                    labels: {
                        color: "#8b949e",
                        font: { family: "'IBM Plex Mono'", size: 11 },
                    }
                },
                tooltip: {
                    backgroundColor: "#1c2128",
                    borderColor: "#30363d",
                    borderWidth: 1,
                    titleColor: "#8b949e",
                    bodyColor: "#e6edf3",
                    titleFont: { family: "'IBM Plex Mono'", size: 11 },
                    bodyFont:  { family: "'IBM Plex Mono'", size: 12 },
                    callbacks: {
                        label: ctx => ` CPU: ${ctx.parsed.y}%`
                    }
                }
            },
            scales: {
                x: {
                    ticks: {
                        color: "#484f58",
                        font: { family: "'IBM Plex Mono'", size: 10 },
                        maxTicksLimit: 8,
                        maxRotation: 0,
                    },
                    grid: { color: "#21262d" }
                },
                y: {
                    ticks: {
                        color: "#8b949e",
                        font: { family: "'IBM Plex Mono'", size: 11 },
                        callback: v => v + "%"
                    },
                    grid: { color: "#21262d" },
                    beginAtZero: true,
                }
            }
        }
    });
}

// ── Formatters ────────────────────────────────────────────────────────
const fmt = {
    dollars: v => v == null ? "—" : "$" + Number(v).toFixed(2),
    pct:     v => v == null ? "—" : (v * 100).toFixed(1) + "%",
    cpu:     v => v == null ? "—" : Number(v).toFixed(3) + "%",
};

// ── UI helpers ────────────────────────────────────────────────────────
function setText(id, val) {
    const el = document.getElementById(id);
    if (el) el.textContent = val;
}

function setStatus(state) {
    const dot  = document.querySelector(".status-dot");
    const text = document.getElementById("statusText");
    dot.className  = "status-dot " + (state === "online" ? "online" : state === "error" ? "error" : "");
    text.textContent = state === "online" ? "Live" : state === "error" ? "Error" : "Loading...";
}

function setRefreshing(on) {
    const btn = document.querySelector(".btn-refresh");
    if (on) btn.classList.add("spinning");
    else    btn.classList.remove("spinning");
}

function showError(containerId, msg, colspan = 1) {
    const el = document.getElementById(containerId);
    if (!el) return;
    const tag = el.tagName === "TBODY" ? "tr" : "div";
    el.innerHTML = tag === "tr"
        ? `<tr><td colspan="${colspan}" class="text-center text-muted py-4"><i class="bi bi-exclamation-triangle me-2"></i>${msg}</td></tr>`
        : `<div class="text-center text-muted py-4"><i class="bi bi-exclamation-triangle me-2"></i>${msg}</div>`;
}