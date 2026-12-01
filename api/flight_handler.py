"""
GET /api/flight/{id}
Reads from live_scores by flight_id.
Returns all five pillars: delay probs, aircraft, demand, carbon, disruption, congestion.
Returns 404 if flight not in live window.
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
    """Load data — from DynamoDB on AWS, from local JSON files in dev."""
    from lib.config import USE_AWS
    if USE_AWS:
        # Map local JSON filenames to DynamoDB table names + PK fields
        table_map = {'aircraft_intelligence': 'aircraft_intel'}
        pk_map = {'weather_cache': 'airport_iata', 'disruptions': 'route',
                  'carbon': 'route', 'aircraft_intel': 'icao_aircraft_type',
                  'aircraft_intelligence': 'icao_aircraft_type'}
        db_name = table_map.get(name, name)
        return local_store.load_table_data(db_name, pk_field=pk_map.get(name, 'id'))
    path = LOCAL_DATA_DIR / f'{name}.json'
    if path.exists():
        return json.loads(path.read_text())
    return {}


def _get_demand(origin, dest):
    """Fetch demand data from demand_signals table, fallback to placeholder."""
    demand = {'load_factor': 0.78, 'demand_label': 'NORMAL', 'booking_pace': 'steady', 'trend': '+2% YoY', 'placeholder': True}
    from lib.config import USE_AWS
    if USE_AWS:
        try:
            import boto3
            ddb = boto3.resource('dynamodb', region_name='us-east-1')
            table = ddb.Table('demand_signals')
            route_key = f'{origin}-{dest}'
            resp = table.get_item(Key={'route': route_key})
            if 'Item' in resp:
                demand = {k: float(v) if isinstance(v, Decimal) else v for k, v in resp['Item'].items()}
                demand['placeholder'] = False
        except Exception:
            pass
    else:
        # Local dev: try local_store
        demand_data = _load_json('demand_signals')
        route_key = f'{origin}-{dest}'
        if route_key in demand_data:
            item = demand_data[route_key]
            demand = {k: float(v) if isinstance(v, Decimal) else v for k, v in item.items()} if isinstance(item, dict) else demand
            demand['placeholder'] = False
    return demand


def lambda_handler(event, context):
    path_params = event.get('pathParameters') or {}
    flight_id = path_params.get('id', '')

    if not flight_id:
        return {'statusCode': 400, 'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'}, 'body': json.dumps({'error': 'Missing flight ID'})}

    flight = local_store.get_item('live_scores', flight_id, pk_field='flight_id')
    if not flight:
        return {
            'statusCode': 404,
            'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
            'body': json.dumps({'error': 'Flight not found or expired'})
        }

    origin = flight.get('origin_iata', '')

    # Enrich with weather
    weather = _load_json('weather_cache')
    origin_weather = weather.get(origin, {})

    # Enrich with disruption
    disruptions = _load_json('disruptions')
    origin_disruption = disruptions.get(origin, {})

    # Enrich with aircraft intelligence
    aircraft_data = _load_json('aircraft_intelligence')

    # Enrich with carbon
    carbon_data = _load_json('carbon')

    # Read delay probabilities from live_scores record (written by live_scorer)
    delay_probs = flight.get('delay_probabilities', {
        'early': 0.08, 'on_time': 0.35, 'minor': 0.30,
        'significant': 0.18, 'severe': 0.09,
    })
    risk_level = flight.get('risk_level', 'MEDIUM')
    delay_risk_pct = flight.get('delay_risk_pct', 35)

    # NOTAM hard-override
    notam_override = False
    if isinstance(origin_disruption, dict) and float(origin_disruption.get('disruption_score', 0)) >= 0.5:
        risk_level = 'HIGH'
        notam_override = True

    # Build explanation (template-based, no GROQ)
    explanation_parts = []
    if isinstance(origin_weather, dict) and float(origin_weather.get('wind_speed_knots', 0)) > 15:
        explanation_parts.append(f"Wind at {origin}: {origin_weather['wind_speed_knots']}kt")
    if notam_override:
        desc = origin_disruption.get('description', 'Active NOTAM') if isinstance(origin_disruption, dict) else 'Active NOTAM'
        explanation_parts.append(f"NOTAM override active: {desc}")
    if not explanation_parts:
        explanation_parts.append("No significant risk factors detected")

    response = {
        'flight_id': flight_id,
        'callsign': flight.get('callsign', ''),
        'origin_iata': origin,
        'latitude': flight.get('latitude'),
        'longitude': flight.get('longitude'),
        'altitude_m': flight.get('altitude_m'),
        'velocity_knots': flight.get('velocity_knots'),
        'heading': flight.get('heading'),
        'on_ground': flight.get('on_ground', False),
        'timestamp': flight.get('timestamp', ''),

        # Pillar 1: Delay prediction
        'delay': {
            'probabilities': delay_probs,
            'risk_level': risk_level,
            'delay_risk_pct': delay_risk_pct,
            'notam_override': notam_override,
            'explanation': '. '.join(explanation_parts),
        },

        # Pillar 2: Disruption
        'disruption': origin_disruption if isinstance(origin_disruption, dict) else {},

        # Pillar 3: Aircraft
        'aircraft': {
            'icao_type': flight.get('icao_aircraft_type', 'unknown'),
            'info': {},  # Will be populated when we have aircraft type per flight
        },

        # Pillar 4: Demand
        'demand': _get_demand(origin, flight.get('destination_iata', '')),

        # Pillar 5: Carbon
        'carbon': {},

        # Congestion
        'congestion': {
            'origin': {},
            'destination': {},
        },

        # Weather
        'weather': origin_weather if isinstance(origin_weather, dict) else {},
    }

    # Find matching carbon route
    for route_key, carbon in carbon_data.items():
        if route_key.startswith(origin + '-'):
            response['carbon'] = carbon
            break

    return {
        'statusCode': 200,
        'headers': {'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'},
        'body': json.dumps(response, cls=DecimalEncoder)
    }
