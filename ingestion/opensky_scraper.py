"""
OpenSky Scraper
Fetches active flights from OpenSky REST API for monitored airports.
Writes positions to live_scores. EventBridge: every 5 min.
Rate limit: 400 credits/day anonymous, 4000 with account.

Only queries top-20 HKG-connected airports per invocation to stay
within the 120s Lambda timeout. Pearl River Delta airports (HKG, CAN,
SZX, MFM) are merged into a single large bounding box to avoid
redundant queries over shared airspace.

OpenSky state vector indices:
  0=icao24, 1=callsign, 2=origin_country, 3=time_position,
  4=last_contact, 5=longitude, 6=latitude, 7=baro_altitude,
  8=on_ground, 9=velocity, 10=true_track, 11=vertical_rate,
  12=sensors, 13=geo_altitude, 14=squawk, 15=spi, 16=position_source
"""
import sys
import time
import json
import logging
import requests
from datetime import datetime, timezone

sys.path.insert(0, str(__import__('pathlib').Path(__file__).parent.parent))
from lib.config import get_secret, get_monitored_airports
from lib import local_store

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
if not logger.handlers:
    logger.addHandler(logging.StreamHandler())

TABLE_NAME = 'live_scores'
OPENSKY_API = 'https://opensky-network.org/api'
OPENSKY_AUTH_URL = 'https://auth.opensky-network.org/auth/realms/opensky-network/protocol/openid-connect/token'
MS_TO_KNOTS = 1.94384
BBOX_RADIUS_DEG = 1.5  # ~150km radius around each airport
HTTP_TIMEOUT = 10       # seconds — applies to every outbound request

# Top 20 HKG-connected airports by traffic volume (AAPA 2024 data).
# PRD cluster (HKG/CAN/SZX/MFM) is queried as one merged bbox.
# This keeps total queries <= 17, well within the 120s Lambda timeout.
HKG_PRIORITY_IATAS = [
    # Pearl River Delta — merged into one bbox query
    'HKG', 'CAN', 'SZX', 'MFM',
    # Top APAC destinations from HKG
    'TPE', 'NRT', 'HND', 'ICN', 'SIN', 'BKK',
    'PEK', 'PVG', 'KUL', 'MNL', 'SGN', 'CGK',
    'DEL', 'BOM', 'SYD', 'DXB',
]
PRD_IATAS = {'HKG', 'CAN', 'SZX', 'MFM'}

_token_cache = {'token': None, 'expires': 0}


def _get_oauth_token(client_id, client_secret):
    """Exchange client credentials for OAuth2 bearer token.

    Returns the token string on success, or None on failure (the caller
    should fall back to anonymous access).
    """
    now = time.time()
    if _token_cache['token'] and _token_cache['expires'] > now + 60:
        return _token_cache['token']

    try:
        resp = requests.post(OPENSKY_AUTH_URL, data={
            'grant_type': 'client_credentials',
            'client_id': client_id,
            'client_secret': client_secret,
        }, timeout=HTTP_TIMEOUT)
        if resp.status_code == 200:
            data = resp.json()
            _token_cache['token'] = data['access_token']
            _token_cache['expires'] = now + data.get('expires_in', 300)
            return _token_cache['token']
        else:
            logger.warning("OAuth failed (HTTP %d), falling back to anonymous",
                           resp.status_code)
            return None
    except requests.RequestException as e:
        logger.warning("OAuth error: %s — falling back to anonymous", e)
        return None


def fetch_flights_bbox(lat, lon, token=None, *, radius_deg=BBOX_RADIUS_DEG):
    """Fetch all aircraft within bounding box around a point.

    Uses a single retry on transient failure (no exponential back-off
    on 429 — we simply skip the airport to avoid blowing the Lambda
    timeout).
    """
    params = {
        'lamin': lat - radius_deg,
        'lamax': lat + radius_deg,
        'lomin': lon - radius_deg,
        'lomax': lon + radius_deg,
    }
    headers = {}
    if token:
        headers['Authorization'] = f'Bearer {token}'

    for attempt in range(2):          # at most 1 retry
        try:
            resp = requests.get(f'{OPENSKY_API}/states/all', params=params,
                                headers=headers, timeout=HTTP_TIMEOUT)
            if resp.status_code == 429:
                logger.warning("Rate limited by OpenSky — skipping bbox (%s,%s)",
                               lat, lon)
                return []
            if resp.status_code == 200:
                data = resp.json()
                return data.get('states', []) or []
            else:
                logger.warning("HTTP %d for bbox (%s,%s)", resp.status_code,
                               lat, lon)
                return []
        except requests.RequestException as e:
            if attempt == 0:
                logger.info("Retrying bbox (%s,%s) after error: %s", lat, lon, e)
                time.sleep(1)
            else:
                logger.error("Failed bbox (%s,%s) after 2 attempts: %s",
                             lat, lon, e)
                return []
    return []


def _build_prd_bbox(airports_by_iata):
    """Return a merged bbox centre + radius covering the Pearl River Delta."""
    prd = [airports_by_iata[i] for i in PRD_IATAS if i in airports_by_iata]
    if not prd:
        return None
    lats = [a['lat'] for a in prd]
    lons = [a['lon'] for a in prd]
    centre_lat = (min(lats) + max(lats)) / 2
    centre_lon = (min(lons) + max(lons)) / 2
    # Radius must cover the cluster span plus the normal per-airport radius
    radius = max((max(lats) - min(lats)) / 2,
                 (max(lons) - min(lons)) / 2) + BBOX_RADIUS_DEG
    return centre_lat, centre_lon, radius


def parse_state_vector(sv, airport_iata):
    """Parse OpenSky flat array into structured flight record."""
    if not sv or len(sv) < 17:
        return None

    icao24 = sv[0]
    callsign = (sv[1] or '').strip()
    lon = sv[5]
    lat = sv[6]
    altitude = sv[7] or sv[13]  # baro or geo
    on_ground = sv[8]
    velocity = sv[9]
    heading = sv[10]
    vertical_rate = sv[11]

    if not callsign or lat is None or lon is None:
        return None

    now = datetime.now(timezone.utc)

    return {
        'flight_id': f'{callsign}_{now.strftime("%Y%m%d")}',
        'icao24': icao24,
        'callsign': callsign,
        'origin_iata': airport_iata,
        'latitude': round(lat, 4),
        'longitude': round(lon, 4),
        'altitude_m': round(altitude, 0) if altitude else None,
        'on_ground': on_ground,
        'velocity_knots': round(velocity * MS_TO_KNOTS, 1) if velocity else None,
        'heading': round(heading, 1) if heading else None,
        'vertical_rate_ms': round(vertical_rate, 1) if vertical_rate else None,
        'last_contact': sv[4],
        'dep_time': now.isoformat(),
        'timestamp': now.isoformat(),
        'ttl': int(now.timestamp()) + 90,  # 90s TTL
    }


def run():
    """Main scraper — fetch flights around top HKG-connected airports."""
    start = time.time()
    logger.info("OpenSky scraper starting")

    # --- Auth ---------------------------------------------------------
    secret = get_secret('skypulse/opensky')
    client_id = secret.get('clientId')
    client_secret = secret.get('clientSecret')

    token = None
    if client_id and client_secret:
        token = _get_oauth_token(client_id, client_secret)
        if token:
            logger.info("Authenticated with OpenSky OAuth2")
        else:
            logger.info("Using anonymous access (OAuth failed)")
    else:
        logger.info("No OpenSky credentials configured, using anonymous access")

    # --- Select airports ----------------------------------------------
    all_airports = get_monitored_airports()
    airports_by_iata = {a['iata']: a for a in all_airports}

    # Filter to priority set only
    priority = [airports_by_iata[i] for i in HKG_PRIORITY_IATAS
                if i in airports_by_iata]
    logger.info("Querying %d priority airports (of %d monitored)",
                len(priority), len(all_airports))

    total_flights = 0
    seen_icao24 = set()
    queried = 0

    # --- PRD merged bbox (HKG/CAN/SZX/MFM as one query) --------------
    prd_bbox = _build_prd_bbox(airports_by_iata)
    if prd_bbox:
        centre_lat, centre_lon, radius = prd_bbox
        logger.info("PRD cluster bbox: centre=(%.2f,%.2f) radius=%.2f deg",
                     centre_lat, centre_lon, radius)
        states = fetch_flights_bbox(centre_lat, centre_lon, token,
                                    radius_deg=radius)
        queried += 1
        count = 0
        for sv in states:
            icao24 = sv[0] if sv else None
            if not icao24 or icao24 in seen_icao24:
                continue
            seen_icao24.add(icao24)
            flight = parse_state_vector(sv, 'HKG')  # attribute to HKG
            if flight:
                local_store.put_item(TABLE_NAME, flight, pk_field='flight_id')
                count += 1
        logger.info("PRD cluster: %d aircraft", count)
        total_flights += count

    # --- Individual non-PRD airports ----------------------------------
    for airport in priority:
        if airport['iata'] in PRD_IATAS:
            continue  # already covered by merged bbox

        elapsed = time.time() - start
        if elapsed > 100:  # leave 20s safety buffer before 120s timeout
            logger.warning("Approaching timeout (%.0fs elapsed), stopping "
                           "after %d airports", elapsed, queried)
            break

        iata = airport['iata']
        states = fetch_flights_bbox(airport['lat'], airport['lon'], token)
        queried += 1

        count = 0
        for sv in states:
            icao24 = sv[0] if sv else None
            if not icao24 or icao24 in seen_icao24:
                continue
            seen_icao24.add(icao24)

            flight = parse_state_vector(sv, iata)
            if flight:
                local_store.put_item(TABLE_NAME, flight, pk_field='flight_id')
                count += 1

        if count > 0:
            logger.info("%s: %d aircraft", iata, count)
        total_flights += count
        time.sleep(0.5)  # rate limit courtesy

    elapsed = time.time() - start
    logger.info("Done: %d unique aircraft, %d bbox queries, %.1fs elapsed",
                total_flights, queried, elapsed)


def lambda_handler(event, context):
    run()
    return {'statusCode': 200, 'body': json.dumps({'message': 'ok'})}


if __name__ == '__main__':
    run()
