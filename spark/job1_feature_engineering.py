"""
Job 1: Feature Engineering
APAC-weighted synthetic feature engineering. Generates training data from
AAPA/Cirium-calibrated delay profiles (Job 2) + aircraft intelligence (Job 5).
Must run AFTER Job 5 (aircraft_intelligence).
Output: s3://skypulse-processed/features/
"""
import sys
import json
import math
import random
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib.config import DATA_DIR, LOCAL_DATA_DIR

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

# Outcome bucket thresholds (minutes of AIBT delay)
# -1: early (>10min early), 0: on-time, 1: minor (15-60min),
# 2: significant (1-3h), 3: severe (3h+)
BUCKET_THRESHOLDS = [(-999, -10), (-10, 15), (15, 60), (60, 180), (180, 9999)]
BUCKET_LABELS = [-1, 0, 1, 2, 3]


def _load_json(name):
    path = LOCAL_DATA_DIR / f'{name}.json'
    if path.exists():
        return json.loads(path.read_text())
    return {}


def _load_events():
    path = DATA_DIR / 'event_calendar.json'
    if path.exists():
        return json.loads(path.read_text()).get('events', [])
    return []


def _is_holiday(date_str, events, origin='', dest=''):
    for evt in events:
        if evt.get('start', '') <= date_str <= evt.get('end', ''):
            codes = evt.get('iata_codes', [])
            if not codes or origin in codes or dest in codes:
                return 1
    return 0


def build_label_encoders(route_stats, carrier_stats):
    """Build string-to-index mappings for categorical features."""
    origins = sorted(set(r['origin'] for r in route_stats.values()))
    destinations = sorted(set(r['destination'] for r in route_stats.values()))
    carriers = sorted(carrier_stats.keys())

    # Index 0 = unknown
    return {
        'origins': {code: i + 1 for i, code in enumerate(origins)},
        'destinations': {code: i + 1 for i, code in enumerate(destinations)},
        'carriers': {code: i + 1 for i, code in enumerate(carriers)},
    }


def generate_synthetic_sample(route_stats, carrier_stats, aircraft_data,
                              events, n_samples=100000):
    """
    Generate synthetic training data using statistical profiles from Job 2 + Job 5.
    Each row matches the FEATURES list + a delay_bucket label.
    This is used when sample_100k.parquet is unavailable.
    """
    encoders = build_label_encoders(route_stats, carrier_stats)
    routes = list(route_stats.keys())
    carriers = list(carrier_stats.keys())
    aircraft_types = list(aircraft_data.keys())

    # Region sets for weather calibration and hour distributions
    TROPICAL_APAC = {'HKG', 'CAN', 'SZX', 'MFM', 'SIN', 'BKK', 'KUL',
                     'MNL', 'CGK', 'SGN'}
    TEMPERATE_APAC = {'NRT', 'HND', 'ICN', 'TPE', 'PEK', 'PVG'}
    SOUTH_ASIA = {'DEL', 'BOM'}
    OCEANIA = {'SYD', 'MEL'}
    TYPHOON_ZONE = {'HKG', 'CAN', 'SZX', 'MFM', 'TPE', 'MNL'}
    APAC_ALL = TROPICAL_APAC | TEMPERATE_APAC | SOUTH_ASIA | OCEANIA

    rng = random.Random(42)
    samples = []

    for i in range(n_samples):
        # Pick a random route and carrier
        route = rng.choice(routes)
        rs = route_stats[route]
        origin, dest = rs['origin'], rs['destination']

        carrier = rng.choice(carriers)
        cs = carrier_stats[carrier]

        ac_type = rng.choice(aircraft_types) if aircraft_types else None
        ac = aircraft_data.get(ac_type, {})

        # Temporal
        # Time-based: years 2020-2023 = train, 2024 = test
        year = rng.choices([2020, 2021, 2022, 2023, 2024], weights=[15, 20, 25, 25, 15])[0]
        month = rng.randint(1, 12)
        day = rng.randint(1, 28)
        # Hour distributions: APAC has more late-night/early-morning (red-eye)
        if origin in APAC_ALL and dest in APAC_ALL:
            # Intra-APAC: flatter distribution, more red-eye
            hour = rng.choices(range(24), weights=[
                4, 3, 2, 2, 2, 4, 8, 11, 12, 10, 9, 8,
                8, 9, 10, 11, 11, 10, 9, 8, 7, 6, 5, 4
            ])[0]
        elif origin in APAC_ALL:
            # APAC departure to EU/US: afternoon/evening departures
            hour = rng.choices(range(24), weights=[
                3, 2, 1, 1, 1, 2, 4, 6, 8, 9, 10, 10,
                10, 11, 12, 13, 14, 14, 13, 11, 9, 7, 5, 4
            ])[0]
        else:
            # EU/US departures
            hour = rng.choices(range(24), weights=[
                1, 1, 1, 1, 1, 3, 8, 12, 14, 10, 8, 7,
                8, 9, 10, 11, 12, 13, 12, 10, 7, 4, 2, 1
            ])[0]
        day_of_week = datetime(year, month, day).weekday()
        date_str = f"{year}-{month:02d}-{day:02d}"
        is_holiday = _is_holiday(date_str, events, origin, dest)

        # Encodings
        carrier_idx = encoders['carriers'].get(carrier, 0)
        origin_idx = encoders['origins'].get(origin, 0)
        dest_idx = encoders['destinations'].get(dest, 0)

        # Historical stats (from Job 2)
        route_delay_rate = rs['delay_rate']
        route_early_rate = rs['early_rate']
        carrier_delay_rate = cs['delay_rate']
        carrier_early_rate = cs['early_rate']

        # Congestion (simulated: peak hours = higher)
        base_congestion = 1.0
        if 7 <= hour <= 9 or 17 <= hour <= 20:
            base_congestion = rng.uniform(1.2, 2.0)
        elif 10 <= hour <= 16:
            base_congestion = rng.uniform(0.8, 1.4)
        else:
            base_congestion = rng.uniform(0.3, 0.8)

        # Aircraft
        aircraft_util = rng.uniform(0.5, 0.95)
        mech_delay = ac.get('mechanical_delay_rate_pct', rng.uniform(1.5, 5.0))
        aircraft_age = ac.get('aircraft_age_years', rng.randint(2, 25))

        # Weather (region-calibrated distributions)
        if origin in TROPICAL_APAC:
            temperature = rng.gauss(28, 5)
            precip = max(0, rng.expovariate(1.0 / 5.0))  # mean 5mm (monsoon)
            if 5 <= month <= 10:
                precip *= rng.uniform(1.2, 2.0)  # wet season boost
        elif origin in SOUTH_ASIA:
            temperature = rng.gauss(30, 7)
            precip = max(0, rng.expovariate(1.0 / 4.0))
            if 6 <= month <= 9:  # monsoon season
                precip *= rng.uniform(1.5, 3.0)
        elif origin in TEMPERATE_APAC:
            temperature = rng.gauss(20, 10)
            precip = max(0, rng.expovariate(1.0 / 2.5))
        elif origin in OCEANIA:
            temperature = rng.gauss(18, 8)
            precip = max(0, rng.expovariate(1.0 / 2.0))
        else:
            temperature = rng.gauss(15, 12)
            precip = max(0, rng.expovariate(1.0 / 2.0))

        wind_speed = max(0, rng.gauss(10, 8))
        # Typhoon wind spike: 5% chance in Jun-Oct for typhoon zone airports
        if origin in TYPHOON_ZONE and 6 <= month <= 10 and rng.random() < 0.05:
            wind_speed = rng.uniform(40, 70)
        visibility = max(100, min(10000, rng.gauss(8000, 3000)))
        dest_wx_risk = max(0, min(1.0, (wind_speed / 50 + (10000 - visibility) / 15000 + precip / 20) / 3))

        # Generate delay outcome from a deterministic risk score.
        # The model should learn that these features predict the bucket.
        # Base risk: weighted combination mirroring the heuristic scorer logic
        risk = 0.0

        # Weather is the strongest signal (matches live_scorer heuristic)
        if wind_speed > 35:
            risk += 0.25
        elif wind_speed > 25:
            risk += 0.15
        elif wind_speed > 15:
            risk += 0.05

        if visibility < 800:
            risk += 0.20
        elif visibility < 1500:
            risk += 0.10

        if precip > 10:
            risk += 0.15
        elif precip > 3:
            risk += 0.08

        if temperature < -10 or temperature > 40:
            risk += 0.10
        elif temperature < 2 and precip > 0:
            risk += 0.08

        # Congestion
        if base_congestion > 1.8:
            risk += 0.12
        elif base_congestion > 1.3:
            risk += 0.06

        # Historical stats (carrier and route reputation)
        risk += route_delay_rate * 0.3
        risk += carrier_delay_rate * 0.2

        # Aircraft factors
        risk += mech_delay / 100 * 0.3
        risk += (aircraft_age / 30) * 0.05

        # Temporal
        if 17 <= hour <= 22:
            risk += 0.05
        elif 6 <= hour <= 9:
            risk += 0.02
        if is_holiday:
            risk += 0.04

        # Add controlled noise (enough for model generalisation, not so much it
        # drowns the signal)
        risk += rng.gauss(0, 0.06)
        risk = max(0, min(1.0, risk))

        # Map risk to delay bucket via calibrated thresholds (APAC-calibrated)
        # Target: ~14% early, ~42% on-time, ~26% minor, ~12% sig, ~6% severe
        if risk < 0.15:
            bucket = -1  # early
        elif risk < 0.30:
            bucket = 0   # on-time
        elif risk < 0.42:
            bucket = 1   # minor
        elif risk < 0.50:
            bucket = 2   # significant
        else:
            bucket = 3   # severe

        feature_vec = [
            hour, day_of_week, month, is_holiday,
            carrier_idx, origin_idx, dest_idx,
            route_delay_rate, route_early_rate,
            carrier_delay_rate, carrier_early_rate,
            round(base_congestion, 2), round(aircraft_util, 2),
            round(mech_delay, 1), aircraft_age,
            round(wind_speed, 1), round(visibility, 0),
            round(precip, 1), round(temperature, 1), round(dest_wx_risk, 3),
        ]

        samples.append({
            'features': feature_vec,
            'label': bucket,
            'year': year,
            'route': route,
            'carrier': carrier,
        })

    return samples, encoders


def run():
    """Main job — build feature-engineered dataset."""
    print("Running feature engineering...")

    # Synthetic generation from AAPA/Cirium-calibrated profiles (no external dataset required)

    # Load dependencies
    route_stats = _load_json('route_stats')
    carrier_stats = _load_json('carrier_stats')
    aircraft_data = _load_json('aircraft_intelligence')
    events = _load_events()

    if not route_stats:
        print("  ERROR: Run Job 2 (historical_stats) first")
        return
    if not aircraft_data:
        print("  ERROR: Run Job 5 (aircraft_intelligence) first")
        return

    # Generate synthetic training data
    n_samples = 100000
    print(f"  Generating {n_samples} synthetic training samples...")
    samples, encoders = generate_synthetic_sample(
        route_stats, carrier_stats, aircraft_data, events, n_samples
    )

    # Save
    LOCAL_DATA_DIR.mkdir(parents=True, exist_ok=True)

    features_path = LOCAL_DATA_DIR / 'training_features.json'
    features_path.write_text(json.dumps(samples, indent=None))

    encoders_path = LOCAL_DATA_DIR / 'label_encoders.json'
    encoders_path.write_text(json.dumps(encoders, indent=2))

    # Stats
    from collections import Counter
    bucket_counts = Counter(s['label'] for s in samples)
    year_counts = Counter(s['year'] for s in samples)
    bucket_names = {-1: 'early', 0: 'on_time', 1: 'minor', 2: 'significant', 3: 'severe'}

    print(f"\n  Total samples: {len(samples)}")
    print("  Label distribution:")
    for bucket in sorted(bucket_counts.keys()):
        count = bucket_counts[bucket]
        pct = count / len(samples) * 100
        print(f"    {bucket_names.get(bucket, bucket)}: {count} ({pct:.1f}%)")

    print("  Year distribution:")
    for year in sorted(year_counts.keys()):
        count = year_counts[year]
        print(f"    {year}: {count} ({'TRAIN' if year < 2024 else 'TEST'})")

    print(f"  Label encoders: {len(encoders['carriers'])} carriers, "
          f"{len(encoders['origins'])} origins, {len(encoders['destinations'])} destinations")

    print(f"\nSaved to {features_path}")
    print(f"Encoders saved to {encoders_path}")


def main():
    """PySpark entry point (for EMR)."""
    run()


if __name__ == '__main__':
    run()
