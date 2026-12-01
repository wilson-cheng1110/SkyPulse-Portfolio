"""
Job 6: Demand Forecast
GBTRegressor on monthly pax data. Features: hist_avg_load_same_week,
days_before_departure, season_index, competing_flights, fuel_price_index, event_flag.
Depends on Job 2 (historical_stats) for avg_load_factor.
Target: RMSE < 0.08.
Output: s3://skypulse-models/demand_gbt/, DynamoDB demand_signals

Local mode: trains XGBoost regressor on synthetic demand data derived from
AviationStack + IATA APAC load factor estimates.
"""
import sys
import json
import time
import math
import random
import numpy as np
from pathlib import Path
from datetime import datetime, timezone, timedelta

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib.config import DATA_DIR, LOCAL_DATA_DIR
from lib import local_store

DEMAND_FEATURES = [
    'hist_avg_load_same_week',
    'days_before_departure',
    'season_index',
    'competing_flights',
    'fuel_price_index',
    'event_flag',
    'distance_km',
    'is_weekend',
]

# APAC seasonality: Feb high (CNY), Apr high (Songkran/Easter), Oct high (Golden Week)
SEASON_INDEX = {1: 0.9, 2: 1.1, 3: 0.9, 4: 1.0, 5: 0.9, 6: 1.0,
                7: 1.2, 8: 1.2, 9: 0.9, 10: 1.1, 11: 0.8, 12: 1.2}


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


def generate_demand_data(route_stats, events, n_samples=20000):
    """Generate synthetic demand samples based on route stats."""
    rng = random.Random(42)
    samples = []
    routes = list(route_stats.keys())

    for _ in range(n_samples):
        route = rng.choice(routes)
        rs = route_stats[route]
        base_load = rs.get('avg_load_factor', 0.80)

        # Random date in 2023-2024
        year = rng.choice([2023, 2024])
        month = rng.randint(1, 12)
        day = rng.randint(1, 28)
        date_str = f"{year}-{month:02d}-{day:02d}"
        dt = datetime(year, month, day)

        # Features
        hist_avg = base_load + rng.gauss(0, 0.03)
        days_before = rng.randint(0, 90)
        season = SEASON_INDEX.get(month, 1.0)
        competing = rng.randint(2, 15)
        fuel_price = rng.uniform(0.7, 1.5)  # Relative index
        is_weekend = 1 if dt.weekday() >= 5 else 0
        distance = rs.get('distance_km', 2000)

        # Event flag
        event_flag = 0
        for evt in events:
            if evt.get('start', '') <= date_str <= evt.get('end', ''):
                codes = evt.get('iata_codes', [])
                if not codes or rs['origin'] in codes or rs['destination'] in codes:
                    event_flag = 1
                    break

        # Deterministic load factor (label)
        load = base_load
        load *= season
        load += (0.02 if is_weekend else 0)
        load += (0.05 if event_flag else 0)
        load -= days_before * 0.001  # Further out = less certainty
        load -= competing * 0.003  # More competition = lower fill
        load *= (1.0 - (fuel_price - 1.0) * 0.05)  # Higher fuel = slightly lower demand
        load += rng.gauss(0, 0.02)  # Noise
        load = max(0.3, min(0.99, load))

        samples.append({
            'features': [
                round(hist_avg, 3), days_before, round(season, 2),
                competing, round(fuel_price, 2), event_flag,
                round(distance, 0), is_weekend,
            ],
            'label': round(load, 4),
            'route': route,
            'year': year,
        })

    return samples


def train_demand_model(samples):
    """Train XGBoost regressor for demand prediction."""
    import xgboost as xgb
    from sklearn.metrics import mean_squared_error, mean_absolute_error, r2_score

    X = np.array([s['features'] for s in samples], dtype=np.float64)
    y = np.array([s['label'] for s in samples], dtype=np.float64)
    years = np.array([s['year'] for s in samples])

    # Time split
    train_mask = years < 2024
    test_mask = years >= 2024
    X_train, y_train = X[train_mask], y[train_mask]
    X_test, y_test = X[test_mask], y[test_mask]

    print(f"  Train: {len(X_train)}, Test: {len(X_test)}")

    # Check GPU
    try:
        import torch
        device = 'cuda' if torch.cuda.is_available() else 'cpu'
    except ImportError:
        device = 'cpu'

    model = xgb.XGBRegressor(
        n_jobs=2,  # Bound local training CPU use; avoid machine-wide oversubscription.
        n_estimators=300,
        max_depth=5,
        learning_rate=0.05,
        subsample=0.8,
        colsample_bytree=0.8,
        device=device,
        tree_method='hist',
        random_state=42,
    )

    t0 = time.time()
    model.fit(X_train, y_train, eval_set=[(X_test, y_test)], verbose=False)
    train_time = time.time() - t0
    print(f"  Training: {train_time:.1f}s on {device}")

    y_pred = model.predict(X_test)
    rmse = math.sqrt(mean_squared_error(y_test, y_pred))
    mae = mean_absolute_error(y_test, y_pred)
    r2 = r2_score(y_test, y_pred)

    print(f"\n  RMSE:  {rmse:.4f}  (target: < 0.08)")
    print(f"  MAE:   {mae:.4f}")
    print(f"  R2:    {r2:.4f}")
    print(f"  Target met: {'YES' if rmse < 0.08 else 'NO'}")

    # Feature importance
    importances = dict(zip(DEMAND_FEATURES, [round(float(v), 4) for v in model.feature_importances_]))
    print("\n  Feature importance:")
    for name, imp in sorted(importances.items(), key=lambda x: -x[1]):
        print(f"    {name:30s} {imp:.4f}")

    metrics = {
        'rmse': round(rmse, 4),
        'mae': round(mae, 4),
        'r2': round(r2, 4),
        'train_samples': int(len(X_train)),
        'test_samples': int(len(X_test)),
        'train_time': round(train_time, 1),
        'feature_importance': importances,
    }

    return model, metrics


def generate_demand_signals(route_stats, events, model):
    """Generate current demand signals for all monitored routes."""
    now = datetime.now(timezone.utc)
    signals = {}

    for route, rs in route_stats.items():
        base_load = rs.get('avg_load_factor', 0.80)
        month = now.month
        season = SEASON_INDEX.get(month, 1.0)
        is_weekend = 1 if now.weekday() >= 5 else 0
        distance = rs.get('distance_km', 2000)

        # Event check
        today = now.strftime('%Y-%m-%d')
        event_flag = 0
        for evt in events:
            if evt.get('start', '') <= today <= evt.get('end', ''):
                codes = evt.get('iata_codes', [])
                if not codes or rs['origin'] in codes or rs.get('destination', '') in codes:
                    event_flag = 1
                    break

        # Predict for 0, 7, 14, 30 days out
        predictions = {}
        for days in [0, 7, 14, 30]:
            features = [base_load, days, season, 8, 1.1, event_flag, distance, is_weekend]
            pred = float(model.predict(np.array([features]))[0])
            pred = max(0.3, min(0.99, pred))
            predictions[f'day_{days}'] = round(pred, 3)

        current_load = predictions['day_0']
        trend = predictions['day_0'] - predictions['day_30']

        if current_load > 0.90:
            demand_label = 'FULL'
        elif current_load > 0.80:
            demand_label = 'BUSY'
        elif current_load > 0.60:
            demand_label = 'NORMAL'
        else:
            demand_label = 'EMPTY'

        signals[route] = {
            'route': route,
            'origin': rs['origin'],
            'destination': rs['destination'],
            'current_load_factor': current_load,
            'demand_label': demand_label,
            'booking_pace': predictions,
            'trend': round(trend, 3),
            'trend_direction': 'rising' if trend > 0.02 else ('falling' if trend < -0.02 else 'stable'),
            'event_active': bool(event_flag),
            'season_index': season,
            'timestamp': now.isoformat(),
            'ttl': int(now.timestamp()) + 172800,  # 48h TTL
        }

    return signals


def run():
    """Main demand forecast pipeline."""
    print("Running demand forecast...")

    route_stats = _load_json('route_stats')
    if not route_stats:
        print("  ERROR: Run Job 2 (historical_stats) first")
        return

    events = _load_events()

    # Generate training data and train
    print(f"  Generating demand training data...")
    samples = generate_demand_data(route_stats, events)

    model, metrics = train_demand_model(samples)

    # Generate current demand signals
    signals = generate_demand_signals(route_stats, events, model)

    # Save
    LOCAL_DATA_DIR.mkdir(parents=True, exist_ok=True)

    import joblib
    model_path = LOCAL_DATA_DIR / 'demand_gbt_model.pkl'
    joblib.dump(model, model_path)

    metrics_path = LOCAL_DATA_DIR / 'demand_metrics.json'
    metrics_path.write_text(json.dumps(metrics, indent=2, default=str))

    signals_path = LOCAL_DATA_DIR / 'demand_signals.json'
    signals_path.write_text(json.dumps(signals, indent=2, default=str))

    # Summary
    full = sum(1 for s in signals.values() if s['demand_label'] == 'FULL')
    busy = sum(1 for s in signals.values() if s['demand_label'] == 'BUSY')
    normal = sum(1 for s in signals.values() if s['demand_label'] == 'NORMAL')
    empty = sum(1 for s in signals.values() if s['demand_label'] == 'EMPTY')

    print(f"\n  Demand signals: {len(signals)} routes")
    print(f"    FULL: {full}, BUSY: {busy}, NORMAL: {normal}, EMPTY: {empty}")

    rising = sum(1 for s in signals.values() if s['trend_direction'] == 'rising')
    print(f"    Rising trend: {rising}")

    # Top demand routes
    top = sorted(signals.values(), key=lambda x: -x['current_load_factor'])[:5]
    print("\n  Highest demand routes:")
    for s in top:
        print(f"    {s['route']}: load={s['current_load_factor']:.1%} {s['demand_label']} "
              f"trend={s['trend_direction']}")

    print(f"\nSaved model to {model_path}")
    print(f"Saved signals to {signals_path}")


def main():
    """PySpark entry point."""
    run()


if __name__ == '__main__':
    run()
