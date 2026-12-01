"""
Journey API — proxies HKIA, MTR, and bus APIs for full passenger journey.

GET /api/journey?type=departure&date=YYYY-MM-DD — HKIA departures
GET /api/journey?type=arrival&date=YYYY-MM-DD — HKIA arrivals
GET /api/journey/flight/{flight_no}?date=YYYY-MM-DD — single flight + transport
"""
import json
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from lib.config import LOCAL_DATA_DIR, DATA_DIR, USE_AWS

HKT = timezone(timedelta(hours=8))
HKIA_BASE = 'https://www.hongkongairport.com/flightinfo-rest/rest/flights/past'
OSRM_BASE = 'https://router.project-osrm.org/route/v1/driving'
MTR_URL = 'https://rt.data.gov.hk/v1/transport/mtr/getSchedule.php?line=AEL&sta=AIR'
BUS_ROUTES = {
    'A11': ('CTB', 'North Point Ferry Pier', 65, 40),
    'A21': ('CTB', 'Hung Hom Station', 60, 33),
    'A29': ('CTB', 'Tseung Kwan O', 75, 42),
    'A31': ('KMB', 'Tsuen Wan', 50, 18),
    'A33': ('KMB', 'Tuen Mun', 70, 27),
}

# Default origin: Central, HK (for ground transport routing)
DEFAULT_ORIGIN = (22.283, 114.175)
HKIA_COORDS = (22.308, 113.918)

# Machine Learning caches
_gate_model = None
_baggage_model = None
_gate_stats = None
_baggage_stats = None
_models_loaded = False

# Data caches for risk computation
_event_calendar = None
_route_stats = None
_weather_cache = None
_disruptions_cache = None
_carbon_data = None
_cache_loaded_at = None


class DecimalEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, Decimal):
            return float(o)
        return super().default(o)


def _load_ml_assets():
    global _gate_model, _baggage_model, _gate_stats, _baggage_stats, _models_loaded
    if _models_loaded:
        return

    # Load stats JSONs
    gate_stats_path = LOCAL_DATA_DIR / 'gate_stats.json'
    if gate_stats_path.exists():
        _gate_stats = json.loads(gate_stats_path.read_text())
    
    bag_stats_path = LOCAL_DATA_DIR / 'baggage_stats.json'
    if bag_stats_path.exists():
        _baggage_stats = json.loads(bag_stats_path.read_text())

    try:
        import joblib
        gate_model_path = LOCAL_DATA_DIR / 'gate_predictor_model.pkl'
        if gate_model_path.exists():
            _gate_model = joblib.load(gate_model_path)
            
        bag_model_path = LOCAL_DATA_DIR / 'baggage_predictor_model.pkl'
        if bag_model_path.exists():
            _baggage_model = joblib.load(bag_model_path)
    except Exception:
        pass  # Ensure we fall back if no joblib/sklearn in AWS Lambda

    if _gate_model or _baggage_model or _gate_stats or _baggage_stats:
        _models_loaded = True


def _predict_gate(flight, sched_dt):
    _load_ml_assets()
    if not _gate_stats:
        return 'D'  # Heuristic fallback (mode)
        
    carrier = flight.get('carrier', 'CX')[:3]
    dest = flight.get('destination', '')
    
    # Simple mapping
    region_idx = 7 # OTHER
    if dest in ['NRT', 'HND', 'ICN', 'PEK', 'PVG', 'TPE']: region_idx = 2
    elif dest in ['SIN', 'BKK', 'MNL', 'KUL']: region_idx = 3
    elif dest in ['LHR', 'CDG', 'FRA']: region_idx = 4
    elif dest in ['JFK', 'LAX', 'SFO', 'YVR']: region_idx = 1
    elif dest in ['SYD', 'MEL', 'BNE']: region_idx = 6
    
    carrier_idx = _gate_stats.get('carrier_map', {}).get(carrier, 0)
    hour = sched_dt.hour
    dow = sched_dt.weekday()
    is_weekend = 1 if dow >= 5 else 0

    if _gate_model:
        try:
            import numpy as np
            X = np.array([[carrier_idx, region_idx, hour, dow, is_weekend]], dtype=np.float32)
            pred_idx = _gate_model.predict(X)[0]
            # Convert back using gate_areas list
            areas = _gate_stats.get('gate_areas', [])
            return areas[int(pred_idx)] if int(pred_idx) < len(areas) else 'D'
        except Exception:
            pass
    return 'D'


def _predict_baggage(flight, sched_dt):
    _load_ml_assets()

    carrier = flight.get('carrier', 'CX')[:3]
    origin = flight.get('origin', '')

    region_idx = 4 # OTHER
    if origin in ['NRT', 'HND', 'ICN', 'PEK', 'PVG', 'TPE']: region_idx = 0 # APAC_NORTH
    elif origin in ['SIN', 'BKK', 'MNL']: region_idx = 1 # APAC_SOUTH
    elif origin in ['LHR', 'CDG', 'FRA', 'JFK', 'LAX']: region_idx = 2 # LONG_HAUL
    elif origin in ['SYD', 'MEL', 'BNE']: region_idx = 3 # OCEANIA

    if _baggage_stats:
        carrier_idx = _baggage_stats.get('carrier_map', {}).get(carrier, 0)
        hall = flight.get('hall', '')
        hall_idx = _baggage_stats.get('hall_map', {}).get(hall, 0)
        hour = sched_dt.hour
        dow = sched_dt.weekday()
        is_weekend = 1 if dow >= 5 else 0

        if _baggage_model:
            try:
                import numpy as np
                X = np.array([[carrier_idx, region_idx, hour, dow, is_weekend, hall_idx]], dtype=np.float32)
                pred = _baggage_model.predict(X)[0]
                return max(5, min(90, round(float(pred))))
            except Exception:
                pass

    # Fallback: estimate from region + time of day (not a flat number)
    # Long-haul = more bags + larger aircraft = longer wait
    base = {0: 25, 1: 28, 2: 40, 3: 35, 4: 30}.get(region_idx, 30)
    # Peak hours at HKIA baggage hall: morning rush (06-10) and evening (17-21)
    hour = sched_dt.hour
    if 6 <= hour <= 10 or 17 <= hour <= 21:
        base += 8
    elif 22 <= hour or hour <= 5:
        base -= 5
    return max(10, base)


def _http_get(url, timeout=8):
    """Fetch JSON from URL."""
    req = urllib.request.Request(url, headers={'User-Agent': 'SkyPulse/1.0'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Data loaders (cached at module level)
# ---------------------------------------------------------------------------

def _load_data_caches():
    global _event_calendar, _route_stats, _weather_cache, _disruptions_cache, _carbon_data, _cache_loaded_at
    now = time.time()
    if _cache_loaded_at is not None and (now - _cache_loaded_at) < 300:  # 5 min TTL
        return

    def _read(path):
        if path.exists():
            return json.loads(path.read_text())
        return {}

    def _scan_dynamo(table_name):
        """Scan a DynamoDB table and return items as a dict keyed by first key field."""
        if not USE_AWS:
            return {}
        try:
            import boto3
            from decimal import Decimal
            ddb = boto3.resource('dynamodb', region_name='us-east-1')
            table = ddb.Table(table_name)
            resp = table.scan()
            items = resp.get('Items', [])
            # Convert Decimal to float
            def fix(obj):
                if isinstance(obj, Decimal):
                    return float(obj)
                if isinstance(obj, dict):
                    return {k: fix(v) for k, v in obj.items()}
                if isinstance(obj, list):
                    return [fix(i) for i in obj]
                return obj
            items = [fix(i) for i in items]
            # Key by route or airport_iata
            result = {}
            for item in items:
                key = item.get('route', item.get('airport_iata', item.get('origin', '')))
                if key:
                    result[key] = item
            return result
        except Exception as e:
            print(f'DynamoDB scan {table_name} failed: {e}')
            return {}

    cal_path = DATA_DIR / 'event_calendar.json'
    _event_calendar = _read(cal_path).get('events', []) if cal_path.exists() else []

    if USE_AWS:
        # On Lambda: read from DynamoDB
        _route_stats = _scan_dynamo('route_stats')
        _weather_cache = _scan_dynamo('weather_cache')
        _disruptions_cache = _scan_dynamo('disruptions')
        _carbon_data = _scan_dynamo('carbon')
    else:
        # Local dev: read from JSON files
        _route_stats = _read(LOCAL_DATA_DIR / 'route_stats.json')
        _weather_cache = _read(LOCAL_DATA_DIR / 'weather_cache.json')
        _disruptions_cache = _read(LOCAL_DATA_DIR / 'disruptions.json')
        _carbon_data = _read(LOCAL_DATA_DIR / 'carbon.json')

    _cache_loaded_at = now


def _get_active_events(date_str, destination_iata=None):
    """Return events active on the given date relevant to HKG or destination."""
    _load_data_caches()
    try:
        d = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return []
    results = []
    for ev in _event_calendar:
        try:
            start = datetime.strptime(ev['start'], '%Y-%m-%d').date()
            end = datetime.strptime(ev['end'], '%Y-%m-%d').date()
        except (ValueError, KeyError):
            continue
        if start <= d <= end:
            codes = ev.get('iata_codes', [])
            if 'HKG' in codes or (destination_iata and destination_iata in codes):
                results.append({
                    'name': ev.get('name', ''),
                    'impact': ev.get('impact', 'low'),
                    'location': ev.get('location', ''),
                })
    return results


def _to_float(val, default=0):
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _compute_delay_risk(flight, date_str, is_arrival):
    """Compute delay risk for a single flight using route stats, weather, disruptions."""
    _load_data_caches()

    # Airport coordinate lookup (cached)
    if not hasattr(_compute_delay_risk, '_ap_cache'):
        try:
            from lib.config import get_monitored_airports
            _compute_delay_risk._ap_cache = {ap['iata']: (ap.get('lat'), ap.get('lon')) for ap in get_monitored_airports()}
        except Exception:
            _compute_delay_risk._ap_cache = {}

    def _get_airport_coords(iata):
        return _compute_delay_risk._ap_cache.get(iata)

    dest = flight.get('origin' if is_arrival else 'destination', '')
    origin = 'HKG'
    route_key = f'{origin}-{dest}' if not is_arrival else f'{dest}-{origin}'

    # Route stats
    rs = _route_stats.get(route_key, {})
    delay_rate = _to_float(rs.get('delay_rate', 0.25))

    # Weather risk
    weather = _weather_cache.get(dest, {})
    weather_risk = _to_float(weather.get('destination_weather_risk', 0))
    wind = _to_float(weather.get('wind_speed_knots', 0))
    temp = weather.get('temperature_celsius', 'N/A')
    conditions = weather.get('conditions', 'N/A')

    # Disruptions — scan all disrupted airspaces to see if route is affected
    disruption_score = 0
    disruption_desc = ''
    disruption_details = {}

    # Direct route/airport match (check both directions)
    reverse_key = f'{dest}-{origin}'
    direct = (_disruptions_cache.get(route_key)
              or _disruptions_cache.get(reverse_key)
              or _disruptions_cache.get(dest)
              or _disruptions_cache.get(origin)
              or {})
    if isinstance(direct, dict) and direct.get('disruption_score', 0) > 0:
        disruption_score = _to_float(direct['disruption_score'])
        disruption_desc = direct.get('description', '')
        disruption_details = direct

    # Path intersection: check if any disrupted airspace lies between origin and destination
    # Use airport coords to determine if flight path crosses disrupted regions
    if disruption_score < 0.5 and _disruptions_cache:
        try:
            from lib.geo import haversine
            # Load airport coords
            origin_coords = _get_airport_coords(origin)
            dest_coords = _get_airport_coords(dest)
            if origin_coords and dest_coords:
                o_lat, o_lon = origin_coords
                d_lat, d_lon = dest_coords
                # Check each disrupted airspace
                for iata, dis in _disruptions_cache.items():
                    if not isinstance(dis, dict):
                        continue
                    dis_score = _to_float(dis.get('disruption_score', 0))
                    if dis_score <= disruption_score:
                        continue
                    # Get disrupted airport coords
                    dis_coords = _get_airport_coords(iata)
                    if not dis_coords:
                        continue
                    dis_lat, dis_lon = dis_coords
                    # Check if disrupted point is roughly between origin and dest
                    # (within the longitude/latitude bounding box + margin)
                    lat_min = min(o_lat, d_lat) - 5
                    lat_max = max(o_lat, d_lat) + 5
                    lon_min = min(o_lon, d_lon) - 5
                    lon_max = max(o_lon, d_lon) + 5
                    if lat_min <= dis_lat <= lat_max and lon_min <= dis_lon <= lon_max:
                        # Disrupted airspace is in the path corridor
                        disruption_score = max(disruption_score, dis_score * 0.8)  # 80% of direct score
                        disruption_desc = f'Path near {iata}: {dis.get("description", "disrupted airspace")}'
                        disruption_details = dis
        except Exception:
            pass  # Fail silently, use whatever score we have

    # Distance factor
    carbon = _carbon_data.get(route_key, {})
    dist = _to_float(carbon.get('distance_km', 0))
    if dist == 0:
        dist = _to_float(rs.get('distance_km', 0))
    distance_factor = 0.1 if dist > 6000 else 0.05 if dist > 3000 else 0

    # Congestion factor from delay rate
    congestion_factor = min(0.3, delay_rate * 0.5)

    # Events
    events = _get_active_events(date_str, dest)
    event_factor = 0.1 if any(e['impact'] == 'high' for e in events) else 0.05 if events else 0

    # Track which data sources actually contributed
    has_route_stats = bool(rs)
    has_weather = weather_risk > 0 or wind > 0
    has_disruptions = disruption_score > 0
    has_real_data = has_route_stats or has_weather or has_disruptions

    # Final score
    delay_risk_pct = min(95, int(
        15 + weather_risk * 40 + disruption_score * 35
        + congestion_factor * 30 + distance_factor * 20
        + event_factor * 20
    ))

    if delay_risk_pct > 60:
        risk_level = 'HIGH'
    elif delay_risk_pct > 35:
        risk_level = 'MEDIUM'
    else:
        risk_level = 'LOW'

    # Risk factors
    factors = []
    if weather_risk > 0.1:
        factors.append(f'Destination weather: {conditions}, {wind:.0f}kt winds')
    if disruption_score > 0.2:
        desc = disruption_desc or (disruption_details.get('description', 'Active disruption') if isinstance(disruption_details, dict) else 'Active disruption')
        factors.append(f'Disruption: {desc}')
    if delay_rate > 0.35:
        factors.append(f'Route historically delayed {delay_rate*100:.0f}% of flights')
    if dist > 6000:
        factors.append(f'Long-haul route ({dist:.0f} km)')
    for ev in events:
        factors.append(f'{ev["name"]} — {ev["impact"]} travel demand')
    if not factors:
        factors.append('No significant risk factors detected')

    # Delay probabilities (based on route stats + risk adjustment)
    base_early = _to_float(rs.get('early_rate', 0.10))
    base_ontime = _to_float(rs.get('on_time_rate', 0.55))
    risk_shift = delay_risk_pct / 200
    early = max(0.02, base_early - risk_shift * 0.5)
    on_time = max(0.05, base_ontime - risk_shift)
    remaining = max(0, 1.0 - early - on_time)
    minor = round(remaining * 0.50, 2)
    significant = round(remaining * 0.30, 2)
    severe = round(remaining - minor - significant, 2)  # absorb rounding error

    return {
        'delay_risk_pct': delay_risk_pct,
        'risk_level': risk_level,
        'risk_factors': factors,
        'limited_data': not has_real_data,
        'data_sources': {
            'route_stats': has_route_stats,
            'weather': has_weather,
            'disruptions': has_disruptions,
            'events': len(events) > 0,
        },
        'delay_probabilities': {
            'early': round(early, 2),
            'on_time': round(on_time, 2),
            'minor': minor,
            'significant': significant,
            'severe': severe,
        },
        'weather': {
            'conditions': conditions,
            'temperature_celsius': temp,
            'wind_speed_knots': wind,
        }
    }


# ---------------------------------------------------------------------------
# OSRM routing + taxi fare
# ---------------------------------------------------------------------------

def _fetch_road_route(origin_lat, origin_lon, dest_lat, dest_lon):
    """Fetch road routing from OSRM (free, no API key)."""
    url = f'{OSRM_BASE}/{origin_lon},{origin_lat};{dest_lon},{dest_lat}?overview=full&geometries=geojson'
    data = _http_get(url, timeout=10)
    if not data or data.get('code') != 'Ok' or not data.get('routes'):
        return None
    route = data['routes'][0]
    return {
        'distance_km': round(route['distance'] / 1000, 1),
        'duration_min': round(route['duration'] / 60),
        'duration_minutes': route['duration'] / 60,
        'geometry': route['geometry'],
        'origin_lat': origin_lat,
        'origin_lon': origin_lon,
    }


def _compute_taxi_fare(distance_km):
    """Compute HK urban taxi fare from distance using official meter formula."""
    distance_m = distance_km * 1000
    fare = 27.0  # flag fall (first 2km)
    remaining = max(0, distance_m - 2000)

    # HKD 1.9 per 200m for next portion (up to HKD 93.5 metered total)
    tier1_m = min(remaining, 12000)
    fare += (tier1_m / 200) * 1.9
    remaining -= tier1_m

    # HKD 1.3 per 200m after that
    if remaining > 0:
        fare += (remaining / 200) * 1.3

    fare += 6  # Lantau Link tunnel toll
    return round(fare)


# ---------------------------------------------------------------------------
# Transport options builder
# ---------------------------------------------------------------------------

def _build_transport_options(road_route, mtr_data, bus_data, risk_profile, time_to_departure_min):
    """Build unified transport options array from real API data."""
    options = []

    # Taxi (from OSRM route)
    if road_route:
        fare = _compute_taxi_fare(road_route['distance_km'])
        options.append({
            'mode': 'taxi',
            'icon': 'taxi',
            'name': 'Taxi',
            'duration_min': road_route['duration_min'],
            'cost_hkd': fare,
            'detail': f'Direct door-to-airport ({road_route["distance_km"]} km)',
            'urgency': 'high',
        })

    # MTR Airport Express — pick closest station to user
    AEL_STATIONS = [
        {'name': 'Hong Kong', 'code': 'HOK', 'lat': 22.285, 'lon': 114.158, 'fare': 115, 'travel_min': 24},
        {'name': 'Kowloon', 'code': 'KOW', 'lat': 22.305, 'lon': 114.162, 'fare': 100, 'travel_min': 21},
        {'name': 'Tsing Yi', 'code': 'TSY', 'lat': 22.353, 'lon': 114.107, 'fare': 65, 'travel_min': 13},
    ]
    if mtr_data and not mtr_data.get('error'):
        down_trains = mtr_data.get('down', [])
        next_min = down_trains[0]['minutes'] if down_trains else None
        # Pick closest AEL station to user
        user_lat = road_route.get('origin_lat', DEFAULT_ORIGIN[0]) if road_route else DEFAULT_ORIGIN[0]
        user_lon = road_route.get('origin_lon', DEFAULT_ORIGIN[1]) if road_route else DEFAULT_ORIGIN[1]
        best_ael = min(AEL_STATIONS, key=lambda s: (s['lat'] - user_lat)**2 + (s['lon'] - user_lon)**2)
        options.append({
            'mode': 'mtr',
            'icon': 'train',
            'name': 'Airport Express',
            'duration_min': best_ael['travel_min'],
            'cost_hkd': best_ael['fare'],
            'detail': f'From {best_ael["name"]} Station',
            'next_departure_min': next_min,
            'is_delayed': mtr_data.get('is_delayed', False),
            'urgency': 'normal',
            'trains': down_trains[:3],
        })

    # Buses (from real CTB/KMB APIs)
    for key, val in bus_data.items():
        if not key.startswith('bus_') or not val:
            continue
        route = val.get('route', key.replace('bus_', ''))
        route_info = BUS_ROUTES.get(route, ('', '', 65, 40))
        options.append({
            'mode': 'bus',
            'icon': 'bus',
            'name': f'Bus {route}',
            'duration_min': route_info[2],
            'cost_hkd': route_info[3],
            'detail': f'To {val.get("destination", route_info[1])}',
            'next_eta': val.get('next_eta', ''),
            'urgency': 'low',
        })

    # Pick recommendation by comparing which options get you there on time
    # Need to arrive checkin_buffer minutes before departure
    checkin_buffer = 120  # 2h for international at HKIA
    viable = []
    for o in options:
        margin = time_to_departure_min - o.get('duration_min', 60) - checkin_buffer
        o['margin_min'] = round(margin)  # how many spare minutes
        if margin >= 0:
            viable.append(o)

    recommended = 'taxi'
    reason = ''
    if not viable:
        # Nothing gets you there comfortably — take the fastest
        recommended = 'taxi'
        taxi = next((o for o in options if o['mode'] == 'taxi'), None)
        if taxi and taxi.get('margin_min', 0) < 0:
            reason = f'Tight — {abs(int(taxi["margin_min"]))} min less than ideal'
        else:
            reason = 'Fastest option for your timeframe'
    else:
        # Sort viable options: cheapest first
        viable.sort(key=lambda o: o.get('cost_hkd', 999))
        pick = viable[0]
        recommended = pick['mode']
        margin = int(pick['margin_min'])
        cost = pick.get('cost_hkd', 0)
        dur = pick.get('duration_min', 0)
        reason = f'~{dur} min, HKD {cost}, {margin} min to spare'

    return {
        'road_route': road_route,
        'options': options,
        'recommended': recommended,
        'recommendation_reason': reason,
    }


# ---------------------------------------------------------------------------
# Departure advice engine
# ---------------------------------------------------------------------------

def _compute_departure_advice(flight, delay_risk_pct, risk_level, sched_dt, risk_profile):
    """Compute departure timing from actual components: check-in + security + risk buffer."""
    # International flight check-in requirement (HKIA standard)
    checkin_min = 90  # HKIA counters close 60 min before, recommend 90

    # Security + immigration: varies by time of day
    hour = sched_dt.hour
    if 6 <= hour <= 9 or 17 <= hour <= 21:
        security_min = 30  # peak hours
    elif 22 <= hour or hour <= 5:
        security_min = 10  # off-peak
    else:
        security_min = 20  # normal

    # Risk-based buffer: scales with actual delay probability
    # 0% risk → 0 min buffer, 50% → 30 min, 80% → 60 min
    risk_buffer_min = int(delay_risk_pct * 0.6)

    total_min = checkin_min + security_min + risk_buffer_min
    leave_dt = sched_dt - timedelta(minutes=total_min)

    # Build explanation
    parts = [f'{checkin_min} min check-in']
    parts.append(f'{security_min} min security')
    if risk_buffer_min > 0:
        parts.append(f'{risk_buffer_min} min delay buffer ({delay_risk_pct}% risk)')

    msg = f'{" + ".join(parts)} = {total_min} min before flight'

    return {
        'recommended_leave_time': leave_dt.strftime('%H:%M'),
        'advice_message': msg,
        'total_minutes': total_min,
        'breakdown': {
            'checkin': checkin_min,
            'security': security_min,
            'risk_buffer': risk_buffer_min,
        },
    }


# ---------------------------------------------------------------------------
# Alternative flights
# ---------------------------------------------------------------------------

def _find_alternative_flights(flight, all_departures, delay_risk_pct, risk_profile):
    """Find alternative flights to the same destination."""
    threshold = {'cautious': 30, 'normal': 40, 'adventurous': 60}.get(risk_profile, 40)
    if delay_risk_pct < threshold:
        return []

    dest = flight.get('destination', '')
    current_no = flight.get('flight_no', '').replace(' ', '')
    if not dest:
        return []

    alternatives = []
    for f in all_departures:
        if f.get('flight_no', '').replace(' ', '') == current_no:
            continue
        f_dest = f.get('destination', '')
        if f_dest == dest:
            status = (f.get('status') or '').lower()
            if 'cancelled' in status or 'dep' in status:
                continue
            alternatives.append({
                'flight_no': f.get('flight_no', ''),
                'carrier': f.get('carrier', ''),
                'time': f.get('time', ''),
                'status': f.get('status', 'Scheduled'),
                'gate': f.get('gate') or f.get('predicted_gate', ''),
                'terminal': f.get('terminal', ''),
            })

    alternatives.sort(key=lambda x: x.get('time', ''))
    return alternatives[:5]


def _fetch_hkia(date_str, arrival=False):
    """Fetch HKIA flight data for a date."""
    params = f'date={date_str}&lang=en&cargo=false&arrival={"true" if arrival else "false"}'
    raw = _http_get(f'{HKIA_BASE}?{params}')
    if not raw or not isinstance(raw, list):
        return []
    flights = []
    for block in raw:
        if not isinstance(block, dict):
            continue
        for f in block.get('list', []):
            info = f.get('flight', [{}])
            primary = info[0] if info else {}
            entry = {
                'flight_no': primary.get('no', '').strip(),
                'carrier': primary.get('airline', ''),
                'time': f.get('time', ''),
                'status': f.get('status', ''),
                'status_code': f.get('statusCode'),
                'terminal': f.get('terminal', ''),
                'codeshares': [x.get('no', '') for x in info[1:]],
            }
            if arrival:
                origins = f.get('origin', [])
                entry['origin'] = origins[0] if isinstance(origins, list) and origins else str(origins)
                entry['baggage'] = f.get('baggage')
                entry['hall'] = f.get('hall', '')
                entry['stand'] = f.get('stand', '')
            else:
                dests = f.get('destination', [])
                entry['destination'] = dests[0] if isinstance(dests, list) and dests else str(dests)
                entry['gate'] = f.get('gate')
                entry['aisle'] = f.get('aisle', '')
            flights.append(entry)
    return flights


def _fetch_mtr():
    """Fetch Airport Express next trains."""
    data = _http_get(MTR_URL, timeout=5)
    if not data or 'data' not in data:
        return {'error': 'MTR data unavailable'}
    line_data = data['data'].get('AEL-AIR', {})
    result = {'is_delayed': data.get('isdelay', 'N') == 'Y'}
    for direction, dest_name in [('DOWN', 'Hong Kong'), ('UP', 'AsiaWorld-Expo')]:
        trains = line_data.get(direction, [])
        result[direction.lower()] = [{
            'dest': dest_name,
            'platform': t.get('plat'),
            'time': t.get('time', ''),
            'minutes': int(t.get('ttnt', 0)),
        } for t in trains[:3]]
    return result


def _fetch_bus_eta(route, company):
    """Fetch next bus ETA for an airport bus route."""
    if company == 'CTB':
        url = f'https://rt.data.gov.hk/v2/transport/citybus/eta/CTB/{route}/1'
    else:
        url = f'https://data.etabus.gov.hk/v1/transport/kmb/eta/{route}/1/1'
    data = _http_get(url, timeout=5)
    if not data:
        return None
    etas = data.get('data', [])
    if not etas:
        return None
    return {
        'route': route,
        'company': company,
        'next_eta': etas[0].get('eta', ''),
        'destination': etas[0].get('dest_en', etas[0].get('dest', '')),
    }


def _build_timeline(flight, is_arrival, transport=None, advice=None):
    """Build journey timeline for a flight."""
    now = datetime.now(HKT)
    sched_time = flight.get('time', '')
    status = flight.get('status', '')

    try:
        sched_dt = datetime.strptime(f'{now.strftime("%Y-%m-%d")} {sched_time}', '%Y-%m-%d %H:%M').replace(tzinfo=HKT)
        if sched_dt < now and (now - sched_dt).total_seconds() > 43200:  # 12 hours
            sched_dt += timedelta(days=1)
    except ValueError:
        sched_dt = now

    # Determine completed stages from status
    status_lower = (status or '').lower()
    departed = 'dep' in status_lower
    gate_closed = 'gate closed' in status_lower or departed
    gate_open = 'gate open' in status_lower or gate_closed
    landed = 'landed' in status_lower or 'at gate' in status_lower
    at_gate_arr = 'at gate' in status_lower

    timeline = []

    if not is_arrival:
        # DEPARTURE TIMELINE — derive times from advice breakdown (chronological)
        bd = advice.get('breakdown', {}) if advice else {}
        checkin_min = bd.get('checkin', 90)
        security_min = bd.get('security', 20)
        buffer_min = bd.get('risk_buffer', 10)
        total_min = checkin_min + security_min + buffer_min

        # Work backwards from departure: each step in sequence
        arrive_airport_dt = sched_dt - timedelta(minutes=total_min)
        checkin_dt = arrive_airport_dt + timedelta(minutes=5)  # 5 min after arrival
        security_dt = checkin_dt + timedelta(minutes=checkin_min - 30)  # after check-in
        # Leave home = arrive_airport minus travel (estimated)
        leave_dt = arrive_airport_dt - timedelta(minutes=30)  # default 30 min travel

        timeline.append({
            'stage': 'leave_home',
            'label': 'Leave home',
            'time': leave_dt.strftime('%H:%M'),
            'status': 'completed' if now > leave_dt else 'upcoming',
        })
        timeline.append({
            'stage': 'arrive_airport',
            'label': f'Arrive at airport — {flight.get("terminal", "T1")}',
            'time': arrive_airport_dt.strftime('%H:%M'),
            'status': 'completed' if now > arrive_airport_dt else 'upcoming',
        })

        aisle = flight.get('aisle', '')
        timeline.append({
            'stage': 'checkin',
            'label': f'Check-in — Aisle {aisle}' if aisle else 'Check-in',
            'time': checkin_dt.strftime('%H:%M'),
            'status': 'completed' if now > checkin_dt else 'upcoming',
        })
        timeline.append({
            'stage': 'security',
            'label': 'Security + Immigration',
            'time': security_dt.strftime('%H:%M'),
            'status': 'completed' if now > security_dt else 'upcoming',
            'detail': f'~{security_min} min estimated',
        })

        gate = flight.get('gate')
        predicted_gate = flight.get('predicted_gate')
        gate_time = sched_dt - timedelta(minutes=50)
        gate_label = f'Gate {gate}' if gate else (f'Expected Gate {predicted_gate}' if predicted_gate else 'Gate (pending)')
        gate_status = 'completed' if gate_closed else ('current' if gate_open else 'upcoming')
        timeline.append({
            'stage': 'gate',
            'label': gate_label,
            'time': gate_time.strftime('%H:%M'),
            'status': gate_status,
            'detail': status if gate_open else None,
        })

        board_time = sched_dt - timedelta(minutes=30)
        timeline.append({
            'stage': 'boarding',
            'label': 'Boarding',
            'time': board_time.strftime('%H:%M'),
            'status': 'completed' if gate_closed else 'upcoming',
        })

        timeline.append({
            'stage': 'departure',
            'label': 'Departure',
            'time': sched_time,
            'status': 'completed' if departed else ('current' if gate_closed else 'upcoming'),
            'detail': status if departed else None,
        })
    else:
        # ARRIVAL TIMELINE
        timeline.append({
            'stage': 'landed',
            'label': 'Landed',
            'time': sched_time,
            'status': 'completed' if landed else 'upcoming',
            'detail': status if landed else None,
        })

        stand = flight.get('stand', '')
        stand_time = sched_dt + timedelta(minutes=10)
        timeline.append({
            'stage': 'stand',
            'label': f'At Stand {stand}' if stand else 'At Stand',
            'time': stand_time.strftime('%H:%M'),
            'status': 'completed' if at_gate_arr else 'upcoming',
        })

        imm_time = sched_dt + timedelta(minutes=25)
        timeline.append({
            'stage': 'immigration',
            'label': 'Immigration',
            'time': imm_time.strftime('%H:%M'),
            'status': 'completed' if now > imm_time and landed else 'upcoming',
            'detail': 'Estimated: 10-15 min',
        })

        baggage = flight.get('baggage')
        hall = flight.get('hall', '')
        predicted_wait = flight.get('predicted_baggage_wait_minutes')
        bag_time = sched_dt + timedelta(minutes=40)
        bag_label = f'Baggage — Belt {baggage}, Hall {hall}' if baggage else (f'Baggage claim (Exp. wait: {predicted_wait}m)' if predicted_wait else 'Baggage claim')
        timeline.append({
            'stage': 'baggage',
            'label': bag_label,
            'time': bag_time.strftime('%H:%M'),
            'status': 'current' if landed and now < bag_time + timedelta(minutes=20) else ('completed' if now > bag_time + timedelta(minutes=20) and landed else 'upcoming'),
        })

        transport_time = sched_dt + timedelta(minutes=55)
        # Format transport detail as readable text, not raw dict
        transport_detail = None
        if transport:
            mtr = transport.get('mtr', {})
            trains = mtr.get('down', [])
            if trains:
                next_train = trains[0].get('minutes', '?')
                transport_detail = f'Airport Express: next train in {next_train} min'
            else:
                transport_detail = 'Airport Express + Taxi + Bus available'
        timeline.append({
            'stage': 'transport',
            'label': 'Ground transport',
            'time': transport_time.strftime('%H:%M'),
            'status': 'upcoming',
            'detail': transport_detail,
        })

    return timeline


def lambda_handler(event, context):
    params = event.get('queryStringParameters') or {}
    path_params = event.get('pathParameters') or {}
    flight_no = path_params.get('flight_no', path_params.get('id', ''))

    today = datetime.now(HKT).strftime('%Y-%m-%d')
    date_str = params.get('date', today)
    requested_date = date_str  # preserve original before any validation/reset
    flight_type = params.get('type', 'departure')

    # Validate type parameter
    if flight_type not in ('departure', 'arrival'):
        flight_type = 'departure'

    # Validate date format and range
    if not re.match(r'^\d{4}-\d{2}-\d{2}$', date_str):
        date_str = today
    else:
        try:
            parsed = datetime.strptime(date_str, '%Y-%m-%d')
            if parsed.year < 2020 or parsed.year > 2030:
                date_str = today  # reject absurd years
        except ValueError:
            date_str = today

    # Date model + schedule mode detection
    today_dt = datetime.now(HKT).date()
    tomorrow_dt = today_dt + timedelta(days=1)
    try:
        req_dt = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        req_dt = today_dt
    data_mode = 'live' if req_dt <= tomorrow_dt else 'schedule'
    date_was_reset = (requested_date != date_str)

    # CORS: wildcard is intentional for academic demo; restrict to CloudFront domain in production
    headers = {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'}

    if flight_no:
        # Single flight detail with journey timeline
        flight_no_clean = flight_no.replace('-', ' ').upper()
        risk_profile = params.get('risk_profile', 'normal')
        if risk_profile not in ('cautious', 'normal', 'adventurous'):
            risk_profile = 'normal'

        # User-provided origin for ground transport routing (GPS or selected location)
        try:
            user_origin_lat = float(params.get('origin_lat', DEFAULT_ORIGIN[0]))
            user_origin_lon = float(params.get('origin_lon', DEFAULT_ORIGIN[1]))
        except (ValueError, TypeError):
            user_origin_lat, user_origin_lon = DEFAULT_ORIGIN

        # Range check: coordinates must be within valid geographic bounds
        if not (-90 <= user_origin_lat <= 90) or not (-180 <= user_origin_lon <= 180):
            user_origin_lat, user_origin_lon = DEFAULT_ORIGIN

        # Search in both departures and arrivals
        deps = _fetch_hkia(date_str, arrival=False)
        arrs = _fetch_hkia(date_str, arrival=True)

        # Schedule mode fallback: if HKIA has no data for this future date, use today as template
        if not deps and not arrs and data_mode == 'schedule':
            deps = _fetch_hkia(today, arrival=False)
            arrs = _fetch_hkia(today, arrival=True)
            for f in deps:
                f['schedule_only'] = True
                f['status'] = 'Scheduled'
                f.pop('gate', None)
                f.pop('baggage', None)
            for f in arrs:
                f['schedule_only'] = True
                f['status'] = 'Scheduled'
                f.pop('gate', None)
                f.pop('baggage', None)

        found = None
        is_arrival = False
        for f in deps:
            if f['flight_no'].replace(' ', '') == flight_no_clean.replace(' ', ''):
                found = f
                break
        if not found:
            for f in arrs:
                if f['flight_no'].replace(' ', '') == flight_no_clean.replace(' ', ''):
                    found = f
                    is_arrival = True
                    break

        if not found:
            search = flight_no_clean.replace(' ', '')
            for f in deps:
                if search in [cs.replace(' ', '') for cs in f.get('codeshares', [])]:
                    found = f
                    break
            if not found:
                for f in arrs:
                    if search in [cs.replace(' ', '') for cs in f.get('codeshares', [])]:
                        found = f
                        is_arrival = True
                        break

        if not found:
            display_no = flight_no[:10]  # Truncate for error messages
            return {'statusCode': 404, 'headers': headers,
                    'body': json.dumps({'error': f'Flight {display_no} not found on {date_str}'})}

        # Fetch transport + routing data in parallel
        transport_data = {}
        road_route = None
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {pool.submit(_fetch_mtr): 'mtr'}
            for route, (co, _, _dur, _cost) in BUS_ROUTES.items():
                futures[pool.submit(_fetch_bus_eta, route, co)] = f'bus_{route}'
            # OSRM road routing for departures
            if not is_arrival:
                futures[pool.submit(
                    _fetch_road_route,
                    user_origin_lat, user_origin_lon,
                    HKIA_COORDS[0], HKIA_COORDS[1]
                )] = 'road_route'

            for future in as_completed(futures, timeout=10):
                key = futures[future]
                try:
                    result = future.result()
                    if result:
                        if key == 'road_route':
                            road_route = result
                        else:
                            transport_data[key] = result
                except Exception:
                    pass

        now = datetime.now(HKT)
        try:
            sched_dt = datetime.strptime(f'{now.strftime("%Y-%m-%d")} {found.get("time", "")}', '%Y-%m-%d %H:%M').replace(tzinfo=HKT)
            if sched_dt < now and (now - sched_dt).total_seconds() > 43200:  # 12 hours
                sched_dt += timedelta(days=1)
        except ValueError:
            sched_dt = now

        if not is_arrival and not found.get('gate'):
            found['predicted_gate'] = _predict_gate(found, sched_dt)
        if is_arrival and not found.get('baggage'):
            found['predicted_baggage_wait_minutes'] = _predict_baggage(found, sched_dt)

        # Hook up geographic coordinates for the Leaflet tracking lines
        try:
            from lib.config import get_monitored_airports
            ap_lookup = {ap['iata']: ap for ap in get_monitored_airports()}
            dest_code = found.get('destination', '')
            orig_code = found.get('origin', '')
            if dest_code in ap_lookup:
                found['dest_lat'] = ap_lookup[dest_code].get('lat')
                found['dest_lon'] = ap_lookup[dest_code].get('lon')
                found['dest_city'] = ap_lookup[dest_code].get('name', dest_code)
                found['dest_country'] = ap_lookup[dest_code].get('country', '')
            if orig_code in ap_lookup:
                found['origin_lat'] = ap_lookup[orig_code].get('lat')
                found['origin_lon'] = ap_lookup[orig_code].get('lon')
                found['origin_city'] = ap_lookup[orig_code].get('name', orig_code)
                found['origin_country'] = ap_lookup[orig_code].get('country', '')
                # For arrivals: set dest_city/country from origin (the "other" airport)
                if is_arrival and not found.get('dest_city'):
                    found['dest_city'] = found['origin_city']
                    found['dest_country'] = found.get('origin_country', '')
                    found['dest_lat'] = found['origin_lat']
                    found['dest_lon'] = found['origin_lon']
        except Exception:
            pass

        # --- NEW: Compute delay risk, advice, alternatives ---
        delay_risk = _compute_delay_risk(found, date_str, is_arrival)
        active_events = _get_active_events(date_str, found.get('destination' if not is_arrival else 'origin', ''))

        # Departure advice + transport options (departures only)
        departure_advice = None
        ground_transport = None
        alternative_flights = []
        if is_arrival:
            # Arrival: show transport FROM airport to user's destination
            AEL_STATIONS = [
                {'name': 'Hong Kong', 'code': 'HOK', 'lat': 22.285, 'lon': 114.158, 'fare': 115, 'travel_min': 24},
                {'name': 'Kowloon', 'code': 'KOW', 'lat': 22.305, 'lon': 114.162, 'fare': 100, 'travel_min': 21},
                {'name': 'Tsing Yi', 'code': 'TSY', 'lat': 22.353, 'lon': 114.107, 'fare': 65, 'travel_min': 13},
            ]
            best_ael = min(AEL_STATIONS, key=lambda s: (s['lat'] - user_origin_lat)**2 + (s['lon'] - user_origin_lon)**2)
            arrival_options = [
                {'mode': 'mtr', 'icon': 'train', 'name': 'Airport Express',
                 'duration_min': best_ael['travel_min'], 'cost_hkd': best_ael['fare'],
                 'detail': f'To {best_ael["name"]} Station'},
                {'mode': 'taxi', 'icon': 'car', 'name': 'Taxi',
                 'duration_min': road_route['duration_min'] if road_route else 40,
                 'cost_hkd': _compute_taxi_fare(road_route['distance_km']) if road_route else 300,
                 'detail': f'Direct to your location' + (f' ({road_route["distance_km"]} km)' if road_route else '')},
            ]
            ground_transport = {
                'road_route': road_route,
                'options': arrival_options,
                'recommended': 'mtr',
                'recommendation_reason': f'Airport Express to {best_ael["name"]}, HKD {best_ael["fare"]}',
            }
        if not is_arrival:
            time_to_dep = max(0, (sched_dt - now).total_seconds() / 60)
            has_departed = 'dep' in (found.get('status', '') or '').lower()
            is_today = (req_dt == today_dt)
            is_departed = has_departed and is_today
            # Only mark as "departed" if it's TODAY and status says departed
            # Future dates: never "departed" even if same flight_no departed today
            if is_departed:
                departure_advice = {'advice_message': 'This flight has departed', 'departed': True}
            else:
                departure_advice = _compute_departure_advice(
                    found, delay_risk['delay_risk_pct'], delay_risk['risk_level'],
                    sched_dt, risk_profile
                )
            ground_transport = _build_transport_options(
                road_route, transport_data.get('mtr'), transport_data, risk_profile, time_to_dep
            )
            if not is_departed:
                alternative_flights = _find_alternative_flights(
                    found, deps, delay_risk['delay_risk_pct'], risk_profile
                )

        # Impossible journey detection
        impossible = False
        impossible_reason = None
        if not is_arrival:
            if not is_departed and ground_transport and ground_transport.get('road_route'):
                travel_min = ground_transport['road_route'].get('duration_min', 0)
                if time_to_dep < travel_min + 90:
                    impossible = True
                    if time_to_dep < travel_min:
                        impossible_reason = f'Travel takes {int(travel_min)} min but flight departs in {int(time_to_dep)} min'
                    else:
                        impossible_reason = f'Need {int(travel_min + 90)} min total, only {int(time_to_dep)} min until departure'

        timeline = _build_timeline(found, is_arrival, transport_data if transport_data else None, advice=departure_advice)

        response = {
            'flight': found,
            'is_arrival': is_arrival,
            'date': date_str,
            'risk_profile': risk_profile,
            'timeline': timeline,
            'transport': transport_data,
            'delay_risk': delay_risk,
            'active_events': active_events,
            'departure_advice': departure_advice,
            'ground_transport': ground_transport,
            'alternative_flights': alternative_flights,
            'data_mode': data_mode,
            'requested_date': requested_date,
            'date_was_reset': date_was_reset,
            'is_departed': is_departed if not is_arrival else False,
            'impossible': impossible,
            'impossible_reason': impossible_reason,
        }

        return {'statusCode': 200, 'headers': headers,
                'body': json.dumps(response, cls=DecimalEncoder)}

    # List flights
    is_arrival = flight_type == 'arrival'
    flights = _fetch_hkia(date_str, arrival=is_arrival)

    if not flights and data_mode == 'schedule':
        # HKIA has no data for this future date — use today as schedule template
        flights = _fetch_hkia(today, arrival=is_arrival)
        for f in flights:
            f['schedule_only'] = True
            f['status'] = 'Scheduled'
            f.pop('gate', None)
            f.pop('baggage', None)

    # Enrich flights with city/country/coords from monitored_airports
    try:
        from lib.config import get_monitored_airports
        ap_lookup = {ap['iata']: ap for ap in get_monitored_airports()}
    except Exception:
        ap_lookup = {}
    for f in flights:
        code = f.get('origin' if is_arrival else 'destination', '')
        ap = ap_lookup.get(code, {})
        if ap:
            f['dest_city'] = ap.get('name', code)
            f['dest_country'] = ap.get('country', '')
            f['dest_lat'] = ap.get('lat')
            f['dest_lon'] = ap.get('lon')

    now = datetime.now(HKT)
    for f in flights:
        try:
            sched_dt = datetime.strptime(f'{now.strftime("%Y-%m-%d")} {f.get("time", "")}', '%Y-%m-%d %H:%M').replace(tzinfo=HKT)
            if sched_dt < now and (now - sched_dt).total_seconds() > 43200:  # 12 hours
                sched_dt += timedelta(days=1)
        except ValueError:
            sched_dt = now

        if not is_arrival and not f.get('gate'):
            f['predicted_gate'] = _predict_gate(f, sched_dt)
        if is_arrival and not f.get('baggage'):
            f['predicted_baggage_wait_minutes'] = _predict_baggage(f, sched_dt)

    return {
        'statusCode': 200,
        'headers': headers,
        'body': json.dumps({
            'date': date_str,
            'type': flight_type,
            'count': len(flights),
            'flights': flights,
            'data_mode': data_mode,
            'requested_date': requested_date,
            'date_was_reset': date_was_reset,
        }, cls=DecimalEncoder)
    }
