/**
 * Flight Prediction Hero — the ML prediction showcase page.
 * Dual-route map (ground + flight), prediction gauge, factor cards.
 * Calls /api/flight, /api/disruption, /api/demand, /api/carbon, /api/congestion.
 */

const OSRM_BASE = 'https://router.project-osrm.org/route/v1/driving';
const HKIA_COORDS = [22.308, 113.918];
const BUCKET_LABELS = ['Early', 'On Time', 'Minor', 'Significant', 'Severe'];
const BUCKET_COLORS = ['#4ade80', '#60a5fa', '#fbbf24', '#fb923c', '#f87171'];
const BUCKET_KEYS = ['early', 'on_time', 'minor', 'significant', 'severe'];

function escHtml(s) { return String(s).replace(/&/g,'&amp;').replace(/'/g,'&#39;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }

let flightMap = null;
let mapLayers = [];
let userLat = 22.283;
let userLon = 114.175;
let currentFlightData = null;
let currentRoute = null;

// ---- GPS / Location ----

function requestGPS() {
    const status = document.getElementById('location-status');
    const btn = document.getElementById('gps-btn');
    if (!navigator.geolocation) {
        if (status) status.textContent = 'GPS not supported';
        return;
    }
    if (btn) btn.textContent = 'Detecting...';
    navigator.geolocation.getCurrentPosition(
        (pos) => {
            userLat = pos.coords.latitude;
            userLon = pos.coords.longitude;
            if (status) status.textContent = `GPS: ${userLat.toFixed(4)}, ${userLon.toFixed(4)}`;
            if (btn) btn.textContent = 'GPS Active';
            btn.style.borderColor = 'rgba(34,197,94,0.5)';
            btn.style.color = '#4ade80';
            if (currentFlightData) renderDualMap(currentFlightData);
        },
        (err) => {
            if (status) status.textContent = 'GPS denied — using selected location';
            if (btn) btn.textContent = 'Use GPS';
        },
        { enableHighAccuracy: true, timeout: 8000 }
    );
}

const KNOWN_LOCATIONS = {
    'central': [22.283, 114.175], 'tsim sha tsui': [22.298, 114.172],
    'mong kok': [22.319, 114.169], 'wan chai': [22.279, 114.175],
    'causeway bay': [22.280, 114.183], 'sha tin': [22.382, 114.188],
    'tung chung': [22.289, 113.942], 'tsuen wan': [22.372, 114.119],
    'tuen mun': [22.391, 113.977], 'kowloon tong': [22.337, 114.176],
    'admiralty': [22.279, 114.165], 'north point': [22.291, 114.200],
    'hung hom': [22.303, 114.182], 'tseung kwan o': [22.316, 114.257],
    'yuen long': [22.445, 114.035],
};

async function onLocationInput() {
    const input = document.getElementById('location-input');
    if (!input || !input.value.trim()) return;
    const query = input.value.trim().toLowerCase();
    const status = document.getElementById('location-status');

    // Check known locations first
    if (KNOWN_LOCATIONS[query]) {
        [userLat, userLon] = KNOWN_LOCATIONS[query];
        if (status) status.textContent = '';
        if (currentFlightData) {
            if (currentFlightData.is_arrival) renderArrivalMap(currentFlightData);
            else renderDualMap(currentFlightData);
        }
        return;
    }

    // Geocode via Nominatim
    if (status) status.textContent = 'Searching...';
    const result = await geocodeLocation(input.value.trim());
    if (result) {
        userLat = result.lat;
        userLon = result.lon;
        if (status) status.textContent = `Found: ${result.name.split(',')[0]}`;
        if (currentFlightData) {
            if (currentFlightData.is_arrival) renderArrivalMap(currentFlightData);
            else renderDualMap(currentFlightData);
        }
    } else {
        if (status) status.textContent = 'Location not found — try another name';
    }
}

// ---- Map ----

function initFlightMap() {
    if (flightMap) return;
    flightMap = L.map('flight-map', { zoomControl: true }).setView(HKIA_COORDS, 5);
    L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
        attribution: '&copy; CartoDB', maxZoom: 18
    }).addTo(flightMap);

    // Weather radar
    fetch('https://api.rainviewer.com/public/weather-maps.json')
        .then(r => r.json())
        .then(d => {
            const t = d.radar.past[d.radar.past.length - 1].time;
            L.tileLayer(`https://tilecache.rainviewer.com/v2/radar/${t}/256/{z}/{x}/{y}/2/1_1.png`, {
                opacity: 0.4, zIndex: 10
            }).addTo(flightMap);
        }).catch(() => {});
}

function clearMapLayers() {
    mapLayers.forEach(l => flightMap.removeLayer(l));
    mapLayers = [];
}

async function renderDualMap(data) {
    if (!flightMap) return;
    clearMapLayers();

    const bounds = L.latLngBounds();
    const flight = data.flight || data;
    const destLat = flight.dest_lat || flight.latitude || null;
    const destLon = flight.dest_lon || flight.longitude || null;

    // 1) Ground route: user location → HKIA via OSRM
    try {
        const osrmUrl = `${OSRM_BASE}/${userLon},${userLat};${HKIA_COORDS[1]},${HKIA_COORDS[0]}?overview=full&geometries=geojson`;
        const resp = await fetch(osrmUrl);
        const osrmData = await resp.json();
        if (osrmData.routes && osrmData.routes[0]) {
            const route = osrmData.routes[0];
            const groundLine = L.geoJSON(route.geometry, {
                style: { color: '#3b82f6', weight: 4, opacity: 0.85, lineCap: 'round' }
            }).addTo(flightMap);
            mapLayers.push(groundLine);
            bounds.extend(groundLine.getBounds());

            // Store for info card
            data._groundDuration = Math.round(route.duration / 60);
            data._groundDistance = (route.distance / 1000).toFixed(1);
        }
    } catch (e) {
        console.warn('OSRM routing failed:', e);
    }

    // User location marker
    const userIcon = L.divIcon({
        html: '<div style="background:#22c55e;width:14px;height:14px;border-radius:50%;border:3px solid #fff;box-shadow:0 0 12px #22c55e"></div>',
        className: '', iconSize: [14, 14], iconAnchor: [7, 7]
    });
    const userMarker = L.marker([userLat, userLon], { icon: userIcon }).addTo(flightMap).bindPopup('Your Location');
    mapLayers.push(userMarker);
    bounds.extend([userLat, userLon]);

    // HKIA marker
    const hkiaIcon = L.divIcon({
        html: '<div style="background:#3b82f6;width:14px;height:14px;border-radius:50%;border:3px solid #fff;box-shadow:0 0 12px #3b82f6"></div>',
        className: '', iconSize: [14, 14], iconAnchor: [7, 7]
    });
    const hkiaMarker = L.marker(HKIA_COORDS, { icon: hkiaIcon }).addTo(flightMap).bindPopup('HKIA');
    mapLayers.push(hkiaMarker);
    bounds.extend(HKIA_COORDS);

    // 2) Flight route: HKIA → destination (dashed arc)
    if (destLat && destLon) {
        const riskPct = data.delay?.risk_pct || data.delay_risk_pct || 30;
        const arcColor = riskPct > 60 ? '#f87171' : riskPct > 35 ? '#fb923c' : '#4ade80';

        const flightLine = L.polyline(
            [HKIA_COORDS, [destLat, destLon]],
            { color: arcColor, weight: 3, opacity: 0.7, dashArray: '10, 8' }
        ).addTo(flightMap);
        mapLayers.push(flightLine);

        // Destination marker
        const destIcon = L.divIcon({
            html: `<div style="background:${arcColor};width:14px;height:14px;border-radius:50%;border:3px solid #fff;box-shadow:0 0 12px ${arcColor}"></div>`,
            className: '', iconSize: [14, 14], iconAnchor: [7, 7]
        });
        const destMarker = L.marker([destLat, destLon], { icon: destIcon }).addTo(flightMap)
            .bindPopup(escHtml(flight.destination || flight.dest_iata || 'Destination'));
        mapLayers.push(destMarker);
        bounds.extend([destLat, destLon]);

        // Airborne plane icon
        if (flight.on_ground === false && flight.latitude && flight.longitude) {
            const planeIcon = L.divIcon({
                html: `<div class="plane-icon" style="transform:rotate(${flight.heading || 0}deg)"></div>`,
                className: 'live-plane', iconSize: [24, 24], iconAnchor: [12, 12]
            });
            const planeMkr = L.marker([flight.latitude, flight.longitude], {
                icon: planeIcon, zIndexOffset: 2000
            }).addTo(flightMap).bindPopup(`${escHtml(flight.callsign || '')} — Airborne`);
            mapLayers.push(planeMkr);
        }
    }

    flightMap.fitBounds(bounds, { padding: [40, 40], maxZoom: 14 });

    // Info overlay
    const infoEl = document.getElementById('map-info');
    if (infoEl) {
        let text = '';
        if (data._groundDuration) text += `<div style="font-size:1.1rem;font-weight:800;color:#fff">${data._groundDuration} min drive to HKIA</div>`;
        if (data._groundDistance) text += `<div style="font-size:0.8rem;color:#475569">${data._groundDistance} km via road</div>`;
        if (flight.distance_km) text += `<div style="font-size:0.8rem;color:#475569;margin-top:4px">${flight.distance_km} km flight</div>`;
        if (text) {
            infoEl.innerHTML = text;
            infoEl.classList.remove('hidden');
        }
    }
}

// ---- Prediction Display ----

function renderPrediction(probs, data, isEstimated) {
    const display = document.getElementById('prediction-display');
    if (!display) return;

    const values = BUCKET_KEYS.map(k => probs[k] || 0);
    const total = values.reduce((s, v) => s + v, 0);

    // Guard: if all probabilities are 0, show unavailable message
    if (total === 0) {
        display.innerHTML = `<div style="text-align:center;padding:2rem"><div style="font-size:1.3rem;font-weight:700;color:#475569">Prediction unavailable</div><div style="color:#475569;margin-top:0.5rem">ML model data not available for this flight</div></div>`;
        return;
    }

    const maxIdx = values.indexOf(Math.max(...values));
    const onTimePct = Math.round(((probs.early || 0) + (probs.on_time || 0)) * 100);

    const headlines = [
        'Likely Arriving Early',
        'Likely On Time',
        'Minor Delay Expected',
        'Significant Delay Risk',
        'Severe Delay Warning'
    ];

    const explanation = data.delay?.explanation || '';
    const notamOverride = data.delay?.notam_override;

    display.innerHTML = `
        <div class="prediction-headline" style="color:${BUCKET_COLORS[maxIdx]}">${headlines[maxIdx]}</div>
        <div class="prediction-summary">${onTimePct}% chance of arriving within 15 minutes of schedule</div>
        ${explanation ? `<div class="prediction-explanation">${escHtml(explanation)}</div>` : ''}
        ${notamOverride ? '<div class="notam-badge" style="margin-bottom:1rem">NOTAM Override Active &mdash; risk elevated</div>' : ''}
        <div style="margin-bottom:1.75rem">
            <div class="prediction-gauge">
                ${values.map((v, i) => {
                    const pct = Math.round(v * 100);
                    const isWinner = i === maxIdx;
                    return `<div class="seg${isWinner ? ' winner' : ''}" style="flex:${Math.max(v, 0.02)};background:${BUCKET_COLORS[i]}" data-pct="${pct}%"></div>`;
                }).join('')}
            </div>
            <div class="gauge-labels">
                ${BUCKET_LABELS.map(l => `<span>${l}</span>`).join('')}
            </div>
        </div>
        <div style="display:flex;align-items:center;gap:0.75rem;flex-wrap:wrap">
            <span class="ai-badge" onclick="toggleModelPanel()" style="cursor:pointer">
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/></svg>
                ${isEstimated ? 'Estimated' : 'AI-predicted'}
            </span>
            <span style="color:#475569;font-size:0.75rem">Evaluation metrics have not been reproduced.</span>
        </div>
    `;
}

// ---- Factor Cards ----

function renderWeatherCard(weather) {
    const el = document.getElementById('fc-weather');
    if (!el) return;
    if (!weather) { el.innerHTML = '<div class="stat-label">Weather</div><div style="color:#64748b;font-size:0.85rem">No weather data</div>'; return; }
    const w = weather;
    const windColor = (w.wind || 0) > 20 ? '#f87171' : '#4ade80';
    el.innerHTML = `
        <div class="stat-label">Weather at Origin</div>
        <div class="stat-number" style="color:${windColor}">${w.temp !== undefined && w.temp !== 'N/A' ? w.temp + '°C' : 'N/A'}</div>
        <div class="stat-context">
            Wind: <strong style="color:${windColor}">${w.wind || 'N/A'} kt</strong>
            ${w.conditions ? ` &bull; ${escHtml(w.conditions)}` : ''}
        </div>
    `;
}

function renderCongestionCard(congestion) {
    const el = document.getElementById('fc-congestion');
    if (!el) return;
    if (!congestion) { el.innerHTML = '<div class="stat-label">Airport Traffic</div><div style="color:#64748b;font-size:0.85rem">No congestion data</div>'; return; }
    const LABEL_COLORS = { QUIET: '#15803d', NORMAL: '#a16207', BUSY: '#c2410c', CONGESTED: '#dc2626' };
    const origin = congestion?.origin || {};
    const dest = congestion?.destination || {};
    el.innerHTML = `
        <div class="stat-label">Airport Congestion</div>
        <div class="stat-number" style="color:${LABEL_COLORS[origin.congestion_label] || '#94a3b8'}">${escHtml(origin.congestion_label || 'N/A')}</div>
        <div class="stat-context">
            ${origin.congestion_ratio ? `${origin.congestion_ratio}x capacity` : ''}
            ${origin.departure_count ? ` &bull; ${origin.departure_count} departures` : ''}
        </div>
        ${dest.congestion_label ? `<div class="stat-context" style="margin-top:0.3rem">Dest: <strong style="color:${LABEL_COLORS[dest.congestion_label]}">${escHtml(dest.congestion_label)}</strong></div>` : ''}
    `;
}

function renderDisruptionCard(disruption) {
    const el = document.getElementById('fc-disruption');
    if (!el) return;
    if (!disruption) { el.innerHTML = '<div class="stat-label">Airspace Disruptions</div><div style="color:#64748b;font-size:0.85rem">No disruption data</div>'; return; }

    if (disruption.disruption_score > 0) {
        const sevColor = disruption.severity === 'HIGH' ? '#f87171' : disruption.severity === 'MEDIUM' ? '#fb923c' : '#fbbf24';
        el.innerHTML = `
            <div class="stat-label">Disruption / NOTAMs</div>
            <div class="stat-number" style="color:${sevColor}">${escHtml(disruption.severity || 'Active')}</div>
            <div class="stat-context">${escHtml(disruption.description || disruption.source || 'Disruption detected')}</div>
            ${disruption.path_intersects ? '<div class="stat-context" style="color:#dc2626;margin-top:0.3rem">Flight path intersects affected area</div>' : ''}
            ${disruption.mideast_reroute ? '<div class="stat-context" style="color:#c2410c;margin-top:0.3rem">Middle East reroute: +' + escHtml(disruption.additional_minutes || '2-4h') + '</div>' : ''}
            <div style="margin-top:0.5rem"><span class="ai-badge">Flight path alerts</span></div>
        `;
    } else {
        el.innerHTML = `
            <div class="stat-label">Disruption / NOTAMs</div>
            <div class="stat-number" style="color:#15803d">Clear</div>
            <div class="stat-context">No active disruptions on this route</div>
            <div style="margin-top:0.5rem"><span class="spark-badge">disruption scanner</span></div>
        `;
    }
}

function renderAircraftCard(aircraft) {
    const el = document.getElementById('fc-aircraft');
    if (!el) return;
    if (!aircraft) { el.innerHTML = '<div class="stat-label">Aircraft</div><div style="color:#64748b;font-size:0.85rem">No aircraft data</div>'; return; }
    const ac = aircraft?.info || aircraft || {};
    const mech = ac.mechanical_delay_rate_pct;
    const mechColor = mech > 3 ? '#f87171' : mech > 1.5 ? '#fb923c' : '#4ade80';
    el.innerHTML = `
        <div class="stat-label">Aircraft Intelligence</div>
        <div class="stat-number">${escHtml(ac.name || ac.icao_type || aircraft?.icao_type || 'Unknown')}</div>
        <div class="stat-context">
            Mech delay: <strong style="color:${mechColor}">${mech !== undefined ? mech + '%' : '?'}</strong>
            ${ac.aircraft_age_years ? ` &bull; Age: ${ac.aircraft_age_years}y` : ''}
        </div>
        ${ac.fuel_burn_per_km ? `<div class="stat-context">Fuel: ${ac.fuel_burn_per_km} kg/km</div>` : ''}
        <div style="margin-top:0.5rem"><span class="spark-badge">fleet data</span></div>
    `;
}

function renderDemandCard(demand) {
    const el = document.getElementById('fc-demand');
    if (!el) return;
    const d = demand || {};
    const rawLf = d.current_load_factor || d.load_factor || d.demand_load_factor;
    const lf = rawLf ? Math.round(rawLf * 100) : null;
    const DEMAND_COLORS = { FULL: '#dc2626', BUSY: '#c2410c', NORMAL: '#15803d', EMPTY: '#a16207' };
    const color = DEMAND_COLORS[d.demand_label] || '#94a3b8';

    // Format trend as percentage with direction
    let trendStr = '';
    if (typeof d.trend === 'number') {
        const pct = (d.trend * 100).toFixed(1);
        const dir = d.trend_direction || (d.trend > 0 ? 'rising' : d.trend < 0 ? 'falling' : 'stable');
        const trendColor = d.trend > 0 ? '#fb923c' : '#4ade80';
        trendStr = `<div class="stat-context">Trend: <strong style="color:${trendColor}">${d.trend > 0 ? '+' : ''}${pct}%</strong> (${escHtml(dir)})</div>`;
    }

    // Format booking pace
    let paceStr = '';
    if (d.booking_pace && typeof d.booking_pace === 'object') {
        paceStr = ` &bull; 7d: ${Math.round((d.booking_pace.day_7 || 0) * 100)}%`;
    } else if (typeof d.booking_pace === 'string') {
        paceStr = ` &bull; Pace: ${escHtml(d.booking_pace)}`;
    }

    el.innerHTML = `
        <div class="stat-label">Demand Forecast</div>
        <div class="stat-number" style="color:${color}">${lf !== null ? lf + '%' : 'N/A'}</div>
        <div class="stat-context">
            ${d.demand_label ? `<span class="badge" style="background:${color}20;color:${color};border:1px solid ${color}44;font-size:0.75rem">${escHtml(d.demand_label)}</span>` : ''}
            ${paceStr}
        </div>
        ${trendStr}
        <div style="margin-top:0.5rem"><span class="spark-badge">demand model</span></div>
    `;
}

function renderCarbonCard(carbon) {
    const el = document.getElementById('fc-carbon');
    if (!el) return;
    const c = carbon || {};
    if (c.co2_equivalent_kg) {
        const vsColor = (c.vs_route_avg_pct || 0) > 0 ? '#f87171' : '#4ade80';
        el.innerHTML = `
            <div class="stat-label">Carbon Footprint</div>
            <div class="stat-number">${Math.round(c.co2_equivalent_kg)} kg</div>
            <div class="stat-context">CO2e per seat</div>
            <div class="stat-context">
                vs avg: <strong style="color:${vsColor}">${(c.vs_route_avg_pct || 0) > 0 ? '+' : ''}${c.vs_route_avg_pct || 0}%</strong>
                ${c.km_driven_equivalent ? ` &bull; ~${c.km_driven_equivalent.toLocaleString()} km driving` : ''}
            </div>
            <div style="margin-top:0.5rem"><span class="spark-badge">carbon model</span></div>
        `;
    } else {
        el.innerHTML = `
            <div class="stat-label">Carbon Footprint</div>
            <div class="stat-number" style="color:#475569">--</div>
            <div class="stat-context">No carbon data for this route</div>
            <div style="margin-top:0.5rem"><span class="spark-badge">carbon model</span></div>
        `;
    }
}

// ---- Telemetry Header ----

function renderTelemetry(data) {
    const flight = data.flight || data;
    const idEl = document.getElementById('flight-id');
    const routeEl = document.getElementById('flight-route');
    const telEl = document.getElementById('flight-telemetry');

    if (idEl) idEl.textContent = flight.callsign || flight.flight_id || flight.route || 'Flight';
    if (routeEl) {
        const origin = flight.origin_iata || flight.origin || '';
        const dest = flight.dest_iata || flight.destination || '';
        routeEl.textContent = origin && dest ? `${origin} → ${dest}` : '';
    }

    if (telEl) {
        let parts = [];
        if (flight.on_ground === false) {
            parts.push(`<span>Airborne</span>`);
            if (flight.altitude_m) parts.push(`<span>Alt: ${Math.round(flight.altitude_m * 3.281).toLocaleString()} ft</span>`);
            if (flight.velocity_knots) parts.push(`<span>${Math.round(flight.velocity_knots)} kt</span>`);
        } else if (flight.on_ground === true) {
            parts.push(`<span>On Ground</span>`);
        }
        if (flight.timestamp) {
            const t = new Date(flight.timestamp * 1000);
            parts.push(`<span>Updated ${t.toLocaleTimeString('en-HK', { hour: '2-digit', minute: '2-digit' })}</span>`);
        }
        if (flight.risk_level) {
            const c = flight.risk_level === 'HIGH' ? '#f87171' : flight.risk_level === 'MEDIUM' ? '#fb923c' : '#4ade80';
            parts.push(`<span style="color:${c};border-color:${c}33">${escHtml(flight.risk_level)}</span>`);
        }
        telEl.innerHTML = parts.join('');
    }
}

// ---- HKO Warning ----

async function fetchHKOWarning() {
    const el = document.getElementById('hko-warning');
    if (!el) return;
    try {
        const resp = await fetch('https://data.weather.gov.hk/weatherAPI/opendata/weather.php?dataType=warningInfo&lang=en');
        const data = await resp.json();
        if (data?.details?.length > 0) {
            const msg = data.details.map(w => w.contents?.join(' ') || '').filter(Boolean)[0];
            if (msg) {
                const isTyphoon = /typhoon|signal/i.test(msg);
                el.className = `weather-warning${isTyphoon ? ' typhoon' : ''}`;
                el.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg><span>${escHtml(msg)}</span>`;
                el.classList.remove('hidden');
                return;
            }
        }
        el.classList.add('hidden');
    } catch { el.classList.add('hidden'); }
}

// ---- Model Panel ----

function toggleModelPanel() {
    const panel = document.getElementById('model-panel');
    if (panel) panel.classList.toggle('open');
}

// ---- Arrival Info Card ----

function renderArrivalCard(flight, isArrival) {
    const el = document.getElementById('fc-arrival');
    if (!el) return;
    if (!isArrival) { el.style.display = 'none'; return; }
    el.style.display = '';

    const gate = flight.gate || '';
    const predictedGate = flight.predicted_gate || '';
    const baggage = flight.baggage || '';
    const hall = flight.hall || '';
    const terminal = flight.terminal || '';
    const stand = flight.stand || '';
    const baggageWait = flight.predicted_baggage_wait_minutes;

    // Customs estimate based on flight arrival time, not page load time
    const hour = parseInt((flight.time || '').split(':')[0]) || new Date().getHours();
    const isPeak = (hour >= 7 && hour <= 10) || (hour >= 17 && hour <= 20);
    // Factor in concurrent arrivals if journey data is available
    const allFlightsArr = (typeof allFlights !== 'undefined' && Array.isArray(allFlights)) ? allFlights : [];
    const sameHourArrivals = allFlightsArr.filter(f => {
        const h = parseInt((f.time || '').split(':')[0]);
        return Math.abs(h - hour) <= 1;
    }).length;
    let customsEst, customsLabel;
    if (isPeak && sameHourArrivals > 15) {
        customsEst = '30-50 min'; customsLabel = 'Peak + high traffic';
    } else if (isPeak || sameHourArrivals > 10) {
        customsEst = '20-35 min'; customsLabel = 'Peak hours';
    } else if (sameHourArrivals > 5) {
        customsEst = '10-20 min'; customsLabel = 'Moderate traffic';
    } else {
        customsEst = '5-15 min'; customsLabel = 'Off-peak';
    }

    el.innerHTML = `
        <div class="stat-label">Arrival Info</div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:0.75rem;margin-top:0.5rem">
            <div>
                <div style="color:#475569;font-size:0.7rem;text-transform:uppercase;letter-spacing:0.05em">Gate</div>
                <div style="font-size:1.2rem;font-weight:800;color:#0f172a">${escHtml(gate || predictedGate || '--')}
                    ${!gate && predictedGate ? ' <span class="ai-badge" style="font-size:0.55rem;padding:0.12rem 0.35rem">ML Predicted</span>' : ''}
                </div>
            </div>
            <div>
                <div style="color:#475569;font-size:0.7rem;text-transform:uppercase;letter-spacing:0.05em">Baggage Belt</div>
                <div style="font-size:1.2rem;font-weight:800;color:#0f172a">${baggage ? `Belt ${escHtml(baggage)}` : '--'}
                    ${hall ? ` <span style="color:#475569;font-size:0.8rem">Hall ${escHtml(hall)}</span>` : ''}
                </div>
            </div>
            <div>
                <div style="color:#475569;font-size:0.7rem;text-transform:uppercase;letter-spacing:0.05em">Baggage Wait</div>
                <div style="font-size:1.2rem;font-weight:800;color:#a16207">${baggageWait ? `~${baggageWait} min` : '--'}
                    ${baggageWait ? ' <span class="ai-badge" style="font-size:0.55rem;padding:0.12rem 0.35rem">ML</span>' : ''}
                </div>
            </div>
            <div>
                <div style="color:#475569;font-size:0.7rem;text-transform:uppercase;letter-spacing:0.05em">Customs</div>
                <div style="font-size:1.2rem;font-weight:800;color:${isPeak ? '#fb923c' : '#4ade80'}">${customsEst}</div>
                <div style="font-size:0.7rem;color:#475569">${customsLabel}</div>
            </div>
        </div>
        ${terminal ? `<div style="margin-top:0.5rem;color:#475569;font-size:0.8rem">Terminal: ${escHtml(terminal)}${stand ? ` &bull; Stand: ${escHtml(stand)}` : ''}</div>` : ''}
    `;
}

// ---- Render from Journey API data ----

function renderFromJourneyData(data) {
    const f = data.flight;
    const isArr = data.is_arrival;
    currentFlightData = data;

    // Build route string
    const orig = isArr ? (f.origin || '') : 'HKG';
    const dest = isArr ? 'HKG' : (f.destination || '');
    currentRoute = `${orig}-${dest}`;

    // Update header
    const idEl = document.getElementById('flight-id');
    const routeEl = document.getElementById('flight-route');
    if (idEl) idEl.textContent = f.flight_no || 'Flight';
    if (routeEl) routeEl.textContent = `${orig} → ${dest}`;

    // Update location bar label for arrivals
    const locLabel = document.querySelector('#location-bar > span');
    if (locLabel && isArr) locLabel.textContent = 'Going to:';

    // Status in telemetry
    const telEl = document.getElementById('flight-telemetry');
    if (telEl) {
        let parts = [];
        if (f.status) parts.push(`<span style="color:${f.status.toLowerCase().includes('dep') || f.status.toLowerCase().includes('landed') ? '#4ade80' : '#94a3b8'}">${escHtml(f.status)}</span>`);
        if (f.terminal) parts.push(`<span>Terminal ${escHtml(f.terminal)}</span>`);
        if (f.gate) parts.push(`<span>Gate ${escHtml(f.gate)}</span>`);
        telEl.innerHTML = parts.join('');
    }

    // Prediction from delay_risk (if present)
    if (data.delay_risk?.delay_probabilities) {
        renderPrediction(data.delay_risk.delay_probabilities, { delay: { explanation: data.delay_risk.risk_factors?.join('. ') || '' }, delay_risk_pct: data.delay_risk.delay_risk_pct });
    } else {
        // No ML prediction available — show summary-based estimate
        fetchSummaryForRoute(currentRoute);
    }

    // Arrival info card
    renderArrivalCard(f, isArr);

    // Map — use journey's flight coords
    data.flight.dest_lat = f.dest_lat;
    data.flight.dest_lon = f.dest_lon;
    data.flight.origin_lat = f.origin_lat;
    data.flight.origin_lon = f.origin_lon;

    // For arrivals, flip map routing: HKIA → user destination
    if (isArr) {
        renderArrivalMap(data);
    } else {
        renderDualMap(data);
    }

    // Fetch additional data + weather + congestion (journey API doesn't provide these)
    fetchAdditionalData(currentRoute);
    fetchWeatherForCards();
    fetchCongestionForCard();
}

async function fetchWeatherForCards() {
    try {
        const resp = await fetch('https://data.weather.gov.hk/weatherAPI/opendata/weather.php?dataType=rhrread&lang=en');
        const data = await resp.json();
        if (data?.temperature?.data?.length > 0) {
            const hko = data.temperature.data.find(s => s.place === 'Hong Kong Observatory') || data.temperature.data[0];
            const windKmh = data?.wind?.data?.[0]?.value || null;
            const wind = windKmh !== null ? Math.round(windKmh / 1.852) : null;
            const iconCode = data?.icon?.[0];
            let conditions = 'Variable';
            if (iconCode >= 50 && iconCode <= 54) conditions = 'Sunny';
            else if (iconCode >= 60 && iconCode <= 64) conditions = 'Cloudy';
            else if (iconCode === 65) conditions = 'Overcast';
            else if (iconCode >= 70 && iconCode <= 77) conditions = 'Rain';
            else if (iconCode >= 80 && iconCode <= 83) conditions = 'Storm';
            renderWeatherCard({
                temp: hko?.value || 'N/A',
                wind: wind !== null ? wind : 'N/A',
                conditions: conditions,
            });
        }
    } catch {}
}

async function fetchCongestionForCard() {
    const congData = await apiFetch('/api/congestion');
    if (congData?.airports) {
        const hkg = congData.airports.find(a => a.airport_iata === 'HKG');
        if (hkg) {
            renderCongestionCard({
                origin: { congestion_label: hkg.congestion_label, congestion_ratio: hkg.congestion_ratio, departure_count: hkg.departure_count },
                destination: {}
            });
        }
    }
}

async function fetchSummaryForRoute(route) {
    const summary = await apiFetch('/api/summary');
    if (!summary || !Array.isArray(summary)) return;
    const match = summary.find(r => r.route === route);
    if (match) {
        const riskPct = match.delay_risk_pct / 100;
        const probs = {
            early: Math.max(0, 0.1 - riskPct * 0.08),
            on_time: Math.max(0, 0.5 - riskPct * 0.4),
            minor: 0.15 + riskPct * 0.1,
            significant: riskPct * 0.2,
            severe: riskPct * 0.1,
        };
        const total = Object.values(probs).reduce((s, v) => s + v, 0);
        Object.keys(probs).forEach(k => probs[k] /= total);
        renderPrediction(probs, { delay: {}, delay_risk_pct: match.delay_risk_pct }, true);
        renderWeatherCard(match.origin_weather);
    }
}

function renderRouteData(top, summary) {
    document.getElementById('flight-id').textContent = top.route;
    document.getElementById('flight-route').textContent = `${top.origin} → ${top.destination || ''}`;

    const riskPct = top.delay_risk_pct / 100;
    const probs = {
        early: Math.max(0, 0.1 - riskPct * 0.08),
        on_time: Math.max(0, 0.5 - riskPct * 0.4),
        minor: 0.15 + riskPct * 0.1,
        significant: riskPct * 0.2,
        severe: riskPct * 0.1,
    };
    const total = Object.values(probs).reduce((s, v) => s + v, 0);
    Object.keys(probs).forEach(k => probs[k] /= total);

    renderPrediction(probs, { delay: {}, delay_risk_pct: top.delay_risk_pct }, true);
    renderWeatherCard(top.origin_weather);
    renderArrivalCard({}, false);
    renderDualMap({ flight: top, delay_risk_pct: top.delay_risk_pct });
    fetchAdditionalData(top.route);
}

async function renderArrivalMap(data) {
    if (!flightMap) return;
    clearMapLayers();
    const bounds = L.latLngBounds();
    const flight = data.flight || {};

    // 1) Flight route: origin → HKIA (dashed arc)
    const origLat = flight.origin_lat;
    const origLon = flight.origin_lon;
    if (origLat && origLon) {
        const flightLine = L.polyline(
            [[origLat, origLon], HKIA_COORDS],
            { color: '#60a5fa', weight: 3, opacity: 0.7, dashArray: '10, 8' }
        ).addTo(flightMap);
        mapLayers.push(flightLine);

        const origIcon = L.divIcon({
            html: '<div style="background:#60a5fa;width:14px;height:14px;border-radius:50%;border:3px solid #fff;box-shadow:0 0 12px #60a5fa"></div>',
            className: '', iconSize: [14, 14], iconAnchor: [7, 7]
        });
        mapLayers.push(L.marker([origLat, origLon], { icon: origIcon }).addTo(flightMap).bindPopup(escHtml(flight.origin || 'Origin')));
        bounds.extend([origLat, origLon]);
    }

    // HKIA marker
    const hkiaIcon = L.divIcon({
        html: '<div style="background:#3b82f6;width:14px;height:14px;border-radius:50%;border:3px solid #fff;box-shadow:0 0 12px #3b82f6"></div>',
        className: '', iconSize: [14, 14], iconAnchor: [7, 7]
    });
    mapLayers.push(L.marker(HKIA_COORDS, { icon: hkiaIcon }).addTo(flightMap).bindPopup('HKIA'));
    bounds.extend(HKIA_COORDS);

    // 2) Ground route: HKIA → user's HK destination
    try {
        const osrmUrl = `${OSRM_BASE}/${HKIA_COORDS[1]},${HKIA_COORDS[0]};${userLon},${userLat}?overview=full&geometries=geojson`;
        const resp = await fetch(osrmUrl);
        const osrmData = await resp.json();
        if (osrmData.routes?.[0]) {
            const route = osrmData.routes[0];
            const groundLine = L.geoJSON(route.geometry, {
                style: { color: '#22c55e', weight: 4, opacity: 0.85, lineCap: 'round' }
            }).addTo(flightMap);
            mapLayers.push(groundLine);
            bounds.extend(groundLine.getBounds());
            data._groundDuration = Math.round(route.duration / 60);
            data._groundDistance = (route.distance / 1000).toFixed(1);
        }
    } catch (e) { console.warn('OSRM failed:', e); }

    // User destination marker
    const destIcon = L.divIcon({
        html: '<div style="background:#22c55e;width:14px;height:14px;border-radius:50%;border:3px solid #fff;box-shadow:0 0 12px #22c55e"></div>',
        className: '', iconSize: [14, 14], iconAnchor: [7, 7]
    });
    mapLayers.push(L.marker([userLat, userLon], { icon: destIcon }).addTo(flightMap).bindPopup('Your Destination'));
    bounds.extend([userLat, userLon]);

    flightMap.fitBounds(bounds, { padding: [40, 40], maxZoom: 14 });

    // Info overlay
    const infoEl = document.getElementById('map-info');
    if (infoEl && data._groundDuration) {
        infoEl.innerHTML = `<div style="font-size:1.1rem;font-weight:800;color:#fff">${data._groundDuration} min from HKIA</div><div style="font-size:0.8rem;color:#475569">${data._groundDistance} km via road</div>`;
        infoEl.classList.remove('hidden');
    }
}

// ---- Geocoding (Nominatim, free, no key) ----

async function geocodeLocation(query) {
    try {
        const resp = await fetch(`https://nominatim.openstreetmap.org/search?q=${encodeURIComponent(query + ', Hong Kong')}&format=json&limit=1`);
        const results = await resp.json();
        if (results.length > 0) {
            return { lat: parseFloat(results[0].lat), lon: parseFloat(results[0].lon), name: results[0].display_name };
        }
    } catch {}
    return null;
}

// ---- Main Fetch ----

function showLoadingCards() {
    ['fc-weather','fc-congestion','fc-disruption','fc-aircraft','fc-demand','fc-carbon'].forEach(id => {
        const el = document.getElementById(id);
        if (el && el.querySelector('.stat-number')?.textContent === '--') {
            el.querySelector('.stat-number').innerHTML = '<span style="animation:livePulse 1.5s ease-in-out infinite;color:#475569">Loading...</span>';
        }
    });
}

async function fetchFlightData() {
    const params = new URLSearchParams(window.location.search);
    const flightId = params.get('id');
    const route = params.get('route');
    const origin = params.get('origin');

    showLoadingCards();

    // Try direct flight lookup first (live_scores table)
    if (flightId) {
        const data = await apiFetch(`/api/flight/${encodeURIComponent(flightId)}`);
        if (data && !data.error) {
            currentFlightData = data;
            currentRoute = data.route || `${data.origin_iata}-${data.dest_iata || ''}`;
            renderTelemetry(data);
            renderPrediction(data.delay?.probabilities || {}, data);
            renderWeatherCard(data.weather || data.origin_weather);
            renderCongestionCard(data.congestion);
            renderAircraftCard(data.aircraft);
            renderArrivalCard({}, false); // hide arrival card
            renderDualMap(data);
            fetchAdditionalData(currentRoute);
            return;
        }

        // FALLBACK: Try journey API (HKIA FIDS data — works for any HKIA flight)
        const dateParam = new URLSearchParams(window.location.search).get('date') || new Date().toISOString().split('T')[0];
        const journeyData = await apiFetch(`/api/journey/flight/${encodeURIComponent(flightId)}?date=${dateParam}&risk_profile=normal&origin_lat=${userLat}&origin_lon=${userLon}`);
        if (journeyData && journeyData.flight) {
            renderFromJourneyData(journeyData);
            return;
        }

        // FALLBACK 2: Try matching flight number to a route in summary
        const summary = await apiFetch('/api/summary');
        if (summary && Array.isArray(summary)) {
            // Try matching by flight number prefix (e.g. CX → Cathay Pacific routes from HKG)
            const carrierPrefix = flightId.replace(/[0-9\s]/g, '').toUpperCase();
            const match = summary.find(r => r.route.includes('HKG') && r.carrier === carrierPrefix) || summary.find(r => r.route.includes('HKG'));
            if (match) {
                currentRoute = match.route;
                currentFlightData = match;
                renderRouteData(match, summary);
                return;
            }
        }
    }

    // Route-based or origin-based fallback
    const summary = await apiFetch('/api/summary');
    if (!summary || !Array.isArray(summary)) {
        document.getElementById('flight-id').textContent = 'No data available';
        return;
    }

    let routes;
    if (route) {
        routes = summary.filter(r => r.route === route);
        currentRoute = route;
    } else if (origin) {
        routes = summary.filter(r => r.origin === origin);
        currentRoute = routes[0]?.route;
    } else {
        document.getElementById('flight-id').textContent = 'Search for a flight';
        document.getElementById('prediction-display').innerHTML = `
            <div style="text-align:center;padding:2rem">
                <div style="font-size:1.3rem;font-weight:700;color:#1e293b;margin-bottom:0.5rem">Enter a flight number or route</div>
                <div style="color:#475569">Use the <a href="journey.html" style="color:#0369a1">journey planner</a> to search for your flight</div>
            </div>
        `;
        return;
    }

    if (routes && routes.length > 0) {
        const top = routes[0];
        currentFlightData = top;
        document.getElementById('flight-id').textContent = top.route;
        document.getElementById('flight-route').textContent = `${top.origin} → ${top.destination || ''}`;

        // Compute probabilities from risk level for route-level view
        const riskPct = top.delay_risk_pct / 100;
        const probs = {
            early: Math.max(0, 0.1 - riskPct * 0.08),
            on_time: Math.max(0, 0.5 - riskPct * 0.4),
            minor: 0.15 + riskPct * 0.1,
            significant: riskPct * 0.2,
            severe: riskPct * 0.1,
        };
        // Normalize
        const total = Object.values(probs).reduce((s, v) => s + v, 0);
        Object.keys(probs).forEach(k => probs[k] /= total);

        renderPrediction(probs, { delay: { risk_pct: top.delay_risk_pct }, delay_risk_pct: top.delay_risk_pct }, true);
        renderWeatherCard(top.origin_weather);

        // Set up basic data for map
        top.dest_lat = null; // We don't have coords in summary, map will just show ground route
        renderDualMap({ flight: top, delay_risk_pct: top.delay_risk_pct });

        fetchAdditionalData(top.route);
    }
}

async function fetchAdditionalData(route) {
    if (!route) return;

    const [disruption, demand, carbon] = await Promise.all([
        fetchDisruptionForRoute(route),
        apiFetch(`/api/demand/${encodeURIComponent(route)}`, { silent: true }),
        apiFetch(`/api/carbon/${encodeURIComponent(route)}`, { silent: true }),
    ]);

    renderDisruptionCard(disruption);
    renderDemandCard(demand);
    renderCarbonCard(carbon);
}

async function fetchDisruptionForRoute(route) {
    // Try route-specific endpoint first
    let data = await apiFetch(`/api/disruption/${encodeURIComponent(route)}`, { silent: true });
    if (data && !data.message) return data;

    // Fallback: fetch all disruptions and filter client-side
    const all = await apiFetch('/api/disruption', { silent: true });
    if (Array.isArray(all)) {
        return all.find(d => d.route === route) || { disruption_score: 0, description: 'No disruptions' };
    }
    return null;
}

// ---- Init ----

async function renderDemoDetail() {
    const main = document.querySelector('main');
    main.innerHTML = '<p role="status">Loading scenario details…</p>';
    const id = new URLSearchParams(window.location.search).get('id') || 'SP101';
    const date = new URLSearchParams(window.location.search).get('date') || new Date().toISOString().slice(0,10);
    const data = await apiFetch(`/api/journey/flight/${encodeURIComponent(id)}?date=${encodeURIComponent(date)}`);
    if (!data?.flight) {
        main.innerHTML = '<h1>Flight scenario unavailable</h1><p role="alert">That sample flight could not be loaded. Check the local server and choose a sample flight.</p><p><a href="journey.html">Return to Journey Planner</a></p>';
        return;
    }
    const flight = data.flight;
    const other = flight.destination || flight.origin;
    const [summary, carbon, demand, aircraft] = await Promise.all([
        apiFetch('/api/summary'), apiFetch(`/api/carbon/HKG-${encodeURIComponent(other)}`),
        apiFetch(`/api/demand/HKG-${encodeURIComponent(other)}`), apiFetch('/api/aircraft')]);
    const row = summary?.find(r => r.destination === other);
    const ac = aircraft?.A320;
    main.innerHTML = `<aside class="demo-notice">Synthetic demo · Original invented flight scenario. Heuristic estimates are not trained model predictions or travel advice. No validated model accuracy is claimed.</aside>
        <p><a href="journey.html">← Journey Planner</a> · <a href="dashboard.html">Route overview</a> · <a href="aircraft.html">Aircraft</a></p>
        <h1 style="margin-top:1.5rem">${escHtml(flight.flight_no)} · ${data.is_arrival ? escHtml(other) + ' → HKG' : 'HKG → ' + escHtml(other)}</h1>
        <p>${escHtml(flight.status)} · ${escHtml(data.date)} · ${escHtml(flight.time)} HKT · ${escHtml(flight.terminal)}</p>
        <div class="scenario-factors" style="margin:2rem 0">
            <div><span>Scenario risk</span><strong>${data.delay_risk.delay_risk_pct}% · ${escHtml(data.delay_risk.risk_level)}</strong><small>Journey heuristic, same as planner</small></div>
            <div><span>Weather input</span><strong>${row?.origin_weather ? `${row.origin_weather.temp}°C · ${row.origin_weather.wind} kt` : 'Unavailable'}</strong><small>Synthetic HKG conditions</small></div>
            <div><span>Demand input</span><strong>${demand ? Math.round(demand.load_factor * 100) + '% load' : 'Unavailable'}</strong><small>Invented scenario load</small></div>
            <div><span>Carbon input</span><strong>${carbon ? carbon.co2_equivalent_kg + ' kg CO₂e / seat' : 'Unavailable'}</strong><small>Invented scenario estimate</small></div>
            <div><span>Aircraft input</span><strong>${escHtml(ac?.name || 'Unavailable')}</strong><small>${ac ? ac.avg_seats + ' sample seats' : 'No sample aircraft'}</small></div>
            <div><span>Congestion</span><strong>No live observation</strong><small>Not inferred from sample flights</small></div>
        </div>
        <section class="section"><h2>Journey timeline</h2><ol class="scenario-timeline">${data.timeline.map(t => `<li><strong>${escHtml(t.time)}</strong> ${escHtml(t.label)}</li>`).join('')}</ol></section>
        <section class="section"><h2>Illustrative ground transport</h2>${(data.ground_transport?.options || []).map(o => `<p class="demo-option"><strong>${escHtml(o.name)}</strong> · ${o.duration_min} min · HKD ${o.cost_hkd}<br><small>Scenario estimate; check current fares before travel.</small></p>`).join('') || '<p>No sample transport options available.</p>'}</section>
        <section class="section"><h2>How this scenario works</h2><p>The existing Journey API computes timing, risk and transport choices from synthetic provider inputs. No trained delay model is loaded. Map tiles, live tracking and browser notifications are disabled in the local demonstration.</p><p><a href="journey.html">Try another scenario</a></p></section>`;
}

document.addEventListener('DOMContentLoaded', async () => {
    await modeReady;
    if (localDemo) { await renderDemoDetail(); return; }
    setTimeout(() => {
        initFlightMap();
        if (flightMap) flightMap.invalidateSize();
    }, 100);

    // Try GPS silently on load
    if (navigator.geolocation) {
        navigator.geolocation.getCurrentPosition(
            (pos) => {
                userLat = pos.coords.latitude;
                userLon = pos.coords.longitude;
                const status = document.getElementById('location-status');
                if (status) status.textContent = `GPS: ${userLat.toFixed(3)}, ${userLon.toFixed(3)}`;
                const btn = document.getElementById('gps-btn');
                if (btn) { btn.textContent = 'GPS Active'; btn.style.color = '#4ade80'; btn.style.borderColor = 'rgba(34,197,94,0.5)'; }
            },
            () => {} // Silently fail
        );
    }

    requireAuthNonBlocking(() => {
        fetchFlightData();
        fetchHKOWarning();
        setInterval(fetchFlightData, 30000);
        setInterval(fetchHKOWarning, 300000);
    });
});
