"""
Weather Scraper
Fetches current + 3h forecast for monitored airports from OpenWeatherMap.
Extracts: wind_speed_knots, visibility_metres, precipitation_mm_3h, temperature_celsius.
Writes to weather_cache (10-min TTL). EventBridge: every 10 min.
Rate limit: 1000 calls/day (20 airports x 6/hr = 120/hr = 2880/day — need to batch).
"""
import sys
import time
import json
import requests
from datetime import datetime, timezone

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))
from lib.config import get_secret, get_monitored_airports
from lib import local_store

TABLE_NAME = 'weather_cache'
OWM_BASE = 'https://api.openweathermap.org/data/2.5/weather'
MS_TO_KNOTS = 1.94384


def fetch_weather(airport, api_key):
    """Fetch current weather for a single airport."""
    params = {
        'lat': airport['lat'],
        'lon': airport['lon'],
        'appid': api_key,
        'units': 'metric',
    }

    for attempt in range(3):
        try:
            resp = requests.get(OWM_BASE, params=params, timeout=10)
            if resp.status_code == 429:
                wait = 2 ** attempt
                print(f"  Rate limited, waiting {wait}s...")
                time.sleep(wait)
                continue
            resp.raise_for_status()
            return resp.json()
        except requests.RequestException as e:
            if attempt < 2:
                time.sleep(2 ** attempt)
            else:
                print(f"  Failed after 3 attempts: {e}")
                return None


def parse_weather(raw, airport):
    """Extract SkyPulse weather features from OWM response."""
    if not raw:
        return None

    wind = raw.get('wind', {})
    main = raw.get('main', {})
    rain = raw.get('rain', {})
    snow = raw.get('snow', {})

    wind_speed_ms = wind.get('speed', 0)
    visibility_raw = raw.get('visibility', 10000)
    precip_rain = rain.get('3h', rain.get('1h', 0))
    precip_snow = snow.get('3h', snow.get('1h', 0))

    now = datetime.now(timezone.utc)

    return {
        'airport_iata': airport['iata'],
        'timestamp': now.isoformat(),
        'wind_speed_knots': round(wind_speed_ms * MS_TO_KNOTS, 1),
        'wind_deg': wind.get('deg', 0),
        'wind_gust_knots': round(wind.get('gust', 0) * MS_TO_KNOTS, 1),
        'visibility_metres': min(visibility_raw, 10000),
        'precipitation_mm_3h': round(precip_rain + precip_snow, 1),
        'temperature_celsius': round(main.get('temp', 15), 1),
        'humidity_pct': main.get('humidity', 50),
        'pressure_hpa': main.get('pressure', 1013),
        'conditions': raw.get('weather', [{}])[0].get('main', 'Clear'),
        'description': raw.get('weather', [{}])[0].get('description', ''),
        'destination_weather_risk': _compute_weather_risk(
            wind_speed_ms * MS_TO_KNOTS,
            visibility_raw,
            precip_rain + precip_snow,
            main.get('temp', 15),
        ),
        'ttl': int(now.timestamp()) + 600,  # 10-min TTL
    }


def _compute_weather_risk(wind_knots, visibility_m, precip_mm, temp_c):
    """
    Compute a 0.0-1.0 weather risk score.
    Used as destination_weather_risk feature in the GBT model.
    """
    risk = 0.0

    # Wind risk (>25kt single runway, >35kt ground stop risk)
    if wind_knots > 35:
        risk += 0.4
    elif wind_knots > 25:
        risk += 0.25
    elif wind_knots > 15:
        risk += 0.1

    # Visibility risk (<800m Cat II/III only)
    if visibility_m < 800:
        risk += 0.3
    elif visibility_m < 1500:
        risk += 0.15
    elif visibility_m < 5000:
        risk += 0.05

    # Precipitation risk
    if precip_mm > 10:
        risk += 0.2
    elif precip_mm > 3:
        risk += 0.1
    elif precip_mm > 0:
        risk += 0.05

    # Temperature extremes (de-icing or performance limits)
    if temp_c < -10 or temp_c > 40:
        risk += 0.15
    elif temp_c < 2 and precip_mm > 0:
        risk += 0.1  # De-icing conditions

    return round(min(risk, 1.0), 2)


def run():
    """Main scraper loop — fetch weather for all monitored airports."""
    secret = get_secret('skypulse/openweathermap')
    api_key = secret.get('api_key')
    if not api_key:
        print("ERROR: OpenWeatherMap API key not found")
        return

    airports = get_monitored_airports()
    print(f"Fetching weather for {len(airports)} airports...")

    success = 0
    for airport in airports:
        iata = airport['iata']
        raw = fetch_weather(airport, api_key)
        if raw:
            parsed = parse_weather(raw, airport)
            if parsed:
                local_store.put_item(TABLE_NAME, parsed, pk_field='airport_iata')
                wind = parsed['wind_speed_knots']
                vis = parsed['visibility_metres']
                temp = parsed['temperature_celsius']
                risk = parsed['destination_weather_risk']
                print(f"  {iata}: {temp}°C, wind {wind}kt, vis {vis}m, risk={risk}")
                success += 1
        time.sleep(0.2)  # Rate limit courtesy

    print(f"Done: {success}/{len(airports)} airports updated")


def lambda_handler(event, context):
    run()
    return {'statusCode': 200, 'body': json.dumps({'message': 'ok'})}


if __name__ == '__main__':
    run()
