"""
Local Flask dev server that routes to API handlers.
Mimics API Gateway + Lambda for local development.

Usage: python lib/lambda_local.py
Serves on http://localhost:5000
Also serves frontend static files from frontend/
"""
import sys
import json
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

# The local adapter is deliberately offline by default. --live opts into public APIs.
DEMO = '--live' not in sys.argv
if DEMO:
    os.environ['USE_AWS'] = 'false'
    os.environ['SKYPULSE_DATA_DIR'] = str(Path(__file__).parent.parent / 'local_data' / 'demo')

from flask import Flask, request, jsonify, send_from_directory

# Import handlers
from api import summary_handler, flight_handler, congestion_handler
from api import demand_handler, carbon_handler, auth_handler, replay_handler
from api import disruption_handler
from api import journey_handler

if DEMO:
    from lib import demo
    from lib.config import LOCAL_DATA_DIR
    sample = demo.seed(LOCAL_DATA_DIR)
    # Store the same heuristic output that Journey uses; avoid unrelated fallback
    # percentages between the flight API and the planner for one sample flight.
    from datetime import datetime
    for flight in demo.flights():
        risk = journey_handler._compute_delay_risk(
            flight, datetime.now(journey_handler.HKT).strftime('%Y-%m-%d'), False)
        score = sample['live_scores'][flight['flight_no']]
        score.update(delay_risk_pct=risk['delay_risk_pct'], risk_level=risk['risk_level'],
                     delay_probabilities=risk['delay_probabilities'])
    (LOCAL_DATA_DIR / 'live_scores.json').write_text(json.dumps(sample['live_scores']), encoding='utf-8')
    journey_handler._fetch_hkia = lambda date_str, arrival=False: demo.flights(arrival)
    journey_handler._fetch_mtr = lambda: {'down': [], 'up': [], 'synthetic': True}
    journey_handler._fetch_bus_eta = lambda *args: None
    journey_handler._fetch_road_route = demo.road_route

app = Flask(__name__, static_folder=str(Path(__file__).parent.parent / 'frontend'))


@app.route('/api/status')
def api_status():
    return jsonify(mode='synthetic' if DEMO else 'live', authentication_required=not DEMO,
                   provenance=demo.PROVENANCE if DEMO else 'External services; availability varies')


def _invoke(handler, event):
    """Invoke a Lambda handler and return Flask response."""
    result = handler.lambda_handler(event, None)
    status = result.get('statusCode', 200)
    headers = result.get('headers', {})
    body = result.get('body', '{}')
    if DEMO and handler is journey_handler:
        payload = json.loads(body)
        payload['data_mode'] = 'synthetic'
        payload['provenance'] = demo.PROVENANCE
        body = json.dumps(payload)

    response = app.make_response((body, status))
    response.headers['Content-Type'] = 'application/json'
    response.headers['X-SkyPulse-Mode'] = 'synthetic' if DEMO else 'live'
    response.headers['Access-Control-Allow-Origin'] = '*'
    response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
    response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS'
    for k, v in headers.items():
        response.headers[k] = v
    return response


@app.route('/api/summary')
def api_summary():
    return _invoke(summary_handler, {'pathParameters': {}})


@app.route('/api/flight/<flight_id>')
def api_flight(flight_id):
    return _invoke(flight_handler, {'pathParameters': {'id': flight_id}})


@app.route('/api/congestion')
def api_congestion():
    return _invoke(congestion_handler, {'pathParameters': {}})


@app.route('/api/demand/<route>')
def api_demand(route):
    return _invoke(demand_handler, {'pathParameters': {'route': route}})


@app.route('/api/carbon/<route>')
def api_carbon(route):
    return _invoke(carbon_handler, {'pathParameters': {'route': route}})


@app.route('/api/disruption')
def api_disruption_all():
    return _invoke(disruption_handler, {'pathParameters': {}})


@app.route('/api/disruption/<route>')
def api_disruption(route):
    return _invoke(disruption_handler, {'pathParameters': {'route': route}})


@app.route('/api/aircraft')
def api_aircraft():
    """Serve aircraft intelligence JSON directly."""
    from lib.config import LOCAL_DATA_DIR
    path = LOCAL_DATA_DIR / 'aircraft_intelligence.json'
    if path.exists():
        data = json.loads(path.read_text())
        resp = app.make_response(json.dumps(data))
        resp.headers['Content-Type'] = 'application/json'
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp
    return app.make_response(('{}', 404))


@app.route('/api/journey')
def api_journey():
    return _invoke(journey_handler, {
        'queryStringParameters': dict(request.args),
        'pathParameters': {},
    })


@app.route('/api/journey/flight/<flight_no>')
def api_journey_flight(flight_no):
    return _invoke(journey_handler, {
        'queryStringParameters': dict(request.args),
        'pathParameters': {'flight_no': flight_no},
    })


@app.route('/api/auth', methods=['POST', 'OPTIONS'])
def api_auth():
    if request.method == 'OPTIONS':
        resp = app.make_response('')
        resp.headers['Access-Control-Allow-Origin'] = '*'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        resp.headers['Access-Control-Allow-Methods'] = 'POST'
        return resp
    return _invoke(auth_handler, {'body': request.get_data(as_text=True)})


@app.route('/api/admin/replay', methods=['POST', 'OPTIONS'])
def api_replay():
    if DEMO:
        return jsonify(error='Replay is disabled in the offline synthetic demo'), 403
    if request.method == 'OPTIONS':
        resp = app.make_response('')
        resp.headers['Access-Control-Allow-Origin'] = '*'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        return resp
    return _invoke(replay_handler, {'body': request.get_data(as_text=True)})


# Serve frontend static files
@app.route('/')
def index():
    return send_from_directory(app.static_folder, 'index.html')


@app.route('/<path:filename>')
def static_files(filename):
    return send_from_directory(app.static_folder, filename)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=5000)
    parser.add_argument('--live', action='store_true')
    args = parser.parse_args()
    print(f"SkyPulse {'synthetic demo' if DEMO else 'live adapter'}: http://127.0.0.1:{args.port}/")
    app.run(host='127.0.0.1', debug=False, port=args.port)
