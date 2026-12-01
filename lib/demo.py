"""Original, deterministic synthetic inputs. No external service or model outputs.

These invented scenarios exercise the normal API enrichment and journey logic.
They are not flight schedules, measured statistics, or trained predictions.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROVENANCE = 'Original synthetic SkyPulse portfolio scenario; not operational data'


def flights(arrival=False):
    now = datetime.now(timezone(timedelta(hours=8)))
    entries = [('SP101', 'NRT', 4), ('SP103', 'NRT', 6),
               ('SP201', 'SIN', 5), ('SP301', 'LHR', 7)]
    return [dict(flight_no=no.replace('SP', 'SA') if arrival else no,
                 carrier='SP', time=(now + timedelta(hours=hours)).strftime('%H:%M'),
                 status='Scheduled', terminal='Terminal 1', codeshares=[],
                 **({'origin': dest, 'baggage': '7', 'hall': 'A'} if arrival
                    else {'destination': dest, 'gate': str(20 + hours), 'aisle': 'A'}),
                 synthetic=True) for no, dest, hours in entries]


def seed(directory):
    """Write only into the isolated demo directory, never overwrite user datasets."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    carbon, demand, stats, scores = {}, {}, {}, {}
    for i, (dest, distance) in enumerate([('NRT', 2960), ('SIN', 2560), ('LHR', 9640)]):
        route = f'HKG-{dest}'
        carbon[route] = dict(route=route, distance_km=distance,
                             co2_equivalent_kg=round(distance * .09),
                             vs_route_avg_pct=0, km_equivalent=distance, synthetic=True)
        demand[route] = dict(route=route, load_factor=.7 + i * .05,
                            demand_label='NORMAL', booking_pace='synthetic',
                            trend='Scenario only', synthetic=True)
        stats[route] = dict(route=route, delay_rate=.2 + .05 * i,
                           avg_delay_min=12 + i * 3, p90_delay_min=45, synthetic=True)
    for f in flights():
        scores[f['flight_no']] = dict(flight_id=f['flight_no'], callsign=f['flight_no'],
            origin_iata='HKG', destination_iata=f['destination'], icao_aircraft_type='A320',
            latitude=22.308, longitude=113.918, heading=90, altitude_m=0,
            timestamp=datetime.now(timezone.utc).isoformat(), synthetic=True)
    outputs = dict(carbon=carbon, demand_signals=demand, route_stats=stats,
                   live_scores=scores, disruptions={}, airport_congestion={},
                   weather_cache={'HKG': dict(temperature_celsius=25, wind_speed_knots=8,
                       conditions='Synthetic fair-weather scenario', destination_weather_risk=.1)},
                   aircraft_intelligence={'A320': dict(icao_aircraft_type='A320',
                       manufacturer='Airbus', model='A320', name='A320 scenario', family='A320', avg_seats=160,
                       aircraft_age_years=8, fuel_burn_per_km=3,
                       mechanical_delay_rate_pct=2, synthetic=True)})
    for name, value in outputs.items():
        (directory / f'{name}.json').write_text(json.dumps(value, indent=2), encoding='utf-8')
    return outputs


def road_route(origin_lat, origin_lon, dest_lat, dest_lon):
    return dict(distance_km=36, duration_min=40, duration_minutes=40,
                origin_lat=origin_lat, origin_lon=origin_lon,
                geometry={'type': 'LineString', 'coordinates':
                          [[origin_lon, origin_lat], [dest_lon, dest_lat]]}, synthetic=True)
