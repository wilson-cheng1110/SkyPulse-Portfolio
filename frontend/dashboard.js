/**
 * Dashboard — fetches /api/summary every 30s, renders sortable table.
 */

function _esc(s) { const d = document.createElement('div'); d.textContent = s; return d.innerHTML; }

let currentSort = { field: 'delay_risk_pct', desc: true };
let summaryData = [];

const RISK_BADGE = {
    HIGH: 'badge badge-red',
    MEDIUM: 'badge badge-orange',
    LOW: 'badge badge-green',
};

const DEMAND_COLORS = {
    FULL: 'badge badge-red',
    BUSY: 'badge badge-orange',
    NORMAL: 'badge badge-green',
    EMPTY: 'badge badge-amber',
};

function renderTable(data) {
    const tbody = document.getElementById('summary-body');
    if (!tbody) return;

    tbody.innerHTML = data.map(row => `
        <tr>
            <td><a href="journey.html?destination=${encodeURIComponent(row.destination)}"><strong>${_esc(row.route)}</strong></a><br><small>${row.distance_km} km</small></td>
            <td><span class="${RISK_BADGE[row.risk_level] || 'badge'}">${_esc(row.risk_level)} ${row.delay_risk_pct}%</span></td>
            <td>${row.disruption !== 'none'
                ? `<span class="badge badge-red">${_esc(row.disruption_description || row.disruption)}</span>`
                : '<span style="color:#475569">None</span>'}</td>
            <td>${row.aircraft_mech_risk_pct}%</td>
            <td><span class="${DEMAND_COLORS[row.demand_label] || 'badge'}">${row.demand_label}</span></td>
            <td>${Math.round(row.co2_per_seat_kg)} kg</td>
            <td>
                <span style="color:${(row.origin_weather || {}).wind > 20 ? '#f87171' : '#8899aa'}">
                    ${(row.origin_weather || {}).temp !== 'N/A' ? _esc(String((row.origin_weather || {}).temp)) + 'C' : 'N/A'}
                    ${(row.origin_weather || {}).wind !== 'N/A' ? _esc(String((row.origin_weather || {}).wind)) + 'kt' : ''}
                </span>
            </td>
        </tr>
    `).join('');
    if (!data.length) tbody.innerHTML = '<tr><td colspan="7">No routes available. Load local scenario data and refresh.</td></tr>';
}

function sortData(field) {
    if (currentSort.field === field) {
        currentSort.desc = !currentSort.desc;
    } else {
        currentSort = { field, desc: true };
    }
    summaryData.sort((a, b) => {
        const va = a[field] ?? 0;
        const vb = b[field] ?? 0;
        if (typeof va === 'string') return currentSort.desc ? vb.localeCompare(va) : va.localeCompare(vb);
        return currentSort.desc ? vb - va : va - vb;
    });
    renderTable(summaryData);
}

async function fetchSummary() {
    const data = await apiFetch('/api/summary');
    if (data && Array.isArray(data)) {
        summaryData = data;
        renderTable(data);
        const luEl = document.getElementById('last-update');
        if (luEl) luEl.textContent = `Last updated: ${new Date().toLocaleTimeString()}`;
    } else {
        if (!summaryData.length) document.getElementById('summary-body').innerHTML = '<tr><td colspan="7" role="alert">Could not load routes. <button onclick="fetchSummary()">Try again</button></td></tr>';
        const luEl = document.getElementById('last-update');
        if (luEl) luEl.textContent = `Update failed: ${new Date().toLocaleTimeString()}`;
    }
}

document.addEventListener('DOMContentLoaded', () => {
    // Add sort handlers to headers
    document.querySelectorAll('#summary-table th').forEach((th, i) => {
        const fields = ['route', 'delay_risk_pct', 'disruption', 'aircraft_mech_risk_pct',
                        'demand_label', 'co2_per_seat_kg', ''];
        if (fields[i]) {
            th.tabIndex = 0;
            th.setAttribute('role', 'button');
            th.setAttribute('aria-label', `Sort by ${th.textContent}`);
            th.addEventListener('keydown', event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); sortData(fields[i]); } });
            th.style.cursor = 'pointer';
            th.addEventListener('click', () => sortData(fields[i]));
        }
    });

    requireAuth(() => {
        fetchSummary();
        setInterval(fetchSummary, 30000);
    });
});
