// DEPRECATED: This file is no longer loaded by any page. Kept for reference.
/**
 * Home — full-viewport Leaflet map with search, alerts ticker, stats, HKO warnings.
 * Merges logic from dashboard.js + map.js + alerts.js.
 */

let map = null;
let airportMarkers = [];
let flightMarkers = [];
let rainLayer = null;
let summaryData = [];

const CONGESTION_COLORS = {
    QUIET: '#4ade80',
    NORMAL: '#fbbf24',
    BUSY: '#fb923c',
    CONGESTED: '#f87171',
};

const RISK_BADGE_COLORS = {
    HIGH: '#f87171',
    CRITICAL: '#f87171',
    MEDIUM: '#fb923c',
    LOW: '#4ade80',
};

// ---- Map Initialization ----

async function initMap() {
    map = L.map('map', { zoomControl: false }).setView([22.3, 114.2], 5);

    L.control.zoom({ position: 'topright' }).addTo(map);

    L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
        attribution: '&copy; CartoDB',
        maxZoom: 18,
    }).addTo(map);

    try {
        const rvResp = await fetch('https://api.rainviewer.com/public/weather-maps.json');
        const rvData = await rvResp.json();
        const latestTime = rvData.radar.past[rvData.radar.past.length - 1].time;
        rainLayer = L.tileLayer(`https://tilecache.rainviewer.com/v2/radar/${latestTime}/256/{z}/{x}/{y}/2/1_1.png`, {
            opacity: 0.5,
            zIndex: 10
        }).addTo(map);
    } catch (e) {
        console.warn('RainViewer unavailable:', e);
    }
}

function clearLayers(layerArray) {
    layerArray.forEach(m => map.removeLayer(m));
    layerArray.length = 0;
}

// ---- Congestion + Flights Rendering ----

function renderCongestion(airports) {
    if (!map || !Array.isArray(airports)) return;
    clearLayers(airportMarkers);

    airports.forEach(airport => {
        if (!airport.lat || !airport.lon) return;
        const color = CONGESTION_COLORS[airport.congestion_label] || '#8899aa';
        const radius = Math.max(10, Math.min(35, (airport.departure_count || 5) * 0.5));

        const marker = L.circleMarker([airport.lat, airport.lon], {
            radius, fillColor: color, color, weight: 2, opacity: 0.9, fillOpacity: 0.4,
        }).addTo(map);

        const ratio = airport.congestion_ratio || 0;
        marker.bindPopup(`
            <div style="min-width:200px;color:#1a2634;font-family:Inter,sans-serif">
                <strong style="font-size:1.1em">${airport.name || airport.airport_iata}</strong> (${airport.airport_iata})<br>
                <span style="color:${color};font-weight:bold">${airport.congestion_label}</span>
                ${ratio ? ` &mdash; ${ratio}x normal` : ''}<br>
                Departures: ${airport.departure_count || 0}<br>
                ${airport.top_cause ? `Top cause: ${airport.top_cause}<br>` : ''}
                <a href="flight.html?origin=${airport.airport_iata}" style="color:#3b82f6;font-weight:600;text-decoration:none">View flights &rarr;</a>
            </div>
        `);
        airportMarkers.push(marker);
    });
}

function renderFlights(flights) {
    if (!map || !Array.isArray(flights)) return;
    clearLayers(flightMarkers);

    flights.forEach(f => {
        if (!f.latitude || !f.longitude) return;
        const heading = f.heading || 0;
        const planeIcon = L.divIcon({
            html: `<div class="plane-icon" style="transform:rotate(${heading}deg)"></div>`,
            className: 'live-plane',
            iconSize: [24, 24],
            iconAnchor: [12, 12]
        });

        const marker = L.marker([f.latitude, f.longitude], {
            icon: planeIcon,
            zIndexOffset: 1000
        }).addTo(map);

        marker.bindPopup(`
            <div style="color:#1a2634;font-family:Inter,sans-serif">
                <strong>${f.callsign || 'Unknown'}</strong><br>
                Origin: ${f.origin_iata || '?'}<br>
                <a href="flight.html?id=${encodeURIComponent(f.callsign || f.flight_id || '')}" style="color:#3b82f6;font-weight:600;text-decoration:none">See prediction &rarr;</a>
            </div>
        `);
        flightMarkers.push(marker);
    });
}

// ---- Search Autocomplete ----

function initSearch() {
    const input = document.getElementById('search-input');
    const dropdown = document.getElementById('search-dropdown');
    if (!input || !dropdown) return;

    let debounceTimer = null;

    input.addEventListener('input', () => {
        clearTimeout(debounceTimer);
        debounceTimer = setTimeout(() => {
            const q = input.value.trim().toUpperCase();
            if (q.length < 2) {
                dropdown.classList.add('hidden');
                return;
            }

            const matches = summaryData.filter(r =>
                r.route.toUpperCase().includes(q) ||
                (r.origin || '').toUpperCase().includes(q) ||
                (r.destination || '').toUpperCase().includes(q)
            ).slice(0, 8);

            if (matches.length === 0) {
                // Show fallback: search HKIA flights for this query
                dropdown.innerHTML = `
                    <div class="search-result" onclick="window.location.href='flight.html?id=${encodeURIComponent(input.value.trim())}'">
                        <div>
                            <span class="route-name">Search HKIA flights for "${input.value.trim().replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;')}"</span>
                            <span class="route-detail" style="margin-left:0.5rem">Flight number lookup</span>
                        </div>
                        <span style="color:#0369a1;font-size:0.8rem">&rarr;</span>
                    </div>
                `;
                dropdown.classList.remove('hidden');
                return;
            }

            dropdown.innerHTML = matches.map(r => {
                const badgeColor = RISK_BADGE_COLORS[r.risk_level] || '#94a3b8';
                return `
                    <div class="search-result" onclick="window.location.href='flight.html?route=${encodeURIComponent(r.route)}'">
                        <div>
                            <span class="route-name">${r.route}</span>
                            <span class="route-detail" style="margin-left:0.5rem">${r.distance_km} km &bull; ${r.active_flights || 0} flights</span>
                        </div>
                        <span class="badge" style="background:${badgeColor}20;color:${badgeColor};border:1px solid ${badgeColor}44;font-size:0.75rem">${r.risk_level} ${r.delay_risk_pct}%</span>
                    </div>
                `;
            }).join('');
            dropdown.classList.remove('hidden');
        }, 250);
    });

    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') {
            const q = input.value.trim().toUpperCase();
            if (q.length < 2) return;

            // Check if input matches a route exactly (e.g. HKG-NRT)
            const exactRoute = summaryData.find(r => r.route === q);
            if (exactRoute) {
                window.location.href = `flight.html?route=${encodeURIComponent(q)}`;
                return;
            }

            // Check if input matches an origin IATA (e.g. HKG)
            const originMatch = summaryData.find(r => r.origin === q);
            if (originMatch) {
                window.location.href = `flight.html?origin=${encodeURIComponent(q)}`;
                return;
            }

            // Check if input matches a destination IATA
            const destMatch = summaryData.find(r => r.destination === q);
            if (destMatch) {
                window.location.href = `flight.html?route=${encodeURIComponent(destMatch.route)}`;
                return;
            }

            // Otherwise treat as flight number
            window.location.href = `flight.html?id=${encodeURIComponent(q)}`;
        }
        if (e.key === 'Escape') {
            dropdown.classList.add('hidden');
        }
    });

    // Close dropdown on outside click
    document.addEventListener('click', (e) => {
        if (!e.target.closest('.search-overlay')) {
            dropdown.classList.add('hidden');
        }
    });
}

// ---- Alerts Ticker ----

function renderAlertsTicker(data) {
    const ticker = document.getElementById('alerts-ticker');
    if (!ticker) return;

    const highRisk = data
        .filter(r => r.risk_level === 'HIGH' || r.risk_level === 'CRITICAL' || r.delay_risk_pct > 50)
        .slice(0, 3);

    if (highRisk.length === 0) {
        ticker.innerHTML = `
            <div class="alert-pill" style="border-color:rgba(34,197,94,0.3)">
                <span style="color:#15803d;font-weight:700">All routes operating normally</span>
            </div>
        `;
        return;
    }

    ticker.innerHTML = highRisk.map(r => `
        <div class="alert-pill" onclick="window.location.href='flight.html?route=${encodeURIComponent(r.route)}'">
            <span class="badge badge-red" style="font-size:0.7rem;flex-shrink:0">${r.risk_level}</span>
            <div style="flex:1;min-width:0">
                <div style="font-weight:700;color:#0f172a;font-size:0.9rem">${r.route} &mdash; ${r.delay_risk_pct}%</div>
                ${r.disruption !== 'none' ? `<div style="font-size:0.75rem;color:#dc2626;margin-top:2px">${r.disruption_description || r.disruption}</div>` : ''}
            </div>
        </div>
    `).join('');
}

// ---- Stats Pills ----

function renderStatsPills(data) {
    const pills = document.getElementById('stats-pills');
    if (!pills) return;

    const totalFlights = data.reduce((s, r) => s + (r.active_flights || 0), 0);
    const disruptions = data.filter(r => r.disruption !== 'none').length;

    pills.innerHTML = `
        <div class="stats-pill"><span class="live-dot" style="margin-right:6px"></span>${data.length} routes</div>
        <div class="stats-pill">${totalFlights} flights</div>
        ${disruptions > 0 ? `<div class="stats-pill" style="color:#dc2626;border-color:rgba(239,68,68,0.3)">${disruptions} disruption${disruptions > 1 ? 's' : ''}</div>` : ''}
    `;
}

// ---- HKO Weather Warning ----

async function fetchHKOWarnings() {
    const el = document.getElementById('weather-warning');
    if (!el) return;
    try {
        const resp = await fetch('https://data.weather.gov.hk/weatherAPI/opendata/weather.php?dataType=warningInfo&lang=en');
        const data = await resp.json();
        if (data && data.details && data.details.length > 0) {
            const warnings = data.details.map(w => w.contents?.join(' ') || w.warningStatementCode || '').filter(Boolean);
            if (warnings.length > 0) {
                const isTyphoon = warnings.some(w => /typhoon|signal/i.test(w));
                el.className = `weather-warning${isTyphoon ? ' typhoon' : ''}`;
                el.innerHTML = `
                    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
                    <span>${warnings[0]}</span>
                `;
                el.classList.remove('hidden');
                return;
            }
        }
        el.classList.add('hidden');
    } catch (e) {
        el.classList.add('hidden');
    }
}

// ---- Data Fetching ----

async function fetchLiveData() {
    const [congestionData, summary] = await Promise.all([
        apiFetch('/api/congestion'),
        apiFetch('/api/summary'),
    ]);

    if (congestionData) {
        if (congestionData.airports) {
            renderCongestion(congestionData.airports);
            if (congestionData.flights) renderFlights(congestionData.flights);
        } else if (Array.isArray(congestionData)) {
            renderCongestion(congestionData);
        }
    }

    if (summary && Array.isArray(summary)) {
        summaryData = summary;
        renderAlertsTicker(summary);
        renderStatsPills(summary);
    }
}

// ---- Init ----

document.addEventListener('DOMContentLoaded', () => {
    initMap();
    initSearch();

    requireAuthNonBlocking(() => {
        fetchLiveData();
        fetchHKOWarnings();
        setInterval(fetchLiveData, 30000);
        setInterval(fetchHKOWarnings, 300000);
    });
});
