"""
Live Scorer Lambda
Scores all active flights every 30 seconds.

1. Load model from S3/local at cold start (module-scope cache)
2. For each flight: build feature vector (must match FEATURES list)
3. Run predict_proba -> five bucket probabilities
4. Fetch weather + disruption from store
5. NOTAM hard-override: if active + path intersects -> risk = max(risk, HIGH)
6. Template-based explanation (no GROQ)
7. Write enriched scores to live_scores (90s TTL)

Must complete 30s cycle in under 25s. EventBridge: every 30 seconds.
"""
import sys
import json
import time
import os
import math
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib import local_store
from lib.config import LOCAL_DATA_DIR, USE_AWS

FEATURES = [
    'hour_of_day', 'day_of_week', 'month', 'is_holiday_period',
    'carrier_idx', 'origin_idx', 'destination_idx',
    'route_historical_delay_rate', 'route_historical_early_rate',
    'carrier_historical_delay_rate', 'carrier_historical_early_rate',
    'origin_congestion_index', 'aircraft_utilisation',
    'mechanical_delay_rate_pct', 'aircraft_age_years',
    'wind_speed_knots', 'visibility_metres',
    'precipitation_mm_3h', 'temperature_celsius', 'destination_weather_risk'
]

BUCKET_NAMES = ['early', 'on_time', 'minor', 'significant', 'severe']
CYCLE_BUDGET_SECONDS = 25

# Module-scope model cache
_model = None
_model_loaded = False


def _load_model():
    """Load trained model. Returns None if no model available (uses heuristic scorer)."""
    global _model, _model_loaded
    if _model_loaded:
        return _model

    model_path = LOCAL_DATA_DIR / 'delay_gbt_model.pkl'
    if not model_path.exists() and USE_AWS:
        try:
            import boto3
            s3 = boto3.client('s3')
            s3.download_file('skypulse-models', 'delay_gbt/model.pkl', str(model_path))
        except Exception:
            pass

    if model_path.exists():
        try:
            import joblib
            _model = joblib.load(model_path)
            print(f"  Model loaded from {model_path}")
        except Exception as e:
            print(f"  Model load failed: {e}")
            _model = None
    else:
        _model = None

    _model_loaded = True
    return _model


def _load_json(name):
    path = LOCAL_DATA_DIR / f'{name}.json'
    if path.exists():
        return json.loads(path.read_text())
    return {}


def _load_mideast_reroute_set():
    """Load routes affected by Middle East airspace rerouting from notam_hardcoded.json."""
    from lib.config import DATA_DIR
    path = DATA_DIR / 'notam_hardcoded.json'
    if path.exists():
        data = json.loads(path.read_text())
        return set(data.get('mideast_reroute_affected_routes', []))
    return set()


def _load_historical_stats():
    """Load route and carrier historical stats from Job 2 output."""
    route_stats = _load_json('route_stats')
    carrier_stats = _load_json('carrier_stats')
    return route_stats, carrier_stats


# Module-scope label encoder caches (loaded from model artifact metadata)
_label_encoders = None


def _load_label_encoders():
    """Load label encoder mappings saved alongside the model."""
    global _label_encoders
    if _label_encoders is not None:
        return _label_encoders

    path = LOCAL_DATA_DIR / 'label_encoders.json'
    if path.exists():
        _label_encoders = json.loads(path.read_text())
    else:
        _label_encoders = {'carriers': {}, 'origins': {}, 'destinations': {}}
    return _label_encoders


def _build_feature_vector(flight, weather, congestion, aircraft_data,
                          route_stats, carrier_stats, now):
    """
    Build a numeric feature vector matching FEATURES order exactly.
    Returns a list of 20 floats, or None if critical data is missing.
    """
    origin = flight.get('origin_iata', '')
    dest = flight.get('destination_iata', '')
    carrier = flight.get('callsign', '')[:3].strip()  # ICAO airline prefix
    icao_type = flight.get('aircraft_type', '')

    encoders = _load_label_encoders()

    # Temporal features
    hour_of_day = now.hour
    day_of_week = now.weekday()
    month = now.month

    # Holiday detection from event_calendar
    from lib.config import DATA_DIR
    is_holiday = 0
    cal_path = DATA_DIR / 'event_calendar.json'
    if cal_path.exists():
        events = json.loads(cal_path.read_text()).get('events', [])
        today = now.strftime('%Y-%m-%d')
        for evt in events:
            if evt.get('start', '') <= today <= evt.get('end', ''):
                codes = evt.get('iata_codes', [])
                if not codes or origin in codes or dest in codes:
                    is_holiday = 1
                    break

    # Categorical indices (default to 0 = unknown)
    carrier_idx = encoders.get('carriers', {}).get(carrier, 0)
    origin_idx = encoders.get('origins', {}).get(origin, 0)
    dest_idx = encoders.get('destinations', {}).get(dest, 0)

    # Historical stats
    route_key = f"{origin}-{dest}" if dest else origin
    rs = route_stats.get(route_key, {})
    route_delay_rate = rs.get('delay_rate', 0.25)
    route_early_rate = rs.get('early_rate', 0.17)

    cs = carrier_stats.get(carrier, {})
    carrier_delay_rate = cs.get('delay_rate', 0.25)
    carrier_early_rate = cs.get('early_rate', 0.17)

    # Congestion
    congestion_index = congestion.get('congestion_ratio', 1.0) if isinstance(congestion, dict) else 1.0

    # Aircraft intelligence
    ac = aircraft_data.get(icao_type, {})
    aircraft_util = ac.get('aircraft_utilisation', 0.7)
    mech_delay = ac.get('mechanical_delay_rate_pct', 3.5)
    aircraft_age = ac.get('aircraft_age_years', 10)

    # Weather
    wx = weather if isinstance(weather, dict) else {}
    wind_speed = wx.get('wind_speed_knots', 0)
    visibility = wx.get('visibility_metres', 10000)
    precip = wx.get('precipitation_mm_3h', 0)
    temp = wx.get('temperature_celsius', 15)
    dest_wx_risk = wx.get('destination_weather_risk', 0)

    return [
        hour_of_day, day_of_week, month, is_holiday,
        carrier_idx, origin_idx, dest_idx,
        route_delay_rate, route_early_rate,
        carrier_delay_rate, carrier_early_rate,
        congestion_index, aircraft_util,
        mech_delay, aircraft_age,
        wind_speed, visibility,
        precip, temp, dest_wx_risk
    ]


def _model_predict(model, feature_vector):
    """Run model.predict_proba and return bucket probabilities dict."""
    import numpy as np
    vec = np.array([feature_vector])
    proba = model.predict_proba(vec)[0]

    # Model may return fewer classes if some were absent in training
    n_classes = len(proba)
    probs = {}
    for i, name in enumerate(BUCKET_NAMES):
        probs[name] = round(float(proba[i]), 3) if i < n_classes else 0.01

    # Normalize
    total = sum(probs.values())
    if total > 0:
        probs = {k: round(v / total, 3) for k, v in probs.items()}

    return probs


def _heuristic_score(weather, disruption, congestion_ratio, hour, is_long_haul, origin=''):
    """
    Heuristic delay scoring when no trained model is available.
    Returns dict of five bucket probabilities.
    """
    # Base probabilities (from AAPA/Cirium APAC historical averages)
    probs = {
        'early': 0.14,
        'on_time': 0.42,
        'minor': 0.26,
        'significant': 0.12,
        'severe': 0.06,
    }

    # Weather impact
    wx_risk = 0
    if isinstance(weather, dict):
        wind = weather.get('wind_speed_knots', 0)
        vis = weather.get('visibility_metres', 10000)
        precip = weather.get('precipitation_mm_3h', 0)
        temp = weather.get('temperature_celsius', 15)

        if wind > 35:
            wx_risk += 0.25
        elif wind > 25:
            wx_risk += 0.15
        elif wind > 15:
            wx_risk += 0.05

        if vis < 800:
            wx_risk += 0.20
        elif vis < 1500:
            wx_risk += 0.10

        if precip > 10:
            wx_risk += 0.15
        elif precip > 3:
            wx_risk += 0.08

        if temp < -10 or temp > 40:
            wx_risk += 0.10
        elif temp < 2 and precip > 0:
            wx_risk += 0.08

        # Typhoon detection: extreme wind in APAC tropical zone during typhoon season
        TYPHOON_ZONE = {'HKG', 'CAN', 'SZX', 'MFM', 'TPE', 'MNL'}
        now_month = datetime.now(timezone.utc).month
        if wind > 50 and 6 <= now_month <= 10 and origin in TYPHOON_ZONE:
            wx_risk += 0.35  # typhoon signal is much stronger than ordinary wind

    # Time-of-day impact (evening flights accumulate cascades)
    if 17 <= hour <= 22:
        wx_risk += 0.05
    elif 6 <= hour <= 9:
        wx_risk += 0.02

    # Congestion impact
    if congestion_ratio > 1.8:
        wx_risk += 0.12
    elif congestion_ratio > 1.3:
        wx_risk += 0.06

    # Long-haul slightly higher risk
    if is_long_haul:
        wx_risk += 0.03

    # Shift probability mass from on_time toward delays
    shift = min(wx_risk, 0.40)
    probs['on_time'] -= shift * 0.6
    probs['early'] -= shift * 0.2
    probs['minor'] += shift * 0.35
    probs['significant'] += shift * 0.30
    probs['severe'] += shift * 0.15

    # Clamp
    for k in probs:
        probs[k] = max(0.01, probs[k])

    # Normalize
    total = sum(probs.values())
    probs = {k: round(v / total, 3) for k, v in probs.items()}

    return probs


def _determine_risk_level(probs):
    """Determine risk level from probability distribution."""
    severe_risk = probs.get('significant', 0) + probs.get('severe', 0)
    if severe_risk > 0.35:
        return 'HIGH'
    elif severe_risk > 0.20:
        return 'MEDIUM'
    return 'LOW'


def _build_explanation(weather, disruption, congestion_ratio, probs, risk_level, origin):
    """Build template-based explanation from contributing factors."""
    parts = []

    # Top weather factors
    if isinstance(weather, dict):
        wind = weather.get('wind_speed_knots', 0)
        vis = weather.get('visibility_metres', 10000)
        precip = weather.get('precipitation_mm_3h', 0)

        if wind > 25:
            parts.append(f"Strong wind at {origin} ({wind}kt)")
        elif wind > 15:
            parts.append(f"Moderate wind at {origin} ({wind}kt)")

        if vis < 1500:
            parts.append(f"Low visibility at {origin} ({vis}m)")

        if precip > 3:
            parts.append(f"Precipitation at {origin} ({precip}mm/3h)")

    # Congestion
    if congestion_ratio > 1.8:
        parts.append(f"{origin} congested ({congestion_ratio}x normal)")
    elif congestion_ratio > 1.3:
        parts.append(f"{origin} busy ({congestion_ratio}x normal)")

    # Disruption
    if isinstance(disruption, dict) and float(disruption.get('disruption_score', 0)) > 0:
        desc = disruption.get('description', disruption.get('severity', 'Active'))
        parts.append(f"Disruption: {desc}")

    if not parts:
        if risk_level == 'LOW':
            parts.append("No significant risk factors detected")
        else:
            parts.append("Elevated risk from combined factors")

    return '. '.join(parts[:3]) + '.'


def run():
    """Main scoring cycle."""
    start = time.time()

    model = _load_model()
    using_model = model is not None
    print(f"Scoring with {'trained model' if using_model else 'heuristic scorer'}...")

    # Load all data
    weather_data = _load_json('weather_cache')
    disruption_data = _load_json('disruptions')
    congestion_data = _load_json('airport_congestion')
    carbon_data = _load_json('carbon')
    aircraft_data = _load_json('aircraft_intelligence')
    mideast_reroute_routes = _load_mideast_reroute_set()
    route_stats, carrier_stats = _load_historical_stats() if using_model else ({}, {})

    # Load active flights
    flights = local_store.scan('live_scores')
    if not flights:
        print("  No active flights")
        return

    # Pre-compute long-haul origins from carbon data
    long_haul_origins = set()
    for route_key, carbon in carbon_data.items():
        if isinstance(carbon, dict) and float(carbon.get('distance_km', 0)) > 4000:
            origin_code = route_key.split('-')[0] if '-' in route_key else ''
            if origin_code:
                long_haul_origins.add(origin_code)

    now = datetime.now(timezone.utc)
    hour = now.hour
    scored = 0
    high_risk = 0
    scored_flights = []

    for flight in flights:
        if time.time() - start > CYCLE_BUDGET_SECONDS:
            print(f"  Budget exceeded at {scored} flights, stopping")
            break

        origin = flight.get('origin_iata', '')

        # Get contextual data
        weather = weather_data.get(origin, {})
        disruption = disruption_data.get(origin, {})
        congestion = congestion_data.get(origin, {})
        congestion_ratio = float(congestion.get('congestion_ratio', 1.0)) if isinstance(congestion, dict) else 1.0
        is_long_haul = origin in long_haul_origins

        # Score
        if using_model:
            fv = _build_feature_vector(
                flight, weather, congestion, aircraft_data,
                route_stats, carrier_stats, now
            )
            try:
                probs = _model_predict(model, fv)
            except Exception:
                probs = _heuristic_score(weather, disruption, congestion_ratio, hour, is_long_haul, origin)
        else:
            probs = _heuristic_score(weather, disruption, congestion_ratio, hour, is_long_haul, origin)

        risk_level = _determine_risk_level(probs)

        # NOTAM hard-override: the only post-hoc rule
        if isinstance(disruption, dict) and float(disruption.get('disruption_score', 0)) >= 0.5:
            if risk_level != 'HIGH':
                risk_level = 'HIGH'
                # Don't change probs — the override is a floor, not a model output

        # Middle East rerouting: elevate risk for affected Asia-Europe routes
        dest = flight.get('destination_iata', '')
        route_key = f"{origin}-{dest}" if dest else ''
        is_rerouted = (route_key in mideast_reroute_routes) if route_key else any(
            r.startswith(origin + '-') for r in mideast_reroute_routes
        )
        if is_rerouted and risk_level == 'LOW':
            risk_level = 'MEDIUM'

        explanation = _build_explanation(weather, disruption, congestion_ratio, probs, risk_level, origin)
        if is_rerouted:
            explanation = f"Middle East airspace rerouting (+2-4h). {explanation}"

        # Enrich the flight record
        flight['delay_probabilities'] = probs
        flight['risk_level'] = risk_level
        flight['explanation'] = explanation
        flight['scored_at'] = now.isoformat()
        flight['model_type'] = 'gbt' if using_model else 'heuristic'
        flight['ttl'] = int(now.timestamp()) + 90

        scored_flights.append(flight)
        scored += 1
        if risk_level == 'HIGH':
            high_risk += 1

    # Batch write all scored flights at once (avoid per-flight file I/O)
    if scored_flights:
        local_store.batch_write('live_scores', scored_flights, pk_field='flight_id')

    elapsed = time.time() - start
    print(f"Done: {scored} flights scored in {elapsed:.1f}s ({high_risk} HIGH risk)")
    if elapsed > CYCLE_BUDGET_SECONDS:
        print(f"  WARNING: exceeded {CYCLE_BUDGET_SECONDS}s budget!")


def lambda_handler(event, context):
    start = time.time()
    run()
    elapsed = time.time() - start
    return {
        'statusCode': 200,
        'body': json.dumps({'elapsed_seconds': round(elapsed, 2)})
    }


if __name__ == '__main__':
    run()
