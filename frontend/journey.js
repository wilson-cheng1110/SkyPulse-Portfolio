/**
 * Journey Planner — form-driven search, flight cards, saved flights,
 * non-blocking auth, live transport, notifications.
 */

let currentType = 'departure';
let currentRiskProfile = localStorage.getItem('skypulse_risk_profile') || 'normal';
let allFlights = [];
let journeyMap = null;
let journeyMapLine = null;
let journeyMarkers = [];
let groundRouteLayer = null;
let otherPlanesLayer = [];
let currentMapMode = 'ground';
let currentFlightData = null;
let delayChart = null;
let selectedFlightId = null;
let selectedFlightNo = null;
let journeyUserLat = 22.283;
let journeyUserLon = 114.175;
let dataReady = false;
let lastSearchQuery = null;

function getToday() { return new Date().toISOString().split('T')[0]; }

function debugLog() {
    // Production: disabled. Enable for dev by uncommenting below:
    // console.log('[SkyPulse]', new Date().toLocaleTimeString('en-HK'), ...arguments);
}

function escHtml(s) { return String(s).replace(/&/g,'&amp;').replace(/'/g,'&#39;').replace(/"/g,'&quot;').replace(/</g,'&lt;').replace(/>/g,'&gt;'); }

// =========================================================================
// DATA READINESS — single source of truth
// =========================================================================

function setDataReady() {
    dataReady = true;
    const btn = document.getElementById('journey-submit');
    const label = document.getElementById('loading-label');
    if (btn) { btn.disabled = false; btn.textContent = 'Find My Flight'; }
    if (label) label.classList.add('hidden');
}

function setDataLoading() {
    const btn = document.getElementById('journey-submit');
    const label = document.getElementById('loading-label');
    if (btn) { btn.disabled = true; btn.textContent = 'Loading flight data...'; }
    if (label) label.classList.remove('hidden');
}

// LocalStorage flight cache (instant load on return visits)
function cacheFlights(flights, type) {
    try {
        localStorage.setItem(`skypulse_flights_${type}`, JSON.stringify({
            flights, date: getToday(), ts: Date.now()
        }));
    } catch {}
}

function loadCachedFlights(type) {
    try {
        const raw = localStorage.getItem(`skypulse_flights_${type}`);
        if (!raw) return null;
        const cache = JSON.parse(raw);
        // Valid if cached today and less than 10 minutes old
        if (cache.date === getToday() && (Date.now() - cache.ts) < 600000) {
            // Validate cached data isn't poisoned
            if (cache.flights.some(f => f.flight_no && /<[^>]*>/.test(f.flight_no))) {
                localStorage.removeItem(`skypulse_flights_${type}`);
                return null;
            }
            return cache.flights;
        }
    } catch {}
    return null;
}

// =========================================================================
// FLOW CONTROL
// =========================================================================

function showForm() {
    document.getElementById('journey-form')?.classList.remove('hidden');
    document.getElementById('flight-picker')?.classList.add('hidden');
    document.getElementById('journey-detail')?.classList.add('hidden');
    selectedFlightId = null;
    selectedFlightNo = null;
    currentFlightData = null;
}

function showFlightPicker(flights, dest) {
    document.getElementById('journey-form')?.classList.add('hidden');
    document.getElementById('flight-picker')?.classList.remove('hidden');
    document.getElementById('journey-detail')?.classList.add('hidden');

    const isArr = currentType === 'arrival';
    const pickerTitle = document.getElementById('picker-title');
    if (pickerTitle) pickerTitle.textContent = `${isArr ? 'Arrivals from' : 'Flights to'} ${dest}`;

    const container = document.getElementById('flight-cards');
    container.innerHTML = flights.map(f => {
        const flightId = f.flight_no.replace(/\s+/g, '');
        const place = isArr ? (f.origin || '') : (f.destination || '');
        const gateInfo = isArr ? (f.baggage ? `Belt ${f.baggage}` : '') : (f.gate ? `Gate ${f.gate}` : (f.predicted_gate ? `Exp. ${f.predicted_gate}` : ''));
        return `
            <div class="flight-card" role="button" tabindex="0" onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();this.click()}" onclick="selectFlight('${escHtml(flightId)}', '${escHtml(f.flight_no)}')">
                <div class="flight-card-header">
                    <strong style="color:#0f172a;font-size:1.05rem">${escHtml(f.flight_no)}</strong>
                    <span class="flight-card-time">${escHtml(f.time || '')}</span>
                </div>
                <div style="display:flex;justify-content:space-between;align-items:center;margin-top:0.4rem">
                    <span style="color:#475569;font-size:0.85rem">${escHtml(gateInfo)}${f.terminal ? ` • ${escHtml(f.terminal)}` : ''}</span>
                    <span style="${statusClass(f.status)};font-weight:600;font-size:0.85rem">${f.schedule_only ? 'Scheduled' : escHtml(f.status || 'Scheduled')}</span>
                </div>
                ${f.codeshares?.length ? `<div class="flight-card-carrier">${escHtml(f.codeshares.join(', '))}</div>` : ''}
            </div>
        `;
    }).join('');
}

async function onSearchSubmit() {
    const input = document.getElementById('journey-search')?.value.trim();
    const errorEl = document.getElementById('form-error');
    if (!input) {
        errorEl.textContent = 'Enter a flight number or destination';
        errorEl.classList.remove('hidden');
        return;
    }
    errorEl.classList.add('hidden');

    lastSearchQuery = input;
    const isFlightNumber = /^[A-Z]{2}\s?\d{1,4}[A-Z]?$/i.test(input);

    if (isFlightNumber) {
        const normalized = input.replace(/\s+/g, '').toUpperCase();
        selectFlight(normalized, input.toUpperCase());
        return;
    }

    // Destination search — data must be ready (button is disabled until then)
    if (allFlights.length === 0) {
        const errorEl = document.getElementById('form-error');
        if (errorEl) {
            errorEl.textContent = 'Flight data is still loading — please wait a moment and try again';
            errorEl.classList.remove('hidden');
        }
        return;
    }

    const q = input.toUpperCase();
    const isArr = currentType === 'arrival';
    const matches = allFlights.filter(f => {
        const iata = isArr ? (f.origin || '') : (f.destination || '');
        const iataUpper = iata.toUpperCase();
        // Direct IATA match
        if (iataUpper.includes(q)) return true;
        // Flight number match
        if ((f.flight_no || '').toUpperCase().includes(q)) return true;
        // City/airport name fuzzy match (e.g. "Tokyo" -> NRT/HND, "London" -> LHR)
        const airportName = AIRPORT_NAMES[iataUpper] || '';
        if (fuzzyMatch(q, airportName)) return true;
        if (fuzzyMatch(q, iataUpper)) return true;
        return false;
    });

    if (matches.length === 0) {
        // If input looks like it could be a flight number (has digits), try as flight
        const hasDigits = /\d/.test(input);
        if (hasDigits) {
            const normalized = input.replace(/\s+/g, '').toUpperCase();
            selectFlight(normalized, input.toUpperCase());
            return;
        }
        // "Did you mean?" — find closest airport name using simple similarity
        const errorEl = document.getElementById('form-error');
        if (errorEl) {
            const date = document.getElementById('date-picker')?.value || getToday();
            // Collect all unique destinations with names
            const destSet = new Map();
            allFlights.forEach(f => {
                const code = isArr ? (f.origin || '') : (f.destination || '');
                if (code && !destSet.has(code)) {
                    destSet.set(code, AIRPORT_NAMES[code] || (AIRPORT_META[code] || {}).name || code);
                }
            });
            // Find best match by checking if any word in the query starts the same as a destination
            const qUp = q.toLowerCase();
            let bestMatch = null;
            let bestScore = 0;
            for (const [code, name] of destSet) {
                const nameLow = name.toLowerCase();
                // Simple: how many chars match from start
                let score = 0;
                for (let i = 0; i < Math.min(qUp.length, nameLow.length); i++) {
                    if (qUp[i] === nameLow[i]) score++;
                    else break;
                }
                // Also check word starts
                const qWords = qUp.split(/\s+/);
                const nWords = nameLow.split(/\s+/);
                for (const qw of qWords) {
                    for (const nw of nWords) {
                        if (nw.startsWith(qw.slice(0, 3)) && qw.length >= 3) score += 3;
                    }
                }
                if (score > bestScore) { bestScore = score; bestMatch = { code, name }; }
            }

            if (bestMatch && bestScore >= 3) {
                errorEl.innerHTML = `No HKIA flights ${isArr ? 'from' : 'to'} "${escHtml(input)}". Did you mean <a href="#" onclick="document.getElementById('journey-search').value='${escHtml(bestMatch.name)} (${escHtml(bestMatch.code)})';onSearchSubmit();return false;" style="color:#0369a1;font-weight:600">${escHtml(bestMatch.name)} (${escHtml(bestMatch.code)})</a>?`;
            } else {
                errorEl.textContent = allFlights.length === 0
                    ? 'Still loading flight data — please try again in a moment'
                    : `No HKIA flights ${isArr ? 'from' : 'to'} "${input}" — try a city name or IATA code (e.g. Tokyo, NRT)`;
            }
            errorEl.classList.remove('hidden');
        }
        return;
    } else if (matches.length === 1) {
        const f = matches[0];
        selectFlight(f.flight_no.replace(/\s+/g, ''), f.flight_no);
    } else {
        showFlightPicker(matches, input);
    }
}

// =========================================================================
// SAVED FLIGHTS (localStorage)
// =========================================================================

function getSavedFlights() {
    try {
        const saved = JSON.parse(localStorage.getItem('skypulse_saved_flights') || '[]');
        const twoDaysAgo = Date.now() - 2 * 24 * 60 * 60 * 1000;
        return saved.filter(f => f.saved_at > twoDaysAgo);
    } catch { return []; }
}

function saveFlight(flightNo, date, type) {
    const saved = getSavedFlights();
    if (saved.find(f => f.flight_no === flightNo && f.date === date)) return;
    saved.push({ flight_no: flightNo, date, type, saved_at: Date.now() });
    localStorage.setItem('skypulse_saved_flights', JSON.stringify(saved));
    renderSavedFlights();
}

function removeSavedFlight(flightNo, date) {
    let saved = getSavedFlights();
    saved = saved.filter(f => !(f.flight_no === flightNo && f.date === date));
    localStorage.setItem('skypulse_saved_flights', JSON.stringify(saved));
    renderSavedFlights();
}

function renderSavedFlights() {
    const el = document.getElementById('saved-flights');
    if (!el) return;
    const saved = getSavedFlights();
    if (saved.length === 0) { el.classList.add('hidden'); return; }
    el.classList.remove('hidden');
    el.innerHTML = `
        <div style="color:#475569;font-size:0.8rem;font-weight:600;text-transform:uppercase;letter-spacing:0.06em;margin-bottom:0.5rem">Your Saved Flights</div>
        <div class="saved-flights-bar">
            ${saved.map(f => {
                const id = f.flight_no.replace(/\s+/g, '');
                const icon = f.type === 'arrival' ? '&#9992;&#xFE0E; ↓' : '&#9992;&#xFE0E; ↑';
                return `<div class="saved-chip">
                    <button onclick="selectFlight('${escHtml(id)}', '${escHtml(f.flight_no)}')">${icon} ${escHtml(f.flight_no)} (${f.date.slice(5)})</button>
                    <button class="remove" aria-label="Remove saved ${escHtml(f.flight_no)}" onclick="removeSavedFlight('${escHtml(f.flight_no)}','${escHtml(f.date)}')">&times;</button>
                </div>`;
            }).join('')}
        </div>
    `;
}

function saveCurrentFlight() {
    if (!selectedFlightNo) return;
    const date = document.getElementById('date-picker')?.value || getToday();
    saveFlight(selectedFlightNo, date, currentType);
    const btn = document.getElementById('save-btn');
    if (btn) { btn.textContent = 'Saved!'; btn.style.color = '#4ade80'; btn.style.borderColor = 'rgba(34,197,94,0.3)'; }
}

// =========================================================================
// NOTIFICATIONS
// =========================================================================

function scheduleCurrentNotification() {
    if (localDemo) {
        const btn = document.getElementById('notify-btn');
        if (btn) { btn.textContent = 'Notifications unavailable in demo'; btn.disabled = true; }
        return;
    }
    if (!selectedFlightNo || !currentFlightData) return;
    if (!('Notification' in window)) { alert('Notifications not supported in this browser'); return; }

    Notification.requestPermission().then(perm => {
        if (perm !== 'granted') return;
        const btn = document.getElementById('notify-btn');
        if (btn) { btn.textContent = 'Notification set!'; btn.style.color = '#4ade80'; btn.style.borderColor = 'rgba(34,197,94,0.3)'; }

        // For departures: notify at recommended leave time
        if (!currentFlightData.is_arrival && currentFlightData.departure_advice?.recommended_leave_time) {
            const leaveTime = currentFlightData.departure_advice.recommended_leave_time;
            const today = document.getElementById('date-picker')?.value || getToday();
            const leaveDate = new Date(`${today}T${leaveTime}:00+08:00`);
            const msUntil = leaveDate.getTime() - Date.now();
            if (msUntil > 0) {
                setTimeout(() => {
                    new Notification(`Time to leave for ${selectedFlightNo}!`, {
                        body: `Leave by ${leaveTime} for your flight.`,
                        icon: 'data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><text y=".9em" font-size="90">✈</text></svg>'
                    });
                }, msUntil);
            }
        }
    });
}

// Poll saved flights for status changes
async function pollSavedFlightStatus() {
    const saved = getSavedFlights();
    if (saved.length === 0 || !('Notification' in window) || Notification.permission !== 'granted') return;
    const date = getToday();

    for (const f of saved) {
        if (f.date !== date || f.notified) continue;
        const id = f.flight_no.replace(/\s+/g, '');
        const data = await apiFetch(`/api/journey/flight/${id}?date=${date}`, { silent: true });
        if (!data?.flight) continue;

        const status = (data.flight.status || '').toLowerCase();
        if (f.type === 'arrival' && (status.includes('landed') || status.includes('at gate'))) {
            const belt = data.flight.baggage ? `Belt ${data.flight.baggage}` : '';
            const hall = data.flight.hall ? `Hall ${data.flight.hall}` : '';
            new Notification(`${f.flight_no} has landed!`, { body: `${belt} ${hall}`.trim() || 'Check arrival info' });
            f.notified = true;
            localStorage.setItem('skypulse_saved_flights', JSON.stringify(getSavedFlights().map(s => s.flight_no === f.flight_no && s.date === f.date ? f : s)));
        }
    }
}

// =========================================================================
// AUTOCOMPLETE (populate datalist from flight data)
// =========================================================================

function populateAutocomplete() {
    const datalist = document.getElementById('journey-suggestions');
    if (!datalist || !allFlights.length) return;

    const isArr = currentType === 'arrival';
    const places = new Set();
    const flightNos = [];

    allFlights.forEach(f => {
        const place = isArr ? (f.origin || '') : (f.destination || '');
        if (place) {
            const name = AIRPORT_NAMES[place];
            places.add(name ? `${name} (${place})` : place);
        }
        if (f.flight_no) flightNos.push(f.flight_no);
    });

    const options = [...Array.from(places).sort(), ...flightNos.slice(0, 50)];
    datalist.innerHTML = options.map(o => `<option value="${escHtml(o)}">`).join('');
}

// =========================================================================
// FETCH FLIGHTS (background, for autocomplete + picker)
// =========================================================================

// =========================================================================
// SELF-LEARNING AIRPORT DATABASE
// Pre-seeded with common names, auto-populated from API responses.
// Any new HKIA route automatically works — no manual updates needed.
// =========================================================================

const AIRPORT_NAMES = {
    'NRT':'Tokyo Narita','HND':'Tokyo Haneda','KIX':'Osaka Kansai','FUK':'Fukuoka','CTS':'Sapporo',
    'ICN':'Seoul Incheon','GMP':'Seoul Gimpo','PUS':'Busan','CJU':'Jeju',
    'BKK':'Bangkok','CNX':'Chiang Mai','HKT':'Phuket',
    'SIN':'Singapore','KUL':'Kuala Lumpur','PEN':'Penang',
    'MNL':'Manila','CEB':'Cebu','CGK':'Jakarta','DPS':'Bali Denpasar',
    'SGN':'Ho Chi Minh','HAN':'Hanoi','DAD':'Da Nang',
    'RGN':'Yangon','PNH':'Phnom Penh','REP':'Siem Reap',
    'TPE':'Taipei','KHH':'Kaohsiung','RMQ':'Taichung',
    'PVG':'Shanghai Pudong','SHA':'Shanghai Hongqiao','PEK':'Beijing','PKX':'Beijing Daxing',
    'CAN':'Guangzhou','SZX':'Shenzhen','CTU':'Chengdu','CKG':'Chongqing','XMN':'Xiamen','NKG':'Nanjing',
    'SYD':'Sydney','MEL':'Melbourne','BNE':'Brisbane','AKL':'Auckland','PER':'Perth',
    'LHR':'London Heathrow','LGW':'London Gatwick','CDG':'Paris','FRA':'Frankfurt',
    'AMS':'Amsterdam','FCO':'Rome','BCN':'Barcelona','MAD':'Madrid','MUC':'Munich','ZRH':'Zurich',
    'IST':'Istanbul','DXB':'Dubai','DOH':'Doha','AUH':'Abu Dhabi',
    'DEL':'Delhi','BOM':'Mumbai','BLR':'Bangalore','CCU':'Kolkata','CMB':'Colombo','MLE':'Maldives',
    'JFK':'New York JFK','EWR':'New York Newark','LAX':'Los Angeles','SFO':'San Francisco','ORD':'Chicago O\'Hare',
    'DFW':'Dallas Fort Worth','IAH':'Houston','ATL':'Atlanta','SEA':'Seattle','MIA':'Miami',
    'MSP':'Minneapolis','DTW':'Detroit','PHX':'Phoenix',
    'YVR':'Vancouver','YYZ':'Toronto','BOS':'Boston',
    'ADD':'Addis Ababa','JNB':'Johannesburg','NBO':'Nairobi',
    'MXP':'Milan','MAN':'Manchester','EDI':'Edinburgh','DUB':'Dublin',
};

// Extended airport metadata: auto-populated from API responses
// Keys: iata → { name, country, lat, lon }
const AIRPORT_META = {};

// Country code → currency (covers every country an airline flies to)
const COUNTRY_CURRENCY = {
    JP:'JPY',KR:'KRW',TH:'THB',SG:'SGD',MY:'MYR',PH:'PHP',ID:'IDR',VN:'VND',
    MM:'MMK',KH:'USD',LA:'LAK',TW:'TWD',CN:'CNY',MO:'MOP',AU:'AUD',NZ:'NZD',MP:'USD',
    GB:'GBP',FR:'EUR',DE:'EUR',NL:'EUR',IT:'EUR',ES:'EUR',PT:'EUR',AT:'EUR',
    BE:'EUR',IE:'EUR',FI:'EUR',GR:'EUR',CZ:'CZK',PL:'PLN',HU:'HUF',RO:'RON',
    CH:'CHF',NO:'NOK',SE:'SEK',DK:'DKK',IS:'ISK',
    TR:'TRY',AE:'AED',QA:'QAR',SA:'SAR',BH:'BHD',OM:'OMR',KW:'KWD',
    IN:'INR',LK:'LKR',MV:'USD',BD:'BDT',NP:'NPR',PK:'PKR',
    US:'USD',CA:'CAD',MX:'MXN',BR:'BRL',AR:'ARS',CL:'CLP',CO:'COP',PE:'PEN',
    ET:'ETB',ZA:'ZAR',KE:'KES',EG:'EGP',MA:'MAD',NG:'NGN',GH:'GHS',
    RU:'RUB',UA:'UAH',IL:'ILS',JO:'JOD',LB:'LBP',GE:'GEL',
    FJ:'FJD',PG:'PGK',MU:'MUR',SC:'SCR',
    HK:'HKD',
};

/** Learn airport metadata from API flight data. Called when flights arrive. */
function learnAirports(flights, isArrival) {
    for (const f of flights) {
        const code = isArrival ? (f.origin || '') : (f.destination || '');
        if (!code || code.length !== 3) continue;
        // Learn from API-enriched fields
        if (f.dest_city && !AIRPORT_NAMES[code]) {
            AIRPORT_NAMES[code] = f.dest_city;
        }
        if (f.dest_city || f.dest_country || f.dest_lat) {
            AIRPORT_META[code] = {
                name: f.dest_city || AIRPORT_NAMES[code] || code,
                country: f.dest_country || (AIRPORT_META[code] || {}).country || '',
                lat: f.dest_lat || (AIRPORT_META[code] || {}).lat,
                lon: f.dest_lon || (AIRPORT_META[code] || {}).lon,
            };
        }
    }
}

/** Get currency for an airport IATA code */
function getCurrency(iata) {
    const meta = AIRPORT_META[iata];
    if (meta && meta.country) return COUNTRY_CURRENCY[meta.country] || '';
    return '';
}

/** Get packing tip from latitude + month. Works for ANY airport on Earth. */
function getPackingTip(lat, month) {
    if (lat == null) return 'Check destination weather before packing';
    const absLat = Math.abs(lat);
    // Southern hemisphere: flip seasons
    const isSouth = lat < 0;
    const effectiveMonth = isSouth ? ((month + 5) % 12) + 1 : month;

    // Tropical (within ~23.5° of equator)
    if (absLat < 24) {
        if (effectiveMonth >= 6 && effectiveMonth <= 10) return 'Tropical — light clothes, umbrella for monsoon/rain season';
        return 'Tropical — light clothes, sunscreen, rain gear';
    }
    // Subtropical (24-35°)
    if (absLat < 35) {
        if (effectiveMonth >= 11 || effectiveMonth <= 2) return 'Cool to mild — bring layers and a light jacket';
        if (effectiveMonth >= 6 && effectiveMonth <= 8) return 'Hot & humid — light clothes, sunscreen';
        return 'Mild & pleasant — light layers';
    }
    // Temperate (35-55°)
    if (absLat < 55) {
        if (effectiveMonth >= 11 || effectiveMonth <= 2) return 'Cold — warm coat, layers, possibly snow';
        if (effectiveMonth >= 6 && effectiveMonth <= 8) return 'Warm — light clothes, rain jacket';
        return 'Mild — bring layers and a rain jacket';
    }
    // Subarctic / polar (55°+)
    if (effectiveMonth >= 11 || effectiveMonth <= 3) return 'Very cold — heavy coat, thermal layers essential';
    if (effectiveMonth >= 6 && effectiveMonth <= 8) return 'Cool — warm layers, waterproof jacket';
    return 'Cold — warm coat and layers needed';
}

// Desert/arid override for known regions
function getPackingTipForAirport(iata, lat, month) {
    // Specific climate overrides for regions latitude alone can't capture
    const arid = ['DXB','DOH','AUH','RUH','JED','MCT','BAH','KWI','CAI','HRG','SSH'];
    if (arid.includes(iata)) {
        if (month >= 5 && month <= 9) return 'Extremely hot & dry — light clothes, sunglasses, stay hydrated';
        return 'Hot & dry — light clothes, sunglasses, cool evenings';
    }
    return getPackingTip(lat, month);
}

function fuzzyMatch(query, text) {
    if (!query || !text) return false;
    const q = query.toUpperCase().trim();
    const t = text.toUpperCase().trim();
    // Exact or substring match (short query in long text)
    if (t.includes(q)) return true;
    // Only match "long text contains short text" if text is short (city name, not full query)
    if (q.includes(t) && t.length >= 4) return true;
    // Word overlap — require 4+ char words to avoid "GO", "OR", "AN" false positives
    // Also skip common filler words
    const stopWords = new Set(['THE','AND','FOR','FROM','WITH','CITY','PORT','NEW','SOUTH','NORTH','EAST','WEST']);
    const qWords = q.split(/\s+/).filter(w => w.length >= 4 && !stopWords.has(w));
    const tWords = t.split(/\s+/).filter(w => w.length >= 4 && !stopWords.has(w));
    // At least one significant word from query must appear in text
    return qWords.some(w => tWords.some(tw => tw.includes(w) || w.includes(tw)));
}

async function fetchFlights() {
    const date = document.getElementById('date-picker')?.value || getToday();
    debugLog(`fetchFlights: type=${currentType} date=${date} authed=${isAuthenticated()}`);

    const data = await apiFetch(`/api/journey?type=${currentType}&date=${date}`, { silent: true });
    debugLog(`fetchFlights: response=${data ? 'OK' : 'null'} flights=${data?.flights?.length || 0}`);
    if (data && data.flights && data.flights.length > 0) {
        allFlights = data.flights;
        learnAirports(allFlights, currentType === 'arrival');
        cacheFlights(allFlights, currentType);
        populateAutocomplete();
        setDataReady();
        // Show schedule banner if in schedule mode
        if (data.data_mode === 'schedule') {
            let schedInfo = document.getElementById('schedule-mode-banner');
            if (!schedInfo) {
                schedInfo = document.createElement('div');
                schedInfo.id = 'schedule-mode-banner';
                schedInfo.style.cssText = 'padding:0.75rem 1rem;background:#fffbeb;border:1px solid #fde68a;border-radius:8px;color:#92400e;font-size:0.85rem;margin-bottom:1rem;text-align:center';
                const form = document.getElementById('journey-form');
                if (form) form.parentNode.insertBefore(schedInfo, form);
            }
            schedInfo.innerHTML = '&#128197; Showing typical schedule &mdash; live data is only available for today and tomorrow';
        } else {
            const schedInfo = document.getElementById('schedule-mode-banner');
            if (schedInfo) schedInfo.remove();
        }
        debugLog(`fetchFlights: READY with ${allFlights.length} flights`);
    } else if (allFlights.length > 0) {
        // Cache had flights but live fetch failed — keep cache, enable search
        setDataReady();
        debugLog('fetchFlights: live fetch empty, keeping cached data');
    } else {
        // No data at all — still enable button for direct flight number search
        setDataReady();
        debugLog('No flight data available');
    }
}

// =========================================================================
// STATUS HELPERS
// =========================================================================

function statusClass(status) {
    if (!status) return '';
    const s = status.toLowerCase();
    if (s.includes('cancelled')) return 'color:#ef4444';
    if (s.includes('dep') || s.includes('landed') || s.includes('at gate')) return 'color:#15803d';
    if (s.includes('gate closed') || s.includes('boarding')) return 'color:#f59e0b';
    if (s.includes('gate open')) return 'color:#3b82f6';
    return 'color:#475569';
}

// =========================================================================
// GPS + Location
// =========================================================================

const JOURNEY_KNOWN_LOCATIONS = {
    'central': [22.283, 114.175], 'tsim sha tsui': [22.298, 114.172],
    'mong kok': [22.319, 114.169], 'wan chai': [22.279, 114.175],
    'causeway bay': [22.280, 114.183], 'sha tin': [22.382, 114.188],
    'tung chung': [22.289, 113.942], 'tsuen wan': [22.372, 114.119],
    'tuen mun': [22.391, 113.977], 'kowloon tong': [22.337, 114.176],
    'admiralty': [22.279, 114.165], 'north point': [22.291, 114.200],
    'hung hom': [22.303, 114.182], 'tseung kwan o': [22.316, 114.257],
    'yuen long': [22.445, 114.035],
};

function isInHongKong(lat, lon) {
    // Rough bounding box for HK + nearby
    return lat > 22.1 && lat < 22.6 && lon > 113.8 && lon < 114.4;
}

function requestJourneyGPS() {
    const status = document.getElementById('journey-location-status');
    const btn = document.getElementById('gps-btn');
    if (!navigator.geolocation) { if (status) status.textContent = 'GPS not supported'; return; }
    if (btn) btn.textContent = 'Detecting...';
    navigator.geolocation.getCurrentPosition(
        (pos) => {
            journeyUserLat = pos.coords.latitude;
            journeyUserLon = pos.coords.longitude;
            if (!isInHongKong(journeyUserLat, journeyUserLon)) {
                if (status) status.textContent = 'Location outside Hong Kong \u2014 using Central';
                journeyUserLat = 22.283; journeyUserLon = 114.175;
                if (btn) { btn.textContent = 'Use GPS'; }
                return;
            }
            if (status) status.textContent = `GPS: ${journeyUserLat.toFixed(4)}, ${journeyUserLon.toFixed(4)}`;
            if (btn) { btn.textContent = 'GPS Active'; btn.style.color = '#4ade80'; btn.style.borderColor = 'rgba(34,197,94,0.5)'; }
            // Fetch transport + ground route after GPS resolves
            if (currentFlightData) {
                const isArr = currentFlightData.is_arrival || false;
                fetchLiveTransport(isArr);
                renderGroundRouteFromUserLocation(isArr);
            }
        },
        () => { if (status) status.textContent = 'GPS denied'; if (btn) btn.textContent = 'Use GPS'; },
        { enableHighAccuracy: true, timeout: 8000 }
    );
}

async function onJourneyLocationInput() {
    const input = document.getElementById('journey-location-input');
    if (!input || !input.value.trim()) return;
    const query = input.value.trim().toLowerCase();
    const status = document.getElementById('journey-location-status');
    let resolved = false;

    if (JOURNEY_KNOWN_LOCATIONS[query]) {
        [journeyUserLat, journeyUserLon] = JOURNEY_KNOWN_LOCATIONS[query];
        if (status) status.textContent = '';
        resolved = true;
    } else {
        if (status) status.textContent = 'Searching...';
        try {
            const resp = await fetch(`https://nominatim.openstreetmap.org/search?q=${encodeURIComponent(input.value.trim() + ', Hong Kong')}&format=json&limit=1`);
            const results = await resp.json();
            if (results.length > 0) {
                journeyUserLat = parseFloat(results[0].lat);
                journeyUserLon = parseFloat(results[0].lon);
                if (status) status.textContent = `Found: ${results[0].display_name.split(',')[0]}`;
                resolved = true;
            } else {
                if (status) status.textContent = 'Not found — try another name';
            }
        } catch {
            if (status) status.textContent = 'Geocoding failed';
        }
    }

    // Validate location is in Hong Kong
    if (resolved && !isInHongKong(journeyUserLat, journeyUserLon)) {
        if (status) status.textContent = 'Location outside Hong Kong \u2014 using Central';
        journeyUserLat = 22.283; journeyUserLon = 114.175;
    }

    // Fetch transport + update map after location is set
    if (resolved && currentFlightData) {
        const isArr = currentFlightData.is_arrival || false;
        fetchLiveTransport(isArr);
        // Fetch and render ground route on map, switch to ground mode
        renderGroundRouteFromUserLocation(isArr);
    }
}

async function renderGroundRouteFromUserLocation(isArrival) {
    if (localDemo) return;
    if (!journeyMap) return;
    // Clear existing ground route layers but keep flight route
    if (groundRouteLayer) { journeyMap.removeLayer(groundRouteLayer); groundRouteLayer = null; }
    // Remove old user/HKIA markers (keep flight route markers)
    const markersToRemove = journeyMarkers.filter(m => m._isGroundMarker);
    markersToRemove.forEach(m => journeyMap.removeLayer(m));
    journeyMarkers = journeyMarkers.filter(m => !m._isGroundMarker);

    const HKIA = [22.308, 113.918];
    const fromLat = isArrival ? HKIA[0] : journeyUserLat;
    const fromLon = isArrival ? HKIA[1] : journeyUserLon;
    const toLat = isArrival ? journeyUserLat : HKIA[0];
    const toLon = isArrival ? journeyUserLon : HKIA[1];

    try {
        const resp = await fetch(`https://router.project-osrm.org/route/v1/driving/${fromLon},${fromLat};${toLon},${toLat}?overview=full&geometries=geojson`);
        const data = await resp.json();
        if (data.routes?.[0]) {
            const route = data.routes[0];
            groundRouteLayer = L.geoJSON(route.geometry, {
                style: { color: '#3b82f6', weight: 4, opacity: 0.85, lineCap: 'round' }
            }).addTo(journeyMap);

            const coords = route.geometry.coordinates;
            const startIcon = L.divIcon({ html: '<div style="background:#22c55e;width:14px;height:14px;border-radius:50%;border:3px solid #fff;box-shadow:0 0 12px #22c55e"></div>', className: '', iconSize: [14,14], iconAnchor: [7,7] });
            const endIcon = L.divIcon({ html: '<div style="background:#3b82f6;width:14px;height:14px;border-radius:50%;border:3px solid #fff;box-shadow:0 0 12px #3b82f6"></div>', className: '', iconSize: [14,14], iconAnchor: [7,7] });

            const startLabel = isArrival ? 'HKIA' : 'Your Location';
            const endLabel = isArrival ? 'Your Destination' : 'HKIA';
            const m1 = L.marker([coords[0][1], coords[0][0]], { icon: startIcon }).addTo(journeyMap).bindPopup(startLabel);
            const m2 = L.marker([coords[coords.length-1][1], coords[coords.length-1][0]], { icon: endIcon }).addTo(journeyMap).bindPopup(endLabel);
            m1._isGroundMarker = true;
            m2._isGroundMarker = true;
            journeyMarkers.push(m1, m2);

            // Update map info card
            const infoCard = document.getElementById('map-info-card');
            if (infoCard) {
                const durationMin = Math.round(route.duration / 60);
                const distKm = (route.distance / 1000).toFixed(1);
                infoCard.innerHTML = `<div style="font-size:1.1rem;font-weight:800;color:#0f172a">${durationMin} min</div><div style="color:#475569;font-size:0.8rem">${distKm} km via road</div>`;
                infoCard.classList.remove('hidden');
            }

            // Switch to ground mode
            currentMapMode = 'ground';
            document.querySelectorAll('#map-toggle button').forEach(b => b.classList.toggle('active', b.dataset.mode === 'ground'));

            // Fit bounds to include both ground and flight routes
            const bounds = groundRouteLayer.getBounds();
            if (journeyMapLine) bounds.extend(journeyMapLine.getBounds());
            journeyMap.fitBounds(bounds, { padding: [40, 40], maxZoom: 14 });
        }
    } catch (e) {
        console.warn('OSRM ground route failed:', e);
    }
}

// =========================================================================
// MAP FUNCTIONS (kept from original)
// =========================================================================

function initJourneyMap() {
    if (localDemo || typeof L === 'undefined') {
        if (localDemo && currentFlightData) { setMapMode(currentMapMode); return; }
        document.getElementById('journey-map').innerHTML = '<div class="demo-route"><p>Route preview unavailable. Journey timing is shown alongside.</p></div>';
        return;
    }
    if (!journeyMap) {
        journeyMap = L.map('journey-map').setView([22.308, 113.918], 5);
        L.tileLayer('https://{s}.basemaps.cartocdn.com/dark_all/{z}/{x}/{y}{r}.png', {
            attribution: '&copy; CartoDB', maxZoom: 18,
        }).addTo(journeyMap);
    }
}

function clearMapLayers() {
    if (journeyMapLine) { journeyMap.removeLayer(journeyMapLine); journeyMapLine = null; }
    journeyMarkers.forEach(m => journeyMap.removeLayer(m));
    journeyMarkers = [];
    if (groundRouteLayer) { journeyMap.removeLayer(groundRouteLayer); groundRouteLayer = null; }
    otherPlanesLayer.forEach(m => journeyMap.removeLayer(m));
    otherPlanesLayer = [];
    const infoCard = document.getElementById('map-info-card');
    if (infoCard) infoCard.classList.add('hidden');
}

function renderGroundRoute(groundTransport) {
    if (!journeyMap || !groundTransport?.road_route?.geometry) return;
    const route = groundTransport.road_route;
    groundRouteLayer = L.geoJSON(route.geometry, {
        style: { color: '#3b82f6', weight: 4, opacity: 0.85, lineCap: 'round' }
    }).addTo(journeyMap);
    const coords = route.geometry.coordinates;
    const startCoord = coords[0];
    const endCoord = coords[coords.length - 1];
    const startIcon = L.divIcon({ html: '<div style="background:#22c55e;width:14px;height:14px;border-radius:50%;border:3px solid #fff;box-shadow:0 0 12px #22c55e"></div>', className: '', iconSize: [14, 14], iconAnchor: [7, 7] });
    const endIcon = L.divIcon({ html: '<div style="background:#3b82f6;width:14px;height:14px;border-radius:50%;border:3px solid #fff;box-shadow:0 0 12px #3b82f6"></div>', className: '', iconSize: [14, 14], iconAnchor: [7, 7] });
    journeyMarkers.push(
        L.marker([startCoord[1], startCoord[0]], { icon: startIcon }).addTo(journeyMap).bindPopup('Your Location'),
        L.marker([endCoord[1], endCoord[0]], { icon: endIcon }).addTo(journeyMap).bindPopup('HKIA Terminal')
    );
    const infoCard = document.getElementById('map-info-card');
    if (infoCard) {
        const rec = groundTransport.recommended;
        const recOpt = (groundTransport.options || []).find(o => o.mode === rec);
        infoCard.innerHTML = `<div style="font-size:1.3rem;font-weight:800;color:#0f172a">${route.duration_min} min</div><div style="color:#475569;font-size:0.85rem">${route.distance_km} km</div>${recOpt ? `<div style="color:#0369a1;font-size:0.85rem;margin-top:4px">${escHtml(recOpt.name)} (HKD ${recOpt.cost_hkd})</div>` : ''}`;
        infoCard.classList.remove('hidden');
    }
    journeyMap.fitBounds(groundRouteLayer.getBounds(), { padding: [50, 50], maxZoom: 14 });
}

function renderFlightRoute(flight) {
    if (!journeyMap) return;
    const originLat = flight.origin_lat || 22.308;
    const originLon = flight.origin_lon || 113.918;
    const destLat = flight.dest_lat || 22.308;
    const destLon = flight.dest_lon || 113.918;
    if (destLat && originLat) {
        journeyMapLine = L.polyline([[originLat, originLon], [destLat, destLon]], { color: '#3b82f6', weight: 3, opacity: 0.7, dashArray: '10, 10' }).addTo(journeyMap);
        const iconStart = L.divIcon({ html: '<div style="background:#22c55e;width:12px;height:12px;border-radius:50%;border:2px solid #fff;box-shadow:0 0 10px #22c55e"></div>', className: '', iconSize: [12, 12], iconAnchor: [6, 6] });
        const iconEnd = L.divIcon({ html: '<div style="background:#3b82f6;width:12px;height:12px;border-radius:50%;border:2px solid #fff;box-shadow:0 0 10px #3b82f6"></div>', className: '', iconSize: [12, 12], iconAnchor: [6, 6] });
        journeyMarkers.push(
            L.marker([originLat, originLon], { icon: iconStart }).addTo(journeyMap).bindPopup(flight.origin || 'HKG'),
            L.marker([destLat, destLon], { icon: iconEnd }).addTo(journeyMap).bindPopup(flight.destination || 'Destination')
        );
        journeyMap.fitBounds(journeyMapLine.getBounds(), { padding: [50, 50], maxZoom: 14 });
    }
}

async function loadOtherPlanes() {
    if (!journeyMap) return;
    otherPlanesLayer.forEach(m => journeyMap.removeLayer(m));
    otherPlanesLayer = [];
    const data = await apiFetch('/api/congestion', { silent: true });
    if (!data?.flights) return;
    data.flights.forEach(f => {
        if (!f.latitude || !f.longitude) return;
        const icon = L.divIcon({ html: `<div class="plane-icon plane-icon-small" style="transform:rotate(${f.heading || 0}deg)"></div>`, className: 'live-plane', iconSize: [16, 16], iconAnchor: [8, 8] });
        const m = L.marker([f.latitude, f.longitude], { icon, zIndexOffset: 500 }).addTo(journeyMap);
        m.bindPopup(`<strong style="color:#111827">${escHtml(f.callsign || 'Unknown')}</strong><br>From: ${escHtml(f.origin_iata || '?')}`);
        otherPlanesLayer.push(m);
    });
}

function setMapMode(mode) {
    currentMapMode = mode;
    document.querySelectorAll('#map-toggle button').forEach(b => b.classList.toggle('active', b.dataset.mode === mode));
    if (!currentFlightData) return;
    if (localDemo) {
        const f = currentFlightData.flight;
        const arrival = currentFlightData.is_arrival;
        const other = escHtml(f.dest_city || f.destination || f.origin || 'Other airport');
        const ground = arrival ? 'Hong Kong International Airport → Central' : 'Central → Hong Kong International Airport';
        const air = arrival ? `${other} → Hong Kong` : `Hong Kong → ${other}`;
        document.getElementById('journey-map').innerHTML = `<div class="demo-route"><strong>${mode === 'ground' ? ground : air}</strong><div class="route-track">● ━━━━━━━━━━━ ✈</div><p>${mode === 'ground' ? 'Synthetic ground route · 36 km · 40 min' : 'Illustrative flight connection · no live tracking'}</p><p>Scenario schematic. No map tiles or external routing requests.</p></div>`;
        return;
    }
    clearMapLayers();
    if (mode === 'ground') {
        // Re-render ground route from current user location
        const isArr = currentFlightData.is_arrival || false;
        renderGroundRouteFromUserLocation(isArr);
    } else {
        renderFlightRoute(currentFlightData.flight);
        loadOtherPlanes();
    }
}

// =========================================================================
// RENDER: Advice, Risk, Timeline, Prediction, Arrival Info
// =========================================================================

function renderAdviceBanner(advice, risk, events, isArrival) {
    const banner = document.getElementById('advice-banner');
    if (!banner) return;
    if (!risk) { banner.classList.add('hidden'); return; }
    banner.classList.remove('hidden');
    const level = risk.risk_level || 'LOW';
    const levelClass = level === 'HIGH' ? 'risk-high' : level === 'MEDIUM' ? 'risk-medium' : 'risk-low';
    const levelColor = level === 'HIGH' ? '#ef4444' : level === 'MEDIUM' ? '#f59e0b' : '#22c55e';

    // Build concise risk reason from actual factors (skip the generic "no significant" one)
    const factors = (risk.risk_factors || []).filter(f => f !== 'No significant risk factors detected');
    const weather = risk.weather || {};
    const weatherStr = weather.conditions && weather.conditions !== 'N/A'
        ? `${escHtml(weather.conditions)}${weather.wind_speed_knots > 0 ? `, ${weather.wind_speed_knots}kt wind` : ''}`
        : '';

    let adviceHtml = '';

    // Check if flight has already departed (date-aware, from backend)
    if (currentFlightData?.is_departed) {
        const status = currentFlightData?.flight?.status || '';
        const depMatch = status.match(/Dep\s+(\d{2}:\d{2})/);
        const depTime = depMatch ? depMatch[1] : (currentFlightData?.flight?.time || '');
        adviceHtml = `<div style="font-size:1.05rem;font-weight:600;color:#475569">This flight departed at ${escHtml(depTime)}</div>`;
        banner.className = 'advice-banner';
        banner.innerHTML = adviceHtml;
        return;
    }

    if (advice?.recommended_leave_time && !isArrival && !currentFlightData?.is_departed) {
        const groundTransport = currentFlightData?.ground_transport;
        let travelMin = 0;
        if (groundTransport?.road_route?.duration_minutes) {
            travelMin = Math.ceil(groundTransport.road_route.duration_minutes);
        }
        const leaveTime = advice.recommended_leave_time;
        const bd = advice.breakdown || {};

        // Build the time breakdown as real components
        const breakdownParts = [];
        if (bd.checkin) breakdownParts.push(`${bd.checkin} min check-in`);
        if (bd.security) breakdownParts.push(`${bd.security} min security`);
        if (bd.risk_buffer > 0) breakdownParts.push(`${bd.risk_buffer} min delay buffer`);
        if (travelMin > 0) breakdownParts.push(`${travelMin} min travel`);

        adviceHtml = `
            <div style="display:flex;gap:1.5rem;align-items:baseline;flex-wrap:wrap;margin-bottom:0.4rem">
                <div style="font-size:1.3rem;font-weight:800;color:#0f172a">Be at airport by ${leaveTime}</div>
                <span style="color:${levelColor};font-weight:600;font-size:0.9rem">${risk.delay_risk_pct}% delay risk</span>
            </div>`;
        if (breakdownParts.length > 0) {
            adviceHtml += `<div style="color:#475569;font-size:0.8rem">${breakdownParts.join(' + ')}</div>`;
        }
        // Weather / disruption context
        if (weatherStr || factors.length > 0) {
            const contextParts = [];
            if (weatherStr) contextParts.push(weatherStr);
            factors.forEach(f => contextParts.push(escHtml(f)));
            adviceHtml += `<div style="margin-top:0.4rem;color:#475569;font-size:0.8rem">${contextParts.join(' · ')}</div>`;
        }
    } else {
        adviceHtml = `<div style="font-size:1.05rem;font-weight:600;color:#0f172a">Delay Risk: <span style="color:${levelColor}">${risk.delay_risk_pct}% (${escHtml(level)})</span></div>`;
        if (weatherStr || factors.length > 0) {
            const contextParts = [];
            if (weatherStr) contextParts.push(weatherStr);
            factors.forEach(f => contextParts.push(escHtml(f)));
            adviceHtml += `<div style="margin-top:0.4rem;color:#475569;font-size:0.8rem">${contextParts.join(' · ')}</div>`;
        }
    }

    let eventsHtml = '';
    if (events && events.length > 0) {
        eventsHtml = `<div style="margin-top:0.75rem;display:flex;gap:0.5rem;flex-wrap:wrap">` + events.map(e => { const color = e.impact === 'high' ? '#ef4444' : e.impact === 'medium' ? '#f59e0b' : '#3b82f6'; return `<span class="event-badge" style="background:${color}22;color:${color};border:1px solid ${color}44">${escHtml(e.name)}</span>`; }).join('') + `</div>`;
    }
    banner.className = `advice-banner ${levelClass}`;
    banner.innerHTML = adviceHtml + eventsHtml;
}

function renderRiskPanel(riskData) {
    if (localDemo) { document.getElementById('risk-panel')?.classList.add('hidden'); return; }
    const panel = document.getElementById('risk-panel');
    if (!panel) return;
    if (!riskData) { panel.classList.add('hidden'); return; }
    panel.classList.remove('hidden');
    const pct = riskData.delay_risk_pct;
    const color = pct > 60 ? '#ef4444' : pct > 35 ? '#f59e0b' : '#22c55e';
    let factorsHtml = (riskData.risk_factors || []).map(f => `<li style="color:#475569;font-size:0.85rem;padding:2px 0">${escHtml(f)}</li>`).join('');
    panel.innerHTML = `
        <div style="margin-bottom:1.5rem">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:0.5rem">
                <span style="color:#334155;font-weight:600;font-size:0.9rem">Delay Risk</span>
                <span style="color:${color};font-weight:800;font-size:1.1rem">${pct}%</span>
            </div>
            <div class="risk-gauge"><div class="risk-gauge-fill" style="width:${pct}%;background:linear-gradient(90deg, #22c55e, #f59e0b ${Math.min(50, pct)}%, #ef4444)"></div></div>
        </div>
        <div style="margin-bottom:1.5rem">
            <div style="color:#334155;font-weight:600;font-size:0.9rem;margin-bottom:0.75rem">Delay Probability</div>
            <div style="position:relative;height:180px">
                <canvas id="delay-chart"></canvas>
            </div>
        </div>
        <div><div style="color:#334155;font-weight:600;font-size:0.9rem;margin-bottom:0.5rem">Risk Factors</div><ul style="list-style:none;padding:0;margin:0">${factorsHtml}</ul></div>
    `;
    const ctx = document.getElementById('delay-chart');
    if (ctx && riskData.delay_probabilities && typeof Chart !== 'undefined') {
        try { if (delayChart) delayChart.destroy(); } catch {}
        delayChart = null;
        const probs = riskData.delay_probabilities;
        delayChart = new Chart(ctx, {
            type: 'bar',
            data: { labels: ['Early', 'On Time', 'Minor', 'Significant', 'Severe'], datasets: [{ data: [probs.early, probs.on_time, probs.minor, probs.significant, probs.severe], backgroundColor: ['#22c55e', '#4ade80', '#fbbf24', '#fb923c', '#ef4444'], borderRadius: 4, barPercentage: 0.7 }] },
            options: { indexAxis: 'y', responsive: true, maintainAspectRatio: false, plugins: { legend: { display: false } }, scales: { x: { max: 1, ticks: { callback: v => (v * 100) + '%', color: '#64748b', font: { size: 11 } }, grid: { color: 'rgba(255,255,255,0.05)' } }, y: { ticks: { color: '#94a3b8', font: { size: 12, weight: '600' } }, grid: { display: false } } } }
        });
    }
}

function renderTimeline(timeline, container) {
    container.innerHTML = `<div class="timeline">` + timeline.map(node => {
        const dotClass = node.status === 'completed' ? 'dot-done' : node.status === 'current' ? 'dot-current' : 'dot-upcoming';
        const labelStyle = node.status === 'upcoming' ? 'color:#475569' : 'color:#1e293b';
        let detailHtml = '';
        if (node.detail) {
            if (typeof node.detail === 'string') detailHtml = `<div class="timeline-detail">${escHtml(node.detail)}</div>`;
            else if (typeof node.detail === 'object') detailHtml = '<div class="timeline-detail">' + formatTransportInline(node.detail) + '</div>';
        }
        return `<div class="timeline-node ${escHtml(node.status)}"><div class="timeline-dot ${dotClass}"></div><div class="timeline-content"><span class="timeline-time">${escHtml(node.time || '')}</span><span class="timeline-label" style="${labelStyle}">${escHtml(node.label)}</span>${detailHtml}</div></div>`;
    }).join('') + `</div>`;
}

function formatTransportInline(transport) {
    let parts = [];
    if (transport.mtr) {
        const down = transport.mtr.down?.[0];
        if (down) parts.push(`Airport Express → ${escHtml(down.dest)}: <span style="color:#1e293b">${down.minutes} min</span>`);
    }
    for (const [key, val] of Object.entries(transport)) {
        if (key.startsWith('bus_') && val) parts.push(`Bus ${escHtml(val.route)} → ${escHtml(val.destination || '')}`);
    }
    return parts.join('<br>') || 'Checking transport...';
}

const MINI_BUCKET_KEYS = ['early', 'on_time', 'minor', 'significant', 'severe'];
const MINI_BUCKET_COLORS = ['#4ade80', '#60a5fa', '#fbbf24', '#fb923c', '#f87171'];
const MINI_HEADLINES = ['Likely Early', 'Likely On Time', 'Minor Delay', 'Significant Delay', 'Severe Delay'];

function renderMiniPrediction(riskData) {
    if (localDemo && riskData) {
        const panel = document.getElementById('mini-prediction');
        panel.classList.remove('hidden');
        panel.innerHTML = `<h3>Scenario risk: ${riskData.delay_risk_pct}% · ${escHtml(riskData.risk_level)}</h3><p>Heuristic estimate from invented inputs. No trained delay model is loaded.</p><p><a href="flight.html?id=${encodeURIComponent(selectedFlightId || '')}">See scenario details →</a></p>`;
        return;
    }
    const el = document.getElementById('mini-prediction');
    if (!el || !riskData) {
        if (el) el.classList.add('hidden');
        // Show auth prompt if no prediction data and not authenticated
        const authPrompt = document.getElementById('auth-prompt');
        if (authPrompt && !isAuthenticated()) {
            authPrompt.className = 'auth-prompt-inline';
            authPrompt.innerHTML = 'Sign in to see AI delay predictions. <a onclick="showLoginOverlay()">Sign In</a>';
        }
        return;
    }
    el.classList.remove('hidden');
    const authPrompt = document.getElementById('auth-prompt');
    if (authPrompt) authPrompt.classList.add('hidden');
    const probs = riskData.delay_probabilities || {};
    const values = MINI_BUCKET_KEYS.map(k => probs[k] || 0);
    const maxIdx = values.indexOf(Math.max(...values));
    let headline = MINI_HEADLINES[maxIdx];
    if (riskData.delay_risk_pct > 40 && maxIdx <= 1) headline = 'Moderate Delay Expected';
    if (riskData.delay_risk_pct > 70 && maxIdx <= 2) headline = 'High Delay Risk';
    const color = MINI_BUCKET_COLORS[maxIdx];

    if (riskData.limited_data) {
        // Show dimmed prediction with disclaimer
        el.innerHTML = `
            <div style="display:flex;align-items:center;gap:0.75rem;margin-bottom:0.5rem">
                <span style="font-size:1rem;font-weight:700;color:#64748b">Estimated: ${escHtml(headline)}</span>
                <span style="font-size:0.8rem;color:#94a3b8">${escHtml(String(riskData.delay_risk_pct))}% risk (limited data)</span>
            </div>
            <div class="mini-gauge" style="opacity:0.5">${values.map((v, i) => `<div class="seg" style="flex:${Math.max(v, 0.02)};background:${MINI_BUCKET_COLORS[i]}"></div>`).join('')}</div>
            <div style="margin-top:0.3rem;color:#94a3b8;font-size:0.7rem">Based on limited signals \u2014 improves with live weather and route data</div>
        `;
        return;
    }

    el.innerHTML = `
        <div style="display:flex;align-items:center;gap:1rem;margin-bottom:0.5rem">
            <span style="font-size:1.1rem;font-weight:800;color:${color}">${escHtml(headline)}</span>
            <span style="font-size:0.85rem;color:#475569">${escHtml(String(riskData.delay_risk_pct))}% risk</span>
            <a href="flight.html?id=${encodeURIComponent(selectedFlightId || '')}" style="color:#0369a1;font-size:0.8rem;font-weight:600;text-decoration:none;margin-left:auto">Detailed breakdown \u2192</a>
        </div>
        <div class="mini-gauge">${values.map((v, i) => `<div class="seg" style="flex:${Math.max(v, 0.02)};background:${MINI_BUCKET_COLORS[i]}"></div>`).join('')}</div>
        <div style="margin-top:0.4rem;display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap">
            <span class="ai-badge" style="font-size:0.65rem">${localDemo ? 'Scenario estimate' : 'Heuristic estimate'}</span>
            <span style="color:#475569;font-size:0.7rem">synthetic-data modelling demonstration</span>
            <a href="flight.html?id=${encodeURIComponent(selectedFlightId || '')}" style="color:#0369a1;font-size:0.7rem;text-decoration:none">See scenario details \u2192</a>
        </div>
    `;
}

// =========================================================================
// AI/Spark Factor Summary (brings the 5 pillars into journey page)
// =========================================================================

async function renderFactorSummary(flightData) {
    const el = document.getElementById('factor-summary');
    if (!el) return;
    if (localDemo) {
        const other = flightData.flight.destination || flightData.flight.origin;
        const [summary, aircraft, carbon, demand] = await Promise.all([
            apiFetch('/api/summary'), apiFetch('/api/aircraft'),
            apiFetch(`/api/carbon/HKG-${encodeURIComponent(other)}`),
            apiFetch(`/api/demand/HKG-${encodeURIComponent(other)}`)]);
        const row = summary?.find(r => r.destination === other);
        const ac = aircraft?.A320;
        const values = [
            ['Weather input', row?.origin_weather?.temp != null ? `${row.origin_weather.temp}°C · ${row.origin_weather.wind} kt` : 'Unavailable'],
            ['Scenario risk', `${flightData.delay_risk.delay_risk_pct}% · ${flightData.delay_risk.risk_level}`],
            ['Demand input', demand ? `${Math.round(demand.load_factor * 100)}% load` : 'Unavailable'],
            ['Carbon input', carbon ? `${carbon.co2_equivalent_kg} kg CO₂e / seat` : 'Unavailable'],
            ['Congestion', 'No live observation'],
            ['Aircraft input', ac ? `${ac.name} · ${ac.avg_seats} seats` : 'Unavailable']];
        el.innerHTML = '<h3>Scenario inputs and estimates</h3><div class="scenario-factors">' + values.map(([label, value]) => `<div><span>${escHtml(label)}</span><strong>${escHtml(value)}</strong><small>Synthetic demonstration</small></div>`).join('') + '</div>';
        el.classList.remove('hidden');
        return;
    }

    const f = flightData.flight || {};
    const risk = flightData.delay_risk || {};
    const weather = risk.weather || {};
    const isArr = flightData.is_arrival;
    const dest = isArr ? (f.origin || '') : (f.destination || '');
    const route = isArr ? `${dest}-HKG` : `HKG-${dest}`;

    // Show what we have immediately
    let html = '<div style="margin-bottom:0.75rem"><span style="color:#334155;font-weight:700;font-size:0.9rem">What affects this flight?</span></div>';
    html += '<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:0.75rem">';

    // Weather — use API data or fetch HKO live
    let tempDisplay = weather.temperature_celsius !== 'N/A' && weather.temperature_celsius != null ? weather.temperature_celsius + '°C' : null;
    let windDisplay = weather.wind_speed_knots || 0;
    const windColor = windDisplay > 20 ? '#f87171' : '#4ade80';
    const weatherCardId = 'factor-weather-' + Date.now();
    html += `<div id="${weatherCardId}" style="padding:0.75rem;background:rgba(26,38,52,0.4);border-radius:10px;border:1px solid rgba(255,255,255,0.05)">
        <div style="color:#475569;font-size:0.6rem;text-transform:uppercase;letter-spacing:0.06em">Weather (HKG)</div>
        <div style="font-size:1.1rem;font-weight:800;color:${windColor}">${tempDisplay || '<span style="animation:livePulse 1.5s infinite">...</span>'}</div>
        <div style="color:#475569;font-size:0.75rem">Wind: ${windDisplay} kt</div>
    </div>`;
    // Fetch HKO weather in background if no data
    if (!tempDisplay && !localDemo) {
        fetch('https://data.weather.gov.hk/weatherAPI/opendata/weather.php?dataType=rhrread&lang=en')
            .then(r => r.json()).then(d => {
                const hko = (d?.temperature?.data || []).find(s => s.place === 'Hong Kong Observatory') || (d?.temperature?.data || [])[0];
                const card = document.getElementById(weatherCardId);
                if (card && hko) {
                    card.innerHTML = `<div style="color:#475569;font-size:0.6rem;text-transform:uppercase;letter-spacing:0.06em">Weather (HKG)</div><div style="font-size:1.1rem;font-weight:800;color:#15803d">${hko.value}°C</div><div style="color:#475569;font-size:0.75rem">HK Observatory live</div>`;
                }
            }).catch(() => {});
    }

    // Risk level
    const riskColor = risk.risk_level === 'HIGH' ? '#f87171' : risk.risk_level === 'MEDIUM' ? '#fb923c' : '#4ade80';
    html += `<div style="padding:0.75rem;background:rgba(26,38,52,0.4);border-radius:10px;border:1px solid rgba(255,255,255,0.05)">
        <div style="color:#475569;font-size:0.6rem;text-transform:uppercase;letter-spacing:0.06em">Delay Risk</div>
        <div style="font-size:1.1rem;font-weight:800;color:${riskColor}">${risk.delay_risk_pct || 0}%</div>
        <div style="color:#475569;font-size:0.75rem">${escHtml(risk.risk_level || 'N/A')}</div>
        <div style="margin-top:0.3rem"><span class="spark-badge" style="font-size:0.5rem;padding:0.1rem 0.3rem">AI model</span></div>
    </div>`;

    html += '</div>';

    // Risk factors as "why" section
    if (risk.risk_factors && risk.risk_factors.length > 0) {
        html += '<div style="margin-top:0.75rem"><div style="color:#475569;font-size:0.75rem;font-weight:600;margin-bottom:0.3rem">Why this prediction:</div>';
        html += risk.risk_factors.map(f => `<div style="color:#334155;font-size:0.8rem;padding:2px 0">• ${escHtml(f)}</div>`).join('');
        html += '</div>';
    }

    el.innerHTML = html;
    el.classList.remove('hidden');

    // Fetch additional data in background (demand + carbon + congestion + aircraft)
    if (route && route.includes('-')) {
        const [demand, carbon, congestion, aircraft] = await Promise.allSettled([
            apiFetch(`/api/demand/${encodeURIComponent(route)}`, { silent: true }),
            apiFetch(`/api/carbon/${encodeURIComponent(route)}`, { silent: true }),
            apiFetch('/api/congestion', { silent: true }),
            apiFetch('/api/aircraft', { silent: true }),
        ]);

        let extraCards = '';
        const demandData = demand.status === 'fulfilled' ? demand.value : null;
        if (demandData && demandData.demand_label) {
            const rawLf = demandData.current_load_factor || demandData.load_factor;
            const lf = rawLf ? Math.round(rawLf * 100) : null;
            const dColors = { FULL: '#f87171', BUSY: '#fb923c', NORMAL: '#4ade80', EMPTY: '#fbbf24' };
            const dColor = dColors[demandData.demand_label] || '#94a3b8';
            const isPlaceholder = demandData.placeholder === true;
            extraCards += `<div style="padding:0.75rem;background:rgba(26,38,52,0.4);border-radius:10px;border:1px solid rgba(255,255,255,0.05)">
                <div style="color:#475569;font-size:0.6rem;text-transform:uppercase;letter-spacing:0.06em">Demand</div>
                <div style="font-size:1.1rem;font-weight:800;color:${dColor}">${lf !== null ? lf + '%' : '--'}</div>
                <div style="color:#475569;font-size:0.75rem">${escHtml(demandData.demand_label)}</div>
                <div style="margin-top:0.3rem"><span class="spark-badge" style="font-size:0.5rem;padding:0.1rem 0.3rem">${isPlaceholder ? 'estimated' : 'demand model'}</span></div>
            </div>`;
        }

        const carbonData = carbon.status === 'fulfilled' ? carbon.value : null;
        if (carbonData && carbonData.co2_equivalent_kg) {
            extraCards += `<div style="padding:0.75rem;background:rgba(26,38,52,0.4);border-radius:10px;border:1px solid rgba(255,255,255,0.05)">
                <div style="color:#475569;font-size:0.6rem;text-transform:uppercase;letter-spacing:0.06em">Carbon</div>
                <div style="font-size:1.1rem;font-weight:800;color:#0f172a">${Math.round(carbonData.co2_equivalent_kg)} kg</div>
                <div style="color:#475569;font-size:0.75rem">CO2e/seat</div>
                <div style="margin-top:0.3rem"><span class="spark-badge" style="font-size:0.5rem;padding:0.1rem 0.3rem">carbon model</span></div>
            </div>`;
        } else {
            extraCards += `<div style="padding:0.75rem;background:rgba(26,38,52,0.4);border-radius:10px;border:1px solid rgba(255,255,255,0.05)">
                <div style="color:#475569;font-size:0.6rem;text-transform:uppercase;letter-spacing:0.06em">Carbon</div>
                <div style="font-size:1.1rem;font-weight:800;color:#94a3b8">No data</div>
                <div style="color:#475569;font-size:0.75rem">CO2 estimate unavailable</div>
            </div>`;
        }

        // Congestion card
        const congData = congestion.status === 'fulfilled' ? congestion.value : null;
        const aptTraffic = congData?.airports?.find(a => a.iata === 'HKG' || a.airport_iata === 'HKG');
        if (aptTraffic) {
            const congLabel = aptTraffic.congestion_label || 'N/A';
            const congColor = congLabel === 'HIGH' ? '#f87171' : congLabel === 'MEDIUM' ? '#fb923c' : '#4ade80';
            extraCards += `<div style="padding:0.75rem;background:rgba(26,38,52,0.4);border-radius:10px;border:1px solid rgba(255,255,255,0.05)">
                <div style="color:#475569;font-size:0.6rem;text-transform:uppercase;letter-spacing:0.06em">HKG Congestion</div>
                <div style="font-size:1.1rem;font-weight:800;color:${congColor}">${escHtml(congLabel)}</div>
                <div style="color:#475569;font-size:0.75rem">${aptTraffic.ratio ? aptTraffic.ratio + ' capacity' : ''}</div>
            </div>`;
        } else {
            extraCards += `<div style="padding:0.75rem;background:rgba(26,38,52,0.4);border-radius:10px;border:1px solid rgba(255,255,255,0.05)">
                <div style="color:#475569;font-size:0.6rem;text-transform:uppercase;letter-spacing:0.06em">HKG Congestion</div>
                <div style="font-size:1.1rem;font-weight:800;color:#94a3b8">No data</div>
                <div style="color:#475569;font-size:0.75rem">Congestion data unavailable</div>
            </div>`;
        }

        // Aircraft card
        const acData = aircraft.status === 'fulfilled' ? aircraft.value : null;
        const acType = f.aircraft_type || f.aircraft || '';
        const acInfo = acType && acData ? acData[acType] : null;
        if (acInfo) {
            extraCards += `<div style="padding:0.75rem;background:rgba(26,38,52,0.4);border-radius:10px;border:1px solid rgba(255,255,255,0.05)">
                <div style="color:#475569;font-size:0.6rem;text-transform:uppercase;letter-spacing:0.06em">Aircraft</div>
                <div style="font-size:1.1rem;font-weight:800;color:#0f172a">${escHtml(acInfo.name || acType)}</div>
                <div style="color:#475569;font-size:0.75rem">${acInfo.avg_seats ? acInfo.avg_seats + ' seats' : ''}${acInfo.mechanical_delay_rate_pct != null ? ' · ' + acInfo.mechanical_delay_rate_pct + '% mech delay' : ''}</div>
                <div style="margin-top:0.3rem"><span class="spark-badge" style="font-size:0.5rem;padding:0.1rem 0.3rem">fleet data</span></div>
            </div>`;
        } else {
            extraCards += `<div style="padding:0.75rem;background:rgba(26,38,52,0.4);border-radius:10px;border:1px solid rgba(255,255,255,0.05)">
                <div style="color:#475569;font-size:0.6rem;text-transform:uppercase;letter-spacing:0.06em">Aircraft</div>
                <div style="font-size:1.1rem;font-weight:800;color:#94a3b8">No data</div>
                <div style="color:#475569;font-size:0.75rem">${acType ? escHtml(acType) : 'Aircraft info unavailable'}</div>
            </div>`;
        }

        if (extraCards) {
            // Append to existing grid
            const grid = el.querySelector('div[style*="display:grid"]');
            if (grid) grid.insertAdjacentHTML('beforeend', extraCards);
        }
    }
}

function renderArrivalInfo(flight) {
    const el = document.getElementById('arrival-info');
    if (!el || !flight) { if (el) el.classList.add('hidden'); return; }
    el.classList.remove('hidden');
    const gate = flight.gate || '';
    const predictedGate = flight.predicted_gate || '';
    const baggage = flight.baggage || '';
    const hall = flight.hall || '';
    const terminal = flight.terminal || '';
    const stand = flight.stand || '';
    const baggageWait = flight.predicted_baggage_wait_minutes;
    // Customs estimate based on flight arrival time, not page load time
    const arrHour = parseInt((flight.time || '').split(':')[0]) || new Date().getHours();
    const isPeak = (arrHour >= 7 && arrHour <= 10) || (arrHour >= 17 && arrHour <= 20);
    // Factor in how many other flights arrive in the same hour
    const sameHourArrivals = allFlights.filter(f => {
        const h = parseInt((f.time || '').split(':')[0]);
        return Math.abs(h - arrHour) <= 1;
    }).length;
    let customsEst, customsColor;
    if (isPeak && sameHourArrivals > 15) {
        customsEst = '30-50 min'; customsColor = '#ef4444';
    } else if (isPeak || sameHourArrivals > 10) {
        customsEst = '20-35 min'; customsColor = '#fb923c';
    } else if (sameHourArrivals > 5) {
        customsEst = '10-20 min'; customsColor = '#f59e0b';
    } else {
        customsEst = '5-15 min'; customsColor = '#4ade80';
    }
    el.innerHTML = `
        <div style="padding:1.25rem;background:rgba(59,130,246,0.05);border:1px solid rgba(59,130,246,0.15);border-radius:12px">
            <div style="font-weight:700;color:#1e293b;margin-bottom:0.75rem;font-size:0.95rem">Arrival at HKIA</div>
            <div style="display:grid;grid-template-columns:repeat(auto-fit, minmax(120px, 1fr));gap:1rem">
                <div><div style="color:#475569;font-size:0.65rem;text-transform:uppercase;letter-spacing:0.06em">Gate</div><div style="font-size:1.15rem;font-weight:800;color:#0f172a">${escHtml(gate || predictedGate || 'Not provided')}${!gate && predictedGate ? ' <span class="ai-badge" style="font-size:0.5rem;padding:0.1rem 0.3rem">Estimate</span>' : ''}</div></div>
                <div><div style="color:#475569;font-size:0.65rem;text-transform:uppercase;letter-spacing:0.06em">Baggage</div><div style="font-size:1.15rem;font-weight:800;color:#0f172a">${baggage ? `Belt ${escHtml(baggage)}` : 'Not provided'}${hall ? ` <span style="color:#475569;font-size:0.75rem">Hall ${escHtml(hall)}</span>` : ''}</div></div>
                <div><div style="color:#475569;font-size:0.65rem;text-transform:uppercase;letter-spacing:0.06em">Baggage Wait</div><div style="font-size:1.15rem;font-weight:800;color:#a16207">${baggageWait ? `~${baggageWait}m` : 'Not modelled'}${baggageWait ? ' <span class="ai-badge" style="font-size:0.5rem;padding:0.1rem 0.3rem">Estimate</span>' : ''}</div></div>
                <div><div style="color:#475569;font-size:0.65rem;text-transform:uppercase;letter-spacing:0.06em">Customs</div><div style="font-size:1.15rem;font-weight:800;color:${customsColor}">${customsEst}</div></div>
            </div>
            ${terminal ? `<div style="margin-top:0.5rem;color:#475569;font-size:0.8rem">Terminal: ${escHtml(terminal)}${stand ? ` • Stand: ${escHtml(stand)}` : ''}</div>` : ''}
        </div>
    `;
}

// =========================================================================
// LIVE TRANSPORT (parallel fetch)
// =========================================================================

const MTR_LINES = { AEL: { name: 'Airport Express', stations: ['HOK', 'KOW', 'TSY', 'AIR', 'AWE'] } };
const CITYBUS_ROUTES = { A11: { company: 'CTB', name: 'A11 North Point → Airport', stop: '001249' }, A21: { company: 'CTB', name: 'A21 Hung Hom → Airport', stop: '003032' }, A29: { company: 'CTB', name: 'A29 Tseung Kwan O → Airport', stop: '001973' } };
const KMB_ROUTES = { A31: { name: 'A31 Tsuen Wan → Airport', stop: '708870108A511AF7' }, A33: { name: 'A33 Tuen Mun → Airport', stop: 'B83E58AB36E3EA62' } };

async function fetchMTRSchedule(line, station) { try { const r = await fetch(`https://rt.data.gov.hk/v1/transport/mtr/getSchedule.php?line=${line}&sta=${station}`); return await r.json(); } catch { return null; } }
async function fetchCitybusETA(route) { const i = CITYBUS_ROUTES[route]; if (!i) return []; try { const r = await fetch(`https://rt.data.gov.hk/v2/transport/citybus/eta/${i.company}/${i.stop}/${route}`); const d = await r.json(); return d?.data || []; } catch { return []; } }
async function fetchKMBETA(route) { const i = KMB_ROUTES[route]; if (!i) return []; try { const r = await fetch(`https://data.etabus.gov.hk/v1/transport/kmb/eta/${i.stop}/${route}/1`); const d = await r.json(); return d?.data || []; } catch { return []; } }

function formatEtaCountdown(etaStr) {
    if (!etaStr) return { time: '--', countdown: '' };
    try { const d = new Date(etaStr); return { time: d.toLocaleTimeString('en-HK', { hour: '2-digit', minute: '2-digit' }), countdown: `${Math.max(0, Math.round((d - Date.now()) / 60000))} min` }; } catch { return { time: '--', countdown: '' }; }
}

// =========================================================================
// MULTI-MODAL TRANSPORT ROUTING
// =========================================================================

// Complete MTR network — ALL stations with coords, nearest airport route, fare
// Transfer routes computed: cheapest path via TCL+S1 bus (HKD ~25) or AEL (HKD 65-115)
const MTR_STATIONS = {
    // === Airport Express (direct to airport) ===
    HOK: { name: 'Hong Kong', lat: 22.285, lon: 114.158, line: 'AEL', toAirport: 24, fare: 115 },
    KOW: { name: 'Kowloon', lat: 22.305, lon: 114.162, line: 'AEL', toAirport: 21, fare: 105 },
    TSY: { name: 'Tsing Yi', lat: 22.358, lon: 114.107, line: 'AEL', toAirport: 13, fare: 65 },
    // === Tung Chung Line (TCL to Tung Chung → S1 bus 5min to Airport) ===
    TUC: { name: 'Tung Chung', lat: 22.289, lon: 113.942, line: 'TCL', toAirport: 15, fare: 7.5, transfer: 'S1 bus to Airport (5 min, HKD 4)' },
    SUN: { name: 'Sunny Bay', lat: 22.332, lon: 114.029, line: 'TCL', toAirport: 10, fare: 65, transfer: 'Change to AEL at Sunny Bay' },
    NAC: { name: 'Nam Cheong', lat: 22.327, lon: 114.154, line: 'TCL', toAirport: 33, fare: 25, transfer: 'TCL to Tung Chung, S1 bus' },
    OLY: { name: 'Olympic', lat: 22.318, lon: 114.160, line: 'TCL', toAirport: 36, fare: 25, transfer: 'TCL to Tung Chung, S1 bus' },
    LAK: { name: 'Lai King', lat: 22.348, lon: 114.126, line: 'TCL', toAirport: 30, fare: 25, transfer: 'TCL to Tung Chung, S1 bus' },
    // === Island Line (ISL → Central → walk to HOK → AEL) ===
    CEN: { name: 'Central', lat: 22.282, lon: 114.159, line: 'ISL', toAirport: 28, fare: 115, transfer: 'Walk to Hong Kong Station, AEL to Airport' },
    ADM: { name: 'Admiralty', lat: 22.279, lon: 114.165, line: 'ISL', toAirport: 30, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    WAC: { name: 'Wan Chai', lat: 22.278, lon: 114.173, line: 'ISL', toAirport: 33, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    CAB: { name: 'Causeway Bay', lat: 22.280, lon: 114.184, line: 'ISL', toAirport: 36, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    TIH: { name: 'Tin Hau', lat: 22.282, lon: 114.192, line: 'ISL', toAirport: 38, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    FOH: { name: 'Fortress Hill', lat: 22.288, lon: 114.194, line: 'ISL', toAirport: 39, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    NOP: { name: 'North Point', lat: 22.291, lon: 114.200, line: 'ISL', toAirport: 40, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    QUB: { name: 'Quarry Bay', lat: 22.288, lon: 114.209, line: 'ISL', toAirport: 43, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    TAK: { name: 'Tai Koo', lat: 22.285, lon: 114.217, line: 'ISL', toAirport: 45, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    SWH: { name: 'Shau Kei Wan', lat: 22.279, lon: 114.229, line: 'ISL', toAirport: 50, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    HFC: { name: 'Heng Fa Chuen', lat: 22.276, lon: 114.240, line: 'ISL', toAirport: 52, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    CHW: { name: 'Chai Wan', lat: 22.265, lon: 114.237, line: 'ISL', toAirport: 55, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    SYP: { name: 'Sai Ying Pun', lat: 22.286, lon: 114.143, line: 'ISL', toAirport: 30, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    HKU: { name: 'HKU', lat: 22.284, lon: 114.135, line: 'ISL', toAirport: 32, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    KET: { name: 'Kennedy Town', lat: 22.281, lon: 114.129, line: 'ISL', toAirport: 34, fare: 115, transfer: 'ISL to Central, walk to Hong Kong Stn, AEL' },
    // === Tsuen Wan Line (TWL → Lai King → TCL → Tung Chung → S1) ===
    TST: { name: 'Tsim Sha Tsui', lat: 22.297, lon: 114.172, line: 'TWL', toAirport: 40, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    JOR: { name: 'Jordan', lat: 22.305, lon: 114.172, line: 'TWL', toAirport: 42, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    YMT: { name: 'Yau Ma Tei', lat: 22.313, lon: 114.171, line: 'TWL', toAirport: 43, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    MOK: { name: 'Mong Kok', lat: 22.319, lon: 114.170, line: 'TWL', toAirport: 44, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    PRE: { name: 'Prince Edward', lat: 22.325, lon: 114.168, line: 'TWL', toAirport: 45, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    SSP: { name: 'Sham Shui Po', lat: 22.331, lon: 114.163, line: 'TWL', toAirport: 42, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    CSW: { name: 'Cheung Sha Wan', lat: 22.336, lon: 114.156, line: 'TWL', toAirport: 40, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    LCK: { name: 'Lai Chi Kok', lat: 22.337, lon: 114.148, line: 'TWL', toAirport: 38, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    MEF: { name: 'Mei Foo', lat: 22.339, lon: 114.137, line: 'TWL', toAirport: 36, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    KWF: { name: 'Kwai Fong', lat: 22.357, lon: 114.128, line: 'TWL', toAirport: 33, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    KWH: { name: 'Kwai Hing', lat: 22.363, lon: 114.131, line: 'TWL', toAirport: 34, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    TWH: { name: 'Tai Wo Hau', lat: 22.371, lon: 114.125, line: 'TWL', toAirport: 40, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    TSW: { name: 'Tsuen Wan', lat: 22.374, lon: 114.118, line: 'TWL', toAirport: 42, fare: 25, transfer: 'TWL to Lai King, TCL to Tung Chung, S1 bus' },
    // === Kwun Tong Line (KTL → interchange → Airport) ===
    WHA: { name: 'Whampoa', lat: 22.305, lon: 114.190, line: 'KTL', toAirport: 50, fare: 25, transfer: 'KTL to Yau Ma Tei, TWL to Lai King, TCL, S1' },
    HOM: { name: 'Ho Man Tin', lat: 22.309, lon: 114.183, line: 'KTL', toAirport: 48, fare: 25, transfer: 'KTL to Yau Ma Tei, TWL to Lai King, TCL, S1' },
    DIH: { name: 'Diamond Hill', lat: 22.340, lon: 114.201, line: 'KTL', toAirport: 50, fare: 25, transfer: 'KTL to Yau Ma Tei, TWL to Lai King, TCL, S1' },
    WTS: { name: 'Wong Tai Sin', lat: 22.342, lon: 114.194, line: 'KTL', toAirport: 52, fare: 25, transfer: 'KTL to Yau Ma Tei, TWL to Lai King, TCL, S1' },
    CHH: { name: 'Choi Hung', lat: 22.335, lon: 114.209, line: 'KTL', toAirport: 53, fare: 25, transfer: 'KTL to Yau Ma Tei, TWL to Lai King, TCL, S1' },
    KOB: { name: 'Kowloon Bay', lat: 22.324, lon: 114.214, line: 'KTL', toAirport: 55, fare: 25, transfer: 'KTL to Yau Ma Tei, TWL to Lai King, TCL, S1' },
    NTK: { name: 'Ngau Tau Kok', lat: 22.316, lon: 114.219, line: 'KTL', toAirport: 56, fare: 25, transfer: 'KTL to Yau Ma Tei, TWL to Lai King, TCL, S1' },
    KWT: { name: 'Kwun Tong', lat: 22.312, lon: 114.226, line: 'KTL', toAirport: 58, fare: 25, transfer: 'KTL to Yau Ma Tei, TWL to Lai King, TCL, S1' },
    LAT: { name: 'Lam Tin', lat: 22.307, lon: 114.233, line: 'KTL', toAirport: 60, fare: 25, transfer: 'KTL to Yau Ma Tei, TWL to Lai King, TCL, S1' },
    TIK: { name: 'Tiu Keng Leng', lat: 22.304, lon: 114.253, line: 'KTL', toAirport: 62, fare: 25, transfer: 'KTL to Yau Ma Tei, TWL to Lai King, TCL, S1' },
    // === East Rail Line (EAL → Admiralty/Hung Hom → connections) ===
    ADM2:{ name: 'Admiralty', lat: 22.279, lon: 114.165, line: 'EAL', toAirport: 30, fare: 115, transfer: 'Walk to Hong Kong Station, AEL to Airport' },
    EXC: { name: 'Exhibition Centre', lat: 22.282, lon: 114.175, line: 'EAL', toAirport: 32, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    HUH: { name: 'Hung Hom', lat: 22.303, lon: 114.182, line: 'EAL', toAirport: 38, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    MKK: { name: 'Mong Kok East', lat: 22.322, lon: 114.173, line: 'EAL', toAirport: 42, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    KOT: { name: 'Kowloon Tong', lat: 22.337, lon: 114.176, line: 'EAL', toAirport: 45, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    TAW: { name: 'Tai Wai', lat: 22.373, lon: 114.179, line: 'EAL', toAirport: 50, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    SHT: { name: 'Sha Tin', lat: 22.383, lon: 114.188, line: 'EAL', toAirport: 53, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    FOT: { name: 'Fo Tan', lat: 22.395, lon: 114.198, line: 'EAL', toAirport: 55, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    UNI: { name: 'University', lat: 22.413, lon: 114.210, line: 'EAL', toAirport: 58, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    TAP: { name: 'Tai Po Market', lat: 22.445, lon: 114.170, line: 'EAL', toAirport: 60, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    TWO: { name: 'Tai Wo', lat: 22.451, lon: 114.161, line: 'EAL', toAirport: 62, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    FAN: { name: 'Fanling', lat: 22.492, lon: 114.139, line: 'EAL', toAirport: 65, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    SHS: { name: 'Sheung Shui', lat: 22.501, lon: 114.128, line: 'EAL', toAirport: 68, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    LOW: { name: 'Lo Wu', lat: 22.528, lon: 114.113, line: 'EAL', toAirport: 75, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    LMC: { name: 'Lok Ma Chau', lat: 22.515, lon: 114.078, line: 'EAL', toAirport: 75, fare: 115, transfer: 'EAL to Admiralty, walk to Hong Kong Stn, AEL' },
    // === Tseung Kwan O Line (TKL → North Point → Central → AEL) ===
    TKO: { name: 'Tseung Kwan O', lat: 22.317, lon: 114.260, line: 'TKL', toAirport: 55, fare: 115, transfer: 'TKL to North Point, ISL to Central, walk to Hong Kong Stn, AEL' },
    HAH: { name: 'Hang Hau', lat: 22.316, lon: 114.264, line: 'TKL', toAirport: 57, fare: 115, transfer: 'TKL to North Point, ISL to Central, AEL' },
    POA: { name: 'Po Lam', lat: 22.323, lon: 114.258, line: 'TKL', toAirport: 60, fare: 115, transfer: 'TKL to North Point, ISL to Central, AEL' },
    LHP: { name: 'LOHAS Park', lat: 22.296, lon: 114.271, line: 'TKL', toAirport: 62, fare: 115, transfer: 'TKL to North Point, ISL to Central, AEL' },
    YAT: { name: 'Yau Tong', lat: 22.298, lon: 114.237, line: 'TKL', toAirport: 52, fare: 115, transfer: 'TKL to North Point, ISL to Central, AEL' },
    // === Tuen Ma Line (TML → Nam Cheong → TCL → Tung Chung → S1) ===
    TUM: { name: 'Tuen Mun', lat: 22.395, lon: 113.973, line: 'TML', toAirport: 55, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    SIH: { name: 'Siu Hong', lat: 22.383, lon: 113.983, line: 'TML', toAirport: 53, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    TIS: { name: 'Tin Shui Wai', lat: 22.448, lon: 114.005, line: 'TML', toAirport: 48, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    LOP: { name: 'Long Ping', lat: 22.448, lon: 114.026, line: 'TML', toAirport: 50, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    YUL: { name: 'Yuen Long', lat: 22.446, lon: 114.035, line: 'TML', toAirport: 50, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    KSR: { name: 'Kam Sheung Road', lat: 22.435, lon: 114.064, line: 'TML', toAirport: 48, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    TWW: { name: 'Tsuen Wan West', lat: 22.369, lon: 114.110, line: 'TML', toAirport: 42, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    MEF2:{ name: 'Mei Foo', lat: 22.339, lon: 114.137, line: 'TML', toAirport: 38, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    AUS: { name: 'Austin', lat: 22.304, lon: 114.166, line: 'TML', toAirport: 36, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    ETS: { name: 'East Tsim Sha Tsui', lat: 22.295, lon: 114.175, line: 'TML', toAirport: 38, fare: 105, transfer: 'Walk to Kowloon Stn, AEL to Airport' },
    HOM2:{ name: 'Ho Man Tin', lat: 22.310, lon: 114.183, line: 'TML', toAirport: 45, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    SUW: { name: 'Sung Wong Toi', lat: 22.326, lon: 114.191, line: 'TML', toAirport: 46, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    TKW: { name: 'To Kwa Wan', lat: 22.317, lon: 114.187, line: 'TML', toAirport: 47, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    DIH2:{ name: 'Diamond Hill', lat: 22.340, lon: 114.201, line: 'TML', toAirport: 48, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    HIK: { name: 'Hin Keng', lat: 22.365, lon: 114.171, line: 'TML', toAirport: 50, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    CIO: { name: 'City One', lat: 22.383, lon: 114.195, line: 'TML', toAirport: 55, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    SHM: { name: 'Shek Mun', lat: 22.388, lon: 114.209, line: 'TML', toAirport: 56, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    TSH: { name: 'Tai Shui Hang', lat: 22.408, lon: 114.223, line: 'TML', toAirport: 58, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    HEO: { name: 'Heng On', lat: 22.418, lon: 114.226, line: 'TML', toAirport: 60, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    MOS: { name: 'Ma On Shan', lat: 22.425, lon: 114.232, line: 'TML', toAirport: 62, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    WKS: { name: 'Wu Kai Sha', lat: 22.429, lon: 114.244, line: 'TML', toAirport: 65, fare: 25, transfer: 'TML to Nam Cheong, TCL to Tung Chung, S1 bus' },
    // === South Island Line (SIL → Admiralty → walk to Hong Kong Stn → AEL) ===
    OCP: { name: 'Ocean Park', lat: 22.249, lon: 114.175, line: 'SIL', toAirport: 38, fare: 115, transfer: 'SIL to Admiralty, walk to Hong Kong Stn, AEL' },
    WCH: { name: 'Wong Chuk Hang', lat: 22.248, lon: 114.168, line: 'SIL', toAirport: 40, fare: 115, transfer: 'SIL to Admiralty, walk to Hong Kong Stn, AEL' },
    LET: { name: 'Lei Tung', lat: 22.242, lon: 114.156, line: 'SIL', toAirport: 42, fare: 115, transfer: 'SIL to Admiralty, walk to Hong Kong Stn, AEL' },
    SOH: { name: 'South Horizons', lat: 22.243, lon: 114.149, line: 'SIL', toAirport: 44, fare: 115, transfer: 'SIL to Admiralty, walk to Hong Kong Stn, AEL' },
};

function haversineKm(lat1, lon1, lat2, lon2) {
    const R = 6371;
    const dLat = (lat2 - lat1) * Math.PI / 180;
    const dLon = (lon2 - lon1) * Math.PI / 180;
    const a = Math.sin(dLat/2)**2 + Math.cos(lat1*Math.PI/180) * Math.cos(lat2*Math.PI/180) * Math.sin(dLon/2)**2;
    return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1-a));
}

function computeRouteOptions(userLat, userLon, isArrival) {
    // Find nearest MTR stations and compute multi-modal routes
    const options = [];

    // Score each station by proximity
    const stationDistances = Object.entries(MTR_STATIONS).map(([code, s]) => ({
        code, ...s, distKm: haversineKm(userLat, userLon, s.lat, s.lon),
        walkMin: Math.round(haversineKm(userLat, userLon, s.lat, s.lon) / 0.08), // ~5km/h walking
    })).sort((a, b) => a.distKm - b.distKm);

    // Best AEL station
    const bestAEL = stationDistances.find(s => s.line === 'AEL');
    if (bestAEL && bestAEL.distKm < 3) {
        options.push({
            mode: 'AEL',
            icon: 'train',
            name: `Airport Express from ${bestAEL.name}`,
            segments: [
                bestAEL.distKm < 0.8
                    ? { type: 'walk', desc: `Walk to ${bestAEL.name} Station`, time: bestAEL.walkMin }
                    : { type: 'taxi', desc: `Taxi/bus to ${bestAEL.name} Station`, time: Math.round(bestAEL.distKm * 3) },
                { type: 'train', desc: `AEL ${bestAEL.name} → Airport`, time: bestAEL.toAirport }
            ],
            totalMin: (bestAEL.distKm < 0.8 ? bestAEL.walkMin : Math.round(bestAEL.distKm * 3)) + bestAEL.toAirport,
            fare: bestAEL.fare,
            recommended: true,
        });
    }

    // Nearest station (any line) with transfer
    const nearest = stationDistances[0];
    if (nearest && nearest.code !== bestAEL?.code) {
        const getToStation = nearest.distKm < 0.8
            ? { type: 'walk', desc: `Walk to ${nearest.name} Station`, time: nearest.walkMin }
            : { type: 'taxi', desc: `To ${nearest.name} Station`, time: Math.round(nearest.distKm * 3) };
        options.push({
            mode: 'MTR+',
            icon: 'train',
            name: `${nearest.name} Station → Airport`,
            segments: [
                getToStation,
                { type: 'train', desc: nearest.transfer || `${nearest.line} to Airport`, time: nearest.toAirport }
            ],
            totalMin: getToStation.time + nearest.toAirport,
            fare: nearest.fare,
        });
    }

    // Best bus (find nearest bus route origin)
    const busStops = {
        A11: { lat: 22.291, lon: 114.200, name: 'North Point', fare: 40, time: 65 },
        A21: { lat: 22.303, lon: 114.182, name: 'Hung Hom', fare: 33, time: 60 },
        A29: { lat: 22.316, lon: 114.257, name: 'Tseung Kwan O', fare: 42, time: 75 },
        A31: { lat: 22.374, lon: 114.118, name: 'Tsuen Wan', fare: 18, time: 50 },
        A33: { lat: 22.395, lon: 113.973, name: 'Tuen Mun', fare: 27, time: 70 },
    };
    const nearestBus = Object.entries(busStops)
        .map(([route, s]) => ({ route, ...s, dist: haversineKm(userLat, userLon, s.lat, s.lon) }))
        .sort((a, b) => a.dist - b.dist)[0];
    if (nearestBus && nearestBus.dist < 5) {
        options.push({
            mode: 'bus',
            icon: 'bus',
            name: `Bus ${nearestBus.route} from ${nearestBus.name}`,
            segments: [
                nearestBus.dist < 0.5
                    ? { type: 'walk', desc: `Walk to ${nearestBus.route} stop`, time: Math.round(nearestBus.dist / 0.08) }
                    : { type: 'walk', desc: `To ${nearestBus.route} stop area`, time: Math.round(nearestBus.dist * 3) },
                { type: 'bus', desc: `${nearestBus.route} → Airport`, time: nearestBus.time }
            ],
            totalMin: (nearestBus.dist < 0.5 ? Math.round(nearestBus.dist / 0.08) : Math.round(nearestBus.dist * 3)) + nearestBus.time,
            fare: nearestBus.fare,
            busRoute: nearestBus.route,
        });
    }

    // Taxi (always available)
    const taxiDist = haversineKm(userLat, userLon, 22.308, 113.918);
    const taxiFare = Math.round(27 + taxiDist * 8 + 6); // HK taxi meter approximation
    options.push({
        mode: 'taxi',
        icon: 'taxi',
        name: 'Taxi direct to Airport',
        segments: [{ type: 'taxi', desc: `Taxi via Lantau Link (~${taxiDist.toFixed(0)}km)`, time: Math.round(taxiDist * 1.5) }],
        totalMin: Math.round(taxiDist * 1.5),
        fare: taxiFare,
    });

    // Google Maps link — use place names for better geocoding
    const userCoords = `${userLat},${userLon}`;
    const hkia = 'Hong+Kong+International+Airport';
    const gmapsFrom = isArrival ? hkia : userCoords;
    const gmapsDest = isArrival ? userCoords : hkia;
    options.push({
        mode: 'gmaps',
        icon: 'link',
        name: 'Open in Google Maps',
        gmapsUrl: `https://www.google.com/maps/dir/${gmapsFrom}/${gmapsDest}`,
        totalMin: 0,
        fare: 0,
    });

    return options.sort((a, b) => (a.totalMin || 999) - (b.totalMin || 999));
}

async function fetchLiveTransport(isArrival) {
    if (localDemo) {
        const options = currentFlightData?.ground_transport?.options || [];
        document.getElementById('transport-container').innerHTML = '<h3>Illustrative ground transport</h3>' + options.map(o => `<p class="demo-option"><strong>${escHtml(o.name)}</strong> · ${o.duration_min} min · HKD ${o.cost_hkd}<br><small>Scenario estimate. Check current fares and schedules before travelling.</small></p>`).join('');
        return;
    }
    const container = document.getElementById('transport-container');
    if (!container) return;
    const dirLabel = isArrival ? 'from HKIA' : 'to HKIA';
    container.innerHTML = `<h3 style="color:#1e293b;margin-bottom:1rem;font-size:1.1rem;font-weight:700">Routes ${dirLabel} <span style="color:#475569;font-size:0.8rem;animation:livePulse 1.5s ease-in-out infinite">Computing...</span></h3>`;

    // Compute multi-modal route options based on user location
    const options = computeRouteOptions(journeyUserLat, journeyUserLon, isArrival);

    // Fetch live ETAs for relevant routes in parallel
    const etaPromises = [];
    const etaKeys = [];
    for (const opt of options) {
        if (opt.mode === 'AEL') {
            etaPromises.push(fetchMTRSchedule('AEL', isArrival ? 'AIR' : 'HOK'));
            etaKeys.push({ mode: 'AEL', idx: options.indexOf(opt) });
        } else if (opt.busRoute) {
            const route = opt.busRoute;
            if (CITYBUS_ROUTES[route]) etaPromises.push(fetchCitybusETA(route));
            else if (KMB_ROUTES[route]) etaPromises.push(fetchKMBETA(route));
            else etaPromises.push(Promise.resolve([]));
            etaKeys.push({ mode: 'bus', route, idx: options.indexOf(opt) });
        }
    }
    const etaResults = await Promise.allSettled(etaPromises);

    // Build live ETA lookup
    const liveETAs = {};
    etaKeys.forEach((key, i) => {
        const result = etaResults[i];
        if (result.status !== 'fulfilled') return;
        if (key.mode === 'AEL') {
            const d = result.value;
            const station = isArrival ? 'AEL-AIR' : 'AEL-HOK';
            const trains = d?.data?.[station];
            const dir = isArrival ? trains?.DOWN : trains?.UP;
            if (dir?.length) liveETAs.AEL = { ttnt: dir[0].ttnt, isDelay: d.isdelay === 'Y' };
        } else if (key.mode === 'bus') {
            const etas = result.value || [];
            if (etas.length) liveETAs[key.route] = formatEtaCountdown(etas[0].eta);
        }
    });

    // Render
    const ICONS = {
        train: '<svg width="20" height="20" viewBox="0 0 24 24" fill="#60a5fa" stroke="none"><path d="M12 2c-4 0-8 .5-8 4v9.5C4 17.43 5.57 19 7.5 19L6 20.5v.5h2.23l2-2H14l2 2h2v-.5L16.5 19c1.93 0 3.5-1.57 3.5-3.5V6c0-3.5-3.58-4-8-4zM7.5 17c-.83 0-1.5-.67-1.5-1.5S6.67 14 7.5 14s1.5.67 1.5 1.5S8.33 17 7.5 17zm3.5-6H6V8h5v3zm2 0V8h5v3h-5zm3.5 6c-.83 0-1.5-.67-1.5-1.5s.67-1.5 1.5-1.5 1.5.67 1.5 1.5-.67 1.5-1.5 1.5z"/></svg>',
        bus: '<svg width="20" height="20" viewBox="0 0 24 24" fill="#4ade80" stroke="none"><path d="M4 16c0 .88.39 1.67 1 2.22V20c0 .55.45 1 1 1h1c.55 0 1-.45 1-1v-1h8v1c0 .55.45 1 1 1h1c.55 0 1-.45 1-1v-1.78c.61-.55 1-1.34 1-2.22V6c0-3.5-3.58-4-8-4s-8 .5-8 4v10zm3.5 1c-.83 0-1.5-.67-1.5-1.5S6.67 14 7.5 14s1.5.67 1.5 1.5S8.33 17 7.5 17zm9 0c-.83 0-1.5-.67-1.5-1.5s.67-1.5 1.5-1.5 1.5.67 1.5 1.5-.67 1.5-1.5 1.5zm1.5-6H6V6h12v5z"/></svg>',
        taxi: '<svg width="20" height="20" viewBox="0 0 24 24" fill="#fbbf24" stroke="none"><path d="M18.92 6.01C18.72 5.42 18.16 5 17.5 5h-3l-1.5-3h-2L9.5 5h-3c-.66 0-1.22.42-1.42 1.01L3 12v8c0 .55.45 1 1 1h1c.55 0 1-.45 1-1v-1h12v1c0 .55.45 1 1 1h1c.55 0 1-.45 1-1v-8l-2.08-5.99zM6.5 16c-.83 0-1.5-.67-1.5-1.5S5.67 13 6.5 13s1.5.67 1.5 1.5S7.33 16 6.5 16zm11 0c-.83 0-1.5-.67-1.5-1.5s.67-1.5 1.5-1.5 1.5.67 1.5 1.5-.67 1.5-1.5 1.5zM5 11l1.5-4.5h11L19 11H5z"/></svg>',
        link: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#60a5fa" stroke-width="2"><path d="M18 13v6a2 2 0 01-2 2H5a2 2 0 01-2-2V8a2 2 0 012-2h6M15 3h6v6M10 14L21 3"/></svg>',
    };
    const ICON_BG = { train: 'rgba(96,165,250,0.1)', bus: 'rgba(74,222,128,0.1)', taxi: 'rgba(251,191,36,0.1)', link: 'rgba(96,165,250,0.1)' };

    let html = `<h3 style="color:#1e293b;margin-bottom:1rem;font-size:1.1rem;font-weight:700">Routes ${dirLabel} <span class="live-dot" style="margin-left:6px"></span></h3><div style="display:grid;gap:0.75rem">`;

    for (const opt of options) {
        if (opt.mode === 'gmaps') {
            html += `<a href="${opt.gmapsUrl}" target="_blank" rel="noopener" class="transport-option" style="text-decoration:none">
                <div style="flex-shrink:0;width:40px;height:40px;display:flex;align-items:center;justify-content:center;background:${ICON_BG.link};border-radius:10px">${ICONS.link}</div>
                <div style="flex:1"><strong style="color:#0369a1;font-size:0.95rem">Open in Google Maps</strong><div style="color:#475569;font-size:0.8rem">Full multi-modal routing with walking directions</div></div>
                <div style="color:#0369a1;font-size:1.2rem">&rarr;</div>
            </a>`;
            continue;
        }

        const icon = ICONS[opt.icon] || ICONS.train;
        const iconBg = ICON_BG[opt.icon] || ICON_BG.train;
        const isFirst = options.indexOf(opt) === 0;

        // Live ETA badge
        let etaBadge = '';
        if (opt.mode === 'AEL' && liveETAs.AEL) {
            etaBadge = liveETAs.AEL.isDelay
                ? '<span class="badge badge-red" style="font-size:0.6rem">Delayed</span>'
                : `<span class="countdown" style="color:#0369a1;font-size:0.85rem">Next: ${liveETAs.AEL.ttnt}m</span>`;
        } else if (opt.busRoute && liveETAs[opt.busRoute]) {
            const eta = liveETAs[opt.busRoute];
            etaBadge = eta.countdown ? `<span class="countdown" style="color:#15803d;font-size:0.85rem">${eta.countdown}</span>` : '';
        }

        // Segment details
        const segHtml = opt.segments.map(s => {
            const segIcon = s.type === 'walk' ? '&#128694;' : s.type === 'train' ? '&#128646;' : s.type === 'bus' ? '&#128652;' : '&#128663;';
            return `<span style="color:#475569;font-size:0.75rem">${segIcon} ${escHtml(s.desc)} (${s.time}m)</span>`;
        }).join('<span style="color:#475569;margin:0 4px">&rarr;</span>');

        html += `<div class="transport-option${isFirst ? ' recommended' : ''}">
            <div style="flex-shrink:0;width:40px;height:40px;display:flex;align-items:center;justify-content:center;background:${iconBg};border-radius:10px">${icon}</div>
            <div style="flex:1;min-width:0">
                <div style="display:flex;align-items:center;gap:0.5rem;flex-wrap:wrap">
                    <strong style="color:#0f172a;font-size:0.95rem">${escHtml(opt.name)}</strong>
                    ${isFirst ? '<span class="event-badge" style="background:#3b82f622;color:#0369a1;border:1px solid #3b82f644;font-size:0.6rem">Fastest</span>' : ''}
                    ${etaBadge}
                </div>
                <div style="margin-top:4px;display:flex;flex-wrap:wrap;align-items:center;gap:2px">${segHtml}</div>
            </div>
            <div style="text-align:right;flex-shrink:0">
                <div style="color:#0f172a;font-weight:800;font-size:1rem">${opt.totalMin}m</div>
                <div style="color:#475569;font-size:0.8rem">~HKD ${opt.fare}</div>
            </div>
        </div>`;
    }

    html += '</div>';
    container.innerHTML = html;

    // Update map with ground route
    if (journeyMap && currentFlightData) {
        clearMapLayers();
        const isArr = currentFlightData.is_arrival;
        if (!isArr) {
            renderGroundRouteFromUserLocation(isArr);
        } else if (currentFlightData.flight) {
            renderFlightRoute(currentFlightData.flight);
        }
    }
}

// =========================================================================
// TRAVEL TIPS (wake-up, gate walk time, packing weather, immigration queue)
// =========================================================================

// Gate-to-security walk times at HKIA (minutes, approximate)
const GATE_WALK_TIMES = {
    // T1 gates: numbered 1-80 roughly
    // Near gates (1-15): close to security
    // Mid gates (16-40): moderate walk
    // Far gates (41-80): long walk, possibly train
    default: 10,
};
function estimateGateWalkTime(gate) {
    if (!gate) return null;
    const num = parseInt(gate.toString().replace(/\D/g, ''));
    if (isNaN(num)) return 10;
    if (num <= 15) return 5;
    if (num <= 35) return 10;
    if (num <= 50) return 15;
    return 20; // Far gates (500+ series use APM train)
}

async function renderTravelTips(flightData) {
    if (localDemo) return;
    const el = document.getElementById('travel-tips');
    if (!el) return;

    const f = flightData.flight || {};
    const isArr = flightData.is_arrival;
    const risk = flightData.delay_risk || {};
    const advice = flightData.departure_advice || {};
    const dest = isArr ? (f.origin || '') : (f.destination || '');
    const gate = f.gate || f.predicted_gate || '';
    const flightTime = f.time || '';

    // If flight has departed, show summary instead of forward-looking tips
    if (currentFlightData?.is_departed) {
        el.classList.remove('hidden');
        const actualDep = (f.status || '').match(/Dep\s+(\d{2}:\d{2})/);
        const depTime = actualDep ? actualDep[1] : flightTime;
        const delayMin = actualDep && flightTime ? (() => {
            const [sh, sm] = flightTime.split(':').map(Number);
            const [ah, am] = depTime.split(':').map(Number);
            return (ah * 60 + am) - (sh * 60 + sm);
        })() : 0;
        const delayText = delayMin > 5 ? `Departed ${delayMin} min late` : delayMin < -5 ? `Departed ${Math.abs(delayMin)} min early` : 'Departed on time';

        el.innerHTML = `<div style="display:grid;gap:0.75rem">
            <div style="padding:1rem;background:rgba(100,116,139,0.08);border:1px solid rgba(100,116,139,0.2);border-radius:12px">
                <div style="display:flex;align-items:center;gap:0.5rem;margin-bottom:0.5rem">
                    <span style="font-size:1.3rem">&#9989;</span>
                    <span style="color:#475569;font-weight:700;font-size:0.9rem">Flight Departed</span>
                </div>
                <div style="font-size:1.2rem;font-weight:800;color:#0f172a">${escHtml(delayText)}</div>
                <div style="color:#475569;font-size:0.85rem;margin-top:0.3rem">
                    Scheduled ${escHtml(flightTime)} · Actual ${escHtml(depTime)}${gate ? ` · Gate ${escHtml(gate)}` : ''}
                </div>
            </div>
        </div>`;
        return;
    }

    let cards = '';

    // --- 1. DEPARTURE COUNTDOWN (departures only) ---
    if (!isArr && flightTime) {
        const leaveTime = advice.recommended_leave_time;
        if (leaveTime) {
            const [lh, lm] = leaveTime.split(':').map(Number);
            const [fh, fm] = flightTime.split(':').map(Number);
            const now = new Date();
            const nowH = now.getHours();
            const nowM = now.getMinutes();

            // Determine if flight is today or tomorrow
            const isOvernight = fh < 6; // flights before 6am = tonight's late flight
            const dayLabel = isOvernight ? 'tonight' : 'today';

            // Factor in travel time to airport from user location
            const gt = flightData.ground_transport || {};
            const travelMin = gt.road_route?.duration_minutes ? Math.ceil(gt.road_route.duration_minutes) : 0;

            // "Leave home by" = airport arrival time minus travel time
            let homeLeaveH = lh, homeLeaveM = lm;
            if (travelMin > 0) {
                let totalMin = lh * 60 + lm - travelMin;
                if (totalMin < 0) totalMin += 24 * 60;
                homeLeaveH = Math.floor(totalMin / 60) % 24;
                homeLeaveM = totalMin % 60;
            }
            const homeLeaveStr = travelMin > 0
                ? `${String(homeLeaveH).padStart(2,'0')}:${String(homeLeaveM).padStart(2,'0')}`
                : null;

            // Time until leaving — full datetime (date-aware)
            const selectedDate = document.getElementById('date-picker')?.value || getToday();
            const bd = advice.breakdown || {};
            const flightDt = new Date(`${selectedDate}T${flightTime}:00+08:00`);
            const totalBufferMs = (bd.checkin + bd.security + bd.risk_buffer) * 60000;
            const airportDt = new Date(flightDt.getTime() - totalBufferMs);
            const travelMs = travelMin * 60000;
            const leaveDt = new Date(airportDt.getTime() - travelMs);
            const leaveInMs = leaveDt.getTime() - Date.now();
            if (leaveInMs < 0) { /* flight time passed — skip countdown card entirely */ } else {
            const leaveInMin = Math.floor(leaveInMs / 60000);
            const leaveInH = Math.floor(leaveInMin / 60);
            const leaveInM = leaveInMin % 60;
            const countdownStr = leaveInH > 0 ? `${leaveInH}h ${leaveInM}m` : `${leaveInM}m`;
            const isUrgent = leaveInMin < 120;
            const urgentColor = isUrgent ? '#dc2626' : '#7c3aed';

            // Countdown card — only shows the time-until, not the full breakdown (that's in the banner)
            cards += `<div style="padding:1rem;background:${isUrgent ? 'rgba(220,38,38,0.08);border:1px solid rgba(220,38,38,0.2)' : 'rgba(139,92,246,0.08);border:1px solid rgba(139,92,246,0.2)'};border-radius:12px">
                <div style="display:flex;align-items:center;gap:0.5rem;margin-bottom:0.5rem">
                    <span style="font-size:1.3rem">${isUrgent ? '&#9888;&#65039;' : '&#9200;'}</span>
                    <span style="color:${urgentColor};font-weight:700;font-size:0.9rem">${countdownStr} until${homeLeaveStr ? ' you leave' : ' airport'}</span>
                </div>
                <div style="color:#475569;font-size:0.85rem">
                    ${homeLeaveStr ? `Leave by ${homeLeaveStr}` : `Be at airport by ${leaveTime}`} → Flight ${flightTime} ${dayLabel}
                </div>
            </div>`;
        } // end else (leaveInMs >= 0)
        }
    }

    // --- 2. GATE WALK TIME ---
    if (gate) {
        const walkMin = estimateGateWalkTime(gate);
        const gateLabel = f.gate ? gate : `${gate} (predicted)`;
        cards += `<div style="padding:1rem;background:rgba(59,130,246,0.08);border:1px solid rgba(59,130,246,0.2);border-radius:12px">
            <div style="display:flex;align-items:center;gap:0.5rem;margin-bottom:0.5rem">
                <span style="font-size:1.3rem">&#128694;</span>
                <span style="color:#1d4ed8;font-weight:700;font-size:0.9rem">Gate Walk Time</span>
            </div>
            <div style="font-size:1.4rem;font-weight:800;color:#0f172a">${walkMin} min</div>
            <div style="color:#475569;font-size:0.8rem;margin-top:0.3rem">
                Gate ${escHtml(gateLabel)} ${f.terminal ? `in ${escHtml(f.terminal)}` : ''}
                ${walkMin >= 15 ? ' — far gate, allow extra time' : ' — close to security'}
            </div>
        </div>`;
    }

    // --- 3. DESTINATION WEATHER / PACKING TIP ---
    if (dest) {
        const tipId = 'weather-tip-' + Date.now();
        cards += `<div id="${tipId}" style="padding:1rem;background:rgba(34,197,94,0.08);border:1px solid rgba(34,197,94,0.2);border-radius:12px">
            <div style="display:flex;align-items:center;gap:0.5rem;margin-bottom:0.5rem">
                <span style="font-size:1.3rem">&#127782;&#65039;</span>
                <span style="color:#15803d;font-weight:700;font-size:0.9rem">Packing Weather</span>
            </div>
            <div style="color:#475569;font-size:0.85rem">Loading weather for ${escHtml(AIRPORT_NAMES[dest] || dest)}...</div>
        </div>`;

        // Fetch destination weather in background
        setTimeout(async () => {
            const tipEl = document.getElementById(tipId);
            if (!tipEl) return;

            // HKG weather from HKO
            let hkTemp = '--';
            try {
                const hkoResp = await fetch('https://data.weather.gov.hk/weatherAPI/opendata/weather.php?dataType=rhrread&lang=en');
                const hkoData = await hkoResp.json();
                const station = (hkoData?.temperature?.data || []).find(s => s.place === 'Hong Kong Observatory') || (hkoData?.temperature?.data || [])[0];
                if (station) hkTemp = station.value + '°C';
            } catch {}

            // Destination weather from our API
            let destTemp = '--', destConditions = '';
            const route = isArr ? `${dest}-HKG` : `HKG-${dest}`;
            const weatherData = risk.weather || {};
            if (weatherData.temperature_celsius && weatherData.temperature_celsius !== 'N/A') {
                destTemp = weatherData.temperature_celsius + '°C';
            }

            // Packing advice — auto-derived from latitude + month (works for ANY airport)
            const destName = AIRPORT_NAMES[dest] || dest;
            const meta = AIRPORT_META[dest] || {};
            const month = new Date().getMonth() + 1;
            const packTip = getPackingTipForAirport(dest, meta.lat, month);
            const currency = getCurrency(dest);

            tipEl.innerHTML = `
                <div style="display:flex;align-items:center;gap:0.5rem;margin-bottom:0.5rem">
                    <span style="font-size:1.3rem">&#127782;&#65039;</span>
                    <span style="color:#15803d;font-weight:700;font-size:0.9rem">Packing Weather</span>
                </div>
                <div style="display:flex;gap:1.5rem;flex-wrap:wrap;margin-bottom:0.5rem">
                    <div><div style="color:#475569;font-size:0.65rem;text-transform:uppercase">Hong Kong</div><div style="font-size:1.1rem;font-weight:800;color:#0f172a">${hkTemp}</div></div>
                    <div><div style="color:#475569;font-size:0.65rem;text-transform:uppercase">${escHtml(destName)}</div><div style="font-size:1.1rem;font-weight:800;color:#0f172a">${escHtml(destTemp)}</div></div>
                </div>
                <div style="color:#334155;font-size:0.85rem">${escHtml(packTip)}</div>
                ${currency ? `<div style="color:#475569;font-size:0.75rem;margin-top:0.3rem">Currency: ${escHtml(currency)}</div>` : ''}
            `;
        }, 100);
    }

    // --- 4. IMMIGRATION QUEUE ESTIMATE (arrivals only) ---
    if (isArr) {
        let queueEst = '';
        let queueColor = '#4ade80';
        // Estimate based on flight ARRIVAL time, not current time
        const arrHour = parseInt((flightTime || '').split(':')[0]) || new Date().getHours();
        // Count arrivals in the same hour from allFlights
        const currentHourArrivals = allFlights.filter(af => {
            const t = parseInt((af.time || '').split(':')[0]);
            return Math.abs(t - arrHour) <= 1;
        }).length;
        const hour = arrHour;

        if (hour >= 6 && hour <= 9) {
            queueEst = '30-50 min';
            queueColor = '#f87171';
        } else if (hour >= 17 && hour <= 21) {
            queueEst = '20-40 min';
            queueColor = '#fb923c';
        } else if (hour >= 22 || hour <= 5) {
            queueEst = '5-10 min';
            queueColor = '#4ade80';
        } else {
            queueEst = '10-20 min';
            queueColor = '#fbbf24';
        }

        cards += `<div style="padding:1rem;background:rgba(251,191,36,0.08);border:1px solid rgba(251,191,36,0.2);border-radius:12px">
            <div style="display:flex;align-items:center;gap:0.5rem;margin-bottom:0.5rem">
                <span style="font-size:1.3rem">&#128706;</span>
                <span style="color:#a16207;font-weight:700;font-size:0.9rem">Immigration Queue</span>
            </div>
            <div style="font-size:1.4rem;font-weight:800;color:${queueColor}">${queueEst}</div>
            <div style="color:#475569;font-size:0.8rem;margin-top:0.3rem">
                ~${currentHourArrivals} flights arriving this hour
                ${hour >= 6 && hour <= 9 ? ' — morning rush' : hour >= 17 && hour <= 21 ? ' — evening peak' : hour >= 22 || hour <= 5 ? ' — quiet hours' : ' — moderate'}
            </div>
            <div style="color:#475569;font-size:0.75rem;margin-top:0.3rem">Tip: e-Channel lanes are faster if you have HKID/e-Passport</div>
        </div>`;
    }

    if (cards) {
        el.innerHTML = `
            <div style="margin-bottom:0.75rem;display:flex;align-items:center;gap:0.5rem">
                <span style="color:#334155;font-weight:700;font-size:0.9rem">Travel Tips</span>
            </div>
            <div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:0.75rem">${cards}</div>
        `;
        el.classList.remove('hidden');
    } else {
        el.classList.add('hidden');
    }
}

// =========================================================================
// HKO Weather Warning
// =========================================================================

async function fetchJourneyHKOWarning() {
    await modeReady;
    if (localDemo) return;
    try {
        const resp = await fetch('https://data.weather.gov.hk/weatherAPI/opendata/weather.php?dataType=warningInfo&lang=en');
        const data = await resp.json();
        if (data?.details?.length > 0) {
            const msg = data.details.map(w => w.contents?.join(' ') || '').filter(Boolean)[0];
            if (msg) {
                let el = document.getElementById('hko-journey-warning');
                if (!el) {
                    el = document.createElement('div');
                    el.id = 'hko-journey-warning';
                    const form = document.getElementById('journey-form');
                    if (form) form.parentNode.insertBefore(el, form);
                }
                el.className = `weather-warning${/typhoon|signal/i.test(msg) ? ' typhoon' : ''}`;
                el.style.marginBottom = '1rem';
                el.innerHTML = `<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg><span>${escHtml(msg)}</span>`;
            }
        }
    } catch {}
}

// =========================================================================
// ALTERNATIVES
// =========================================================================

function renderAlternatives(alternatives, currentFlightNo, destination) {
    const panel = document.getElementById('alternatives-panel');
    if (!panel) return;
    if (!alternatives || alternatives.length === 0) { panel.classList.add('hidden'); return; }
    panel.classList.remove('hidden');
    let html = `<h3 style="color:#1e293b;margin-bottom:0.75rem;font-size:1rem;font-weight:700">Alternative Flights to ${escHtml(destination || 'Same Destination')}</h3><div style="display:grid;gap:0.5rem">`;
    for (const f of alternatives) {
        const flightId = f.flight_no.replace(/\s+/g, '');
        html += `<div class="alt-flight-card" onclick="selectFlight('${escHtml(flightId)}', '${escHtml(f.flight_no)}')"><div style="display:flex;justify-content:space-between;align-items:center"><div><strong style="color:#0f172a;font-size:0.95rem">${escHtml(f.flight_no)}</strong><span style="color:#475569;margin-left:0.5rem">${escHtml(f.carrier)}</span></div><div style="text-align:right"><span style="color:#0f172a;font-family:'Inter',monospace;font-weight:700">${escHtml(f.time)}</span></div></div><div style="display:flex;justify-content:space-between;margin-top:4px;font-size:0.8rem"><span style="${statusClass(f.status)};font-weight:600">${escHtml(f.status)}</span>${f.gate ? `<span style="color:#475569">Gate ${escHtml(f.gate)}</span>` : ''}</div></div>`;
    }
    html += '</div>';
    panel.innerHTML = html;
}

// =========================================================================
// MAIN: selectFlight
// =========================================================================

async function selectFlight(flightId, flightNo) {
    selectedFlightId = flightId;
    selectedFlightNo = flightNo;

    // Ensure auth before making API call
    if (!isAuthenticated()) {
        await tryBackgroundLogin();
    }

    // Show detail, hide form and picker
    document.getElementById('journey-form')?.classList.add('hidden');
    document.getElementById('flight-picker')?.classList.add('hidden');
    const detail = document.getElementById('journey-detail');
    detail.classList.remove('hidden');

    const titleEl = document.getElementById('detail-title');
    const timelineEl = document.getElementById('timeline-container');
    const transportEl = document.getElementById('transport-container');

    titleEl.textContent = `Loading ${flightNo}...`;
    timelineEl.innerHTML = '';
    transportEl.innerHTML = '';
    document.getElementById('advice-banner')?.classList.add('hidden');
    document.getElementById('risk-panel')?.classList.add('hidden');
    document.getElementById('alternatives-panel')?.classList.add('hidden');
    document.getElementById('mini-prediction')?.classList.add('hidden');
    document.getElementById('arrival-info')?.classList.add('hidden');
    const authPrompt = document.getElementById('auth-prompt');
    if (authPrompt) authPrompt.classList.add('hidden');

    // Reset save/notify buttons
    const saveBtn = document.getElementById('save-btn');
    if (saveBtn) { saveBtn.textContent = 'Save Flight'; saveBtn.style.color = '#60a5fa'; saveBtn.style.borderColor = 'rgba(59,130,246,0.3)'; }
    const notifyBtn = document.getElementById('notify-btn');
    if (notifyBtn) { notifyBtn.textContent = 'Notify Me'; notifyBtn.style.color = '#60a5fa'; notifyBtn.style.borderColor = 'rgba(59,130,246,0.3)'; }

    // Map init
    setTimeout(() => { initJourneyMap(); if (journeyMap) journeyMap.invalidateSize(); }, 100);

    const date = document.getElementById('date-picker')?.value || getToday();
    const data = await apiFetch(`/api/journey/flight/${flightId}?date=${date}&risk_profile=${currentRiskProfile}&origin_lat=${journeyUserLat}&origin_lon=${journeyUserLon}`, { silent: true });

    if (!data || !data.flight) {
        const displayQuery = lastSearchQuery && lastSearchQuery.toUpperCase() !== flightNo.toUpperCase()
            ? `No flights to "${escHtml(lastSearchQuery)}" on ${date}`
            : `Flight ${escHtml(flightNo)} not found on ${date}`;
        if (titleEl) titleEl.textContent = displayQuery;
        const formErr = document.getElementById('form-error');
        if (formErr) {
            formErr.innerHTML = displayQuery + ' &mdash; try a different date';
            formErr.classList.remove('hidden');
        }
        showForm();
        return;
    }

    currentFlightData = data;
    const f = data.flight;
    const isArr = data.is_arrival;

    // F-6: Date reset warning
    if (data.date_was_reset) {
        const formErr = document.getElementById('form-error');
        if (formErr) {
            formErr.innerHTML = `&#9888; Date "${escHtml(data.requested_date)}" was adjusted to ${escHtml(data.date)}`;
            formErr.classList.remove('hidden');
            formErr.style.color = '#a16207';
        }
        const picker = document.getElementById('date-picker');
        if (picker) picker.value = data.date;
    }

    // F-11: Impossible journey banner
    if (data.impossible) {
        const impBanner = document.getElementById('advice-banner');
        if (impBanner) {
            impBanner.classList.remove('hidden');
            impBanner.className = 'advice-banner risk-high';
            impBanner.innerHTML = `<div style="display:flex;align-items:center;gap:0.5rem">
                <span style="font-size:1.3rem">&#9888;&#65039;</span>
                <div>
                    <div style="font-size:1.1rem;font-weight:800;color:#dc2626">You cannot make this flight</div>
                    <div style="color:#475569;font-size:0.85rem">${escHtml(data.impossible_reason || 'Not enough time to reach the airport')}</div>
                </div>
            </div>`;
        }
    }

    // F-4: Schedule mode UI
    if (data.data_mode === 'schedule') {
        const schedBanner = document.getElementById('advice-banner');
        if (schedBanner) {
            schedBanner.classList.remove('hidden');
            schedBanner.className = 'advice-banner';
            schedBanner.innerHTML = `<div style="display:flex;align-items:center;gap:0.5rem">
                <span style="font-size:1.2rem">&#128197;</span>
                <div>
                    <div style="font-size:1rem;font-weight:700;color:#92400e">Typical schedule — not live data</div>
                    <div style="color:#78716c;font-size:0.85rem">HKIA provides live flight data for today and tomorrow only. This shows the usual schedule.</div>
                </div>
            </div>`;
        }
    }

    // Learn airport metadata from this flight's enriched data
    const flightCode = isArr ? (f.origin || '') : (f.destination || '');
    if (flightCode && (f.dest_city || f.dest_lat)) {
        if (f.dest_city && !AIRPORT_NAMES[flightCode]) AIRPORT_NAMES[flightCode] = f.dest_city;
        AIRPORT_META[flightCode] = {
            name: f.dest_city || AIRPORT_NAMES[flightCode] || flightCode,
            country: f.dest_country || (AIRPORT_META[flightCode] || {}).country || '',
            lat: f.dest_lat || (AIRPORT_META[flightCode] || {}).lat,
            lon: f.dest_lon || (AIRPORT_META[flightCode] || {}).lon,
        };
    }

    // Auto-switch tab if user's selection doesn't match the flight
    if (isArr && currentType === 'departure') {
        currentType = 'arrival';
        document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.type === 'arrival'));
    } else if (!isArr && currentType === 'arrival') {
        currentType = 'departure';
        document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.type === 'departure'));
    }

    const dest = isArr ? f.origin : f.destination;
    const arrow = isArr ? `${escHtml(dest)} → HKIA (Hong Kong)` : `HKIA (Hong Kong) → ${escHtml(dest)}`;
    titleEl.innerHTML = `<span style="color:#0369a1">${escHtml(f.flight_no)}</span> — ${arrow}`;

    // Map — always start with flight route, ground route added after user enters location
    setTimeout(() => {
        if (localDemo) { setMapMode('flight'); return; }
        clearMapLayers();
        currentMapMode = 'flight';
        renderFlightRoute(f);
        loadOtherPlanes();
        // Set toggle to flight mode, hide ground until location entered
        document.querySelectorAll('#map-toggle button').forEach(b => b.classList.toggle('active', b.dataset.mode === 'flight'));
        const toggle = document.getElementById('map-toggle');
        if (toggle) toggle.style.display = isArr ? 'none' : 'flex';
    }, 200);

    // Advice banner (skip if impossible or schedule — already shown above)
    if (!data.impossible && data.data_mode !== 'schedule') {
        renderAdviceBanner(data.departure_advice, data.delay_risk, data.active_events, isArr);
    }

    // Mini prediction (skip in schedule mode)
    if (data.data_mode !== 'schedule') {
        renderMiniPrediction(data.delay_risk);
    }

    // Risk panel (skip in schedule mode)
    if (data.data_mode !== 'schedule') {
        renderRiskPanel(data.delay_risk);
    }

    // AI Factor Summary (5 pillars)
    renderFactorSummary(data);

    // Arrival info (shown FIRST for arrivals)
    if (isArr) renderArrivalInfo(f);

    // Timeline
    if (data.timeline) renderTimeline(data.timeline, timelineEl);

    // Location bar: show it, update label
    const locBar = document.getElementById('location-bar');
    if (locBar) locBar.classList.remove('hidden');
    const locLabel = document.getElementById('location-label');
    if (locLabel) locLabel.textContent = isArr ? 'Going to:' : 'Starting from:';

    // Transport — only show after user enters location
    if (localDemo) {
        await fetchLiveTransport(isArr);
        setMapMode(currentMapMode);
        const notify = document.getElementById('notify-btn');
        if (notify) { notify.textContent = 'Notifications unavailable in demo'; notify.disabled = true; }
    } else if (transportEl) {
        transportEl.innerHTML = `<div style="color:#475569;font-size:0.9rem;text-align:center;padding:1rem">${isArr ? 'Enter your destination above to see transport options' : 'Enter your starting location above to see transport options'}</div>`;
    }

    // Travel Tips (wake-up, gate walk, packing, immigration)
    renderTravelTips(data);

    // Alternatives
    if (!isArr && data.alternative_flights) {
        renderAlternatives(data.alternative_flights, f.flight_no, dest);
    }

    detail.scrollIntoView({ behavior: 'smooth', block: 'start' });
}

// =========================================================================
// INIT
// =========================================================================

document.addEventListener('DOMContentLoaded', async () => {
    await modeReady;
    const picker = document.getElementById('date-picker');
    if (picker) picker.value = getToday();

    const profileSelect = document.getElementById('risk-profile');
    if (profileSelect) {
        profileSelect.value = currentRiskProfile;
        profileSelect.addEventListener('change', () => {
            currentRiskProfile = profileSelect.value;
            localStorage.setItem('skypulse_risk_profile', currentRiskProfile);
            if (selectedFlightId && selectedFlightNo) selectFlight(selectedFlightId, selectedFlightNo);
        });
    }

    // Tab switching
    document.querySelectorAll('.tab').forEach(tab => {
        tab.addEventListener('click', () => {
            document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
            tab.classList.add('active');
            currentType = tab.dataset.type;
            showForm();
            // Load cached data for new type, then refresh
            const cached = loadCachedFlights(currentType);
            if (cached && cached.length > 0) {
                allFlights = cached;
                learnAirports(allFlights, currentType === 'arrival');
                populateAutocomplete();
                setDataReady();
            } else {
                allFlights = [];
                setDataLoading();
            }
            fetchFlights();
        });
    });

    // Search submit
    document.getElementById('journey-submit')?.addEventListener('click', onSearchSubmit);
    document.getElementById('journey-search')?.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); onSearchSubmit(); }
    });

    // Date change
    picker?.addEventListener('change', () => {
        showForm();
        fetchFlights();
    });

    // Map mode toggle
    document.querySelectorAll('#map-toggle button').forEach(btn => {
        btn.addEventListener('click', () => setMapMode(btn.dataset.mode));
    });

    // GPS silently on load
    if (!localDemo && navigator.geolocation) {
        navigator.geolocation.getCurrentPosition(
            (pos) => {
                journeyUserLat = pos.coords.latitude;
                journeyUserLon = pos.coords.longitude;
            }, () => {}
        );
    }

    // Render saved flights immediately (no auth needed)
    renderSavedFlights();
    fetchJourneyHKOWarning();

    // 1) Try loading from localStorage cache (instant)
    const cached = loadCachedFlights(currentType);
    if (cached && cached.length > 0) {
        allFlights = cached;
        learnAirports(allFlights, currentType === 'arrival');
        populateAutocomplete();
        setDataReady();
        debugLog(`Cache hit: ${cached.length} ${currentType} flights`);
    } else {
        setDataLoading();
        debugLog('No cache — loading from API');
    }

    // 2) Background: auth → fetch fresh data (replaces cache)
    (async () => {
        debugLog('Starting auth...');

        // Try auth up to 3 times
        for (let attempt = 1; attempt <= 3; attempt++) {
            if (isAuthenticated()) break;
            debugLog(`Auth attempt ${attempt}/3...`);
            await tryBackgroundLogin();
            if (isAuthenticated()) {
                debugLog('Auth SUCCESS');
                break;
            }
            debugLog(`Auth attempt ${attempt} failed, ${attempt < 3 ? 'retrying...' : 'giving up'}`);
        }

        debugLog(`Auth final: isAuthenticated=${isAuthenticated()}`);
        debugLog('Fetching flights...');
        await fetchFlights();
        const destination = new URLSearchParams(window.location.search).get('destination');
        if (destination) {
            document.getElementById('journey-search').value = destination;
            await onSearchSubmit();
        }
        debugLog(`Flights: ${allFlights.length}. dataReady: ${dataReady}`);
        // Periodic refresh
        setInterval(fetchFlights, 60000);
        setInterval(fetchJourneyHKOWarning, 300000);
        pollSavedFlightStatus();
        setInterval(pollSavedFlightStatus, 60000);
    })();
});
