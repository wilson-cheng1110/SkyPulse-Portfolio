"""Real HTTP contract checks for the credential-free synthetic demo."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

import pytest


@pytest.fixture(scope='module')
def demo_url():
    root = Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    # Deliberately set AWS true: offline adapter must override it before imports.
    env = dict(os.environ, USE_AWS='true')
    process = subprocess.Popen([sys.executable, 'lib/lambda_local.py', '--port', str(port)],
                               cwd=root, env=env, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    url = f'http://127.0.0.1:{port}'
    try:
        for _ in range(100):
            try:
                with urllib.request.urlopen(url + '/api/status', timeout=1):
                    break
            except urllib.error.URLError:
                if process.poll() is not None:
                    pytest.fail('Local demo exited before ready')
                time.sleep(.1)
        else:
            pytest.fail('Local demo did not become ready')
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)


def read(url, path):
    with urllib.request.urlopen(url + path, timeout=5) as response:
        return json.load(response)


def test_demo_overrides_cloud_mode(demo_url):
    data = read(demo_url, '/api/status')
    assert data['mode'] == 'synthetic'
    assert data['authentication_required'] is False


def test_departure_search_and_journey(demo_url):
    flights = read(demo_url, '/api/journey')['flights']
    assert len(flights) == 4
    assert all(f['synthetic'] for f in flights)
    data = read(demo_url, '/api/journey/flight/SP101')
    assert data['data_mode'] == 'synthetic'
    assert data['flight']['destination'] == 'NRT'
    assert len(data['timeline']) >= 6
    assert data['ground_transport']['options']
    detail = read(demo_url, '/api/flight/SP101')
    assert detail['delay']['delay_risk_pct'] == data['delay_risk']['delay_risk_pct']


def test_arrival_journey(demo_url):
    flights = read(demo_url, '/api/journey?type=arrival')['flights']
    data = read(demo_url, '/api/journey/flight/' + flights[0]['flight_no'])
    assert data['is_arrival'] is True
    assert data['timeline']


@pytest.mark.parametrize('path', ['/api/summary', '/api/congestion', '/api/aircraft',
                                '/api/carbon/HKG-NRT', '/api/demand/HKG-NRT',
                                '/api/flight/SP101'])
def test_supporting_api(demo_url, path):
    assert read(demo_url, path)


def test_unknown_flight_is_404(demo_url):
    with pytest.raises(urllib.error.HTTPError) as error:
        read(demo_url, '/api/journey/flight/SP999')
    assert error.value.code == 404


@pytest.mark.parametrize('path', ['/', '/journey.html', '/dashboard.html', '/aircraft.html'])
def test_linked_pages(demo_url, path):
    with urllib.request.urlopen(demo_url + path) as response:
        assert response.status == 200
        assert b'<html' in response.read()
