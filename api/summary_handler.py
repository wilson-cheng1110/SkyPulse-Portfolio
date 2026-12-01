"""
GET /api/summary
Reads route_stats, airline_stats, demand_signals, carbon from local store.
Returns JSON array for dashboard table (Part A).
"""
import sys
import json
from pathlib import Path
from decimal import Decimal

sys.path.insert(0, str(Path(__file__).parent.parent))
from lib import local_store
from lib.config import LOCAL_DATA_DIR


class DecimalEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, Decimal):
            return float(o)
        return super().default(o)


def _load_json(name):
    from lib.config import USE_AWS
    if USE_AWS:
        table_map = {'aircraft_intelligence': 'aircraft_intel'}
        pk_map = {'weather_cache': 'airport_iata', 'disruptions': 'route',
                  'carbon': 'route', 'aircraft_intelligence': 'icao_aircraft_type'}
        db_name = table_map.get(name, name)
        return local_store.load_table_data(db_name, pk_field=pk_map.get(name, 'id'))
    path = LOCAL_DATA_DIR / f'{name}.json'
    if path.exists():
        return json.loads(path.read_text())
    return {}


def _to_float(val, default=0):
    """Convert Decimal or any numeric to float."""
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


_demand_cache = {}


def _get_aircraft_mech_risk(route_flights, aircraft_data):
    """Look up mech_delay_rate_pct from aircraft_data for the aircraft types on this route."""
    if not route_flights or not aircraft_data:
        return 3.0
    risks = []
    for f in route_flights:
        ac_type = f.get('icao_aircraft_type', '')
        if ac_type and ac_type in aircraft_data:
            ac_info = aircraft_data[ac_type]
            if isinstance(ac_info, dict):
                risk = ac_info.get('mech_delay_rate_pct', ac_info.get('mechanical_delay_rate_pct'))
                if risk is not None:
                    risks.append(_to_float(risk, 3.0))
    return round(sum(risks) / len(risks), 2) if risks else 3.0


def _get_route_demand(route_key):
    """Fetch demand data for a route, with caching. Fallback to placeholder."""
    if route_key in _demand_cache:
        return _demand_cache[route_key]
    demand = {'load_factor': 0.78, 'demand_label': 'NORMAL', 'booking_pace': 'steady', 'trend': '+2% YoY', 'placeholder': True}
    from lib.config import USE_AWS
    if USE_AWS:
        try:
            import boto3
            ddb = boto3.resource('dynamodb', region_name='us-east-1')
            table = ddb.Table('demand_signals')
            resp = table.get_item(Key={'route': route_key})
            if 'Item' in resp:
                demand = {k: float(v) if isinstance(v, Decimal) else v for k, v in resp['Item'].items()}
                demand['placeholder'] = False
        except Exception:
            pass
    else:
        demand_data = _load_json('demand_signals')
        if route_key in demand_data:
            item = demand_data[route_key]
            if isinstance(item, dict):
                demand = {k: float(v) if isinstance(v, Decimal) else v for k, v in item.items()}
                demand['placeholder'] = False
    _demand_cache[route_key] = demand
    return demand


def lambda_handler(event, context):
    # Load all data sources
    carbon_data = _load_json('carbon')
    aircraft_data = _load_json('aircraft_intelligence')
    live_scores = local_store.scan('live_scores')
    disruptions_data = _load_json('disruptions')
    weather_data = _load_json('weather_cache')

    # Build summary per route
    summary = []
    for route_key, carbon in carbon_data.items():
        origin, dest = route_key.split('-') if '-' in route_key else (route_key, '')

        # Find worst disruption: check route-level (from job4), then airport-level
        route_disruption = disruptions_data.get(route_key, {})
        origin_disruption = disruptions_data.get(origin, {})
        dest_disruption = disruptions_data.get(dest, {})
        candidates = [route_disruption, origin_disruption, dest_disruption]
        worst_disruption = max(candidates, key=lambda d: d.get('disruption_score', 0) if isinstance(d, dict) else 0)

        # Count flights on this route (match both origin and destination)
        route_flights = [f for f in live_scores
                         if f.get('origin_iata') == origin and f.get('destination_iata') == dest]

        # Weather risk for origin
        origin_weather = weather_data.get(origin, {})

        # Mock delay risk (will be real once model is trained)
        weather_risk = _to_float(origin_weather.get('destination_weather_risk', 0)) if isinstance(origin_weather, dict) else 0
        disruption_score = _to_float(worst_disruption.get('disruption_score', 0)) if isinstance(worst_disruption, dict) else 0

        # Congestion factor: more flights = higher base risk
        flight_count = len(route_flights)
        congestion_factor = min(0.3, flight_count / 200)

        # Distance factor: long-haul has higher base risk
        dist = _to_float(carbon.get('distance_km', 0))
        distance_factor = 0.1 if dist > 6000 else 0.05 if dist > 3000 else 0

        delay_risk_pct = min(95, int(15 + weather_risk * 40 + disruption_score * 35
                                     + congestion_factor * 30 + distance_factor * 20))
        if delay_risk_pct > 60:
            risk_level = 'HIGH'
        elif delay_risk_pct > 35:
            risk_level = 'MEDIUM'
        else:
            risk_level = 'LOW'

        summary.append({
            'route': route_key,
            'origin': origin,
            'destination': dest,
            'delay_risk_pct': delay_risk_pct,
            'risk_level': risk_level,
            'disruption': worst_disruption.get('severity', 'none') if isinstance(worst_disruption, dict) else 'none',
            'disruption_description': worst_disruption.get('description', '') if isinstance(worst_disruption, dict) else '',
            'aircraft_mech_risk_pct': _get_aircraft_mech_risk(route_flights, aircraft_data),
            'demand_label': _get_route_demand(route_key).get('demand_label', 'NORMAL'),
            'demand_load_factor': _get_route_demand(route_key).get('load_factor', 0.78),
            'demand_placeholder': _get_route_demand(route_key).get('placeholder', True),
            'co2_per_seat_kg': _to_float(carbon.get('co2_equivalent_kg', 0)),
            'distance_km': _to_float(carbon.get('distance_km', 0)),
            'active_flights': len(route_flights),
            'origin_weather': {
                'temp': origin_weather.get('temperature_celsius', 'N/A') if isinstance(origin_weather, dict) else 'N/A',
                'wind': origin_weather.get('wind_speed_knots', 'N/A') if isinstance(origin_weather, dict) else 'N/A',
                'conditions': origin_weather.get('conditions', 'N/A') if isinstance(origin_weather, dict) else 'N/A',
            },
        })

    # Sort by delay risk descending
    summary.sort(key=lambda x: x['delay_risk_pct'], reverse=True)

    return {
        'statusCode': 200,
        'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
        'body': json.dumps(summary, cls=DecimalEncoder)
    }


if __name__ == '__main__':
    result = lambda_handler({}, None)
    print(json.dumps(json.loads(result['body']), indent=2)[:2000])
