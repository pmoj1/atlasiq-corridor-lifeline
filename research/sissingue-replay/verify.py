"""Verify evidence gaps and the separate illustrative input contract, offline."""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent

def verify():
    daily = list(csv.DictReader((ROOT / 'mine_daily_rainfall_missing.csv').open()))
    assert len(daily) == 122
    assert all(r['rainfall_mm'] == '' and r['replay_eligible'] == 'false' for r in daily)
    sites = json.loads((ROOT / 'sites_and_route.geojson').read_text())
    assert len(sites['features']) == 3
    assert all(f['geometry'] is None for f in sites['features'])
    incidents = list(csv.DictReader((ROOT / 'incident_timeline.csv').open()))
    assert all(not r['incident_date'] and not r['source_available_time'] for r in incidents)
    assert all(r['replay_eligible'] == 'false' for r in incidents)
    inputs = list(csv.DictReader((ROOT / 'illustrative_inputs.csv').open()))
    assert set(inputs[0]) == {'step', 'rainfall_mm', 'status'}
    assert all(r['status'] == 'SIMULATED' for r in inputs)
    rain = [float(r['rainfall_mm']) for r in inputs]
    first = next(i for i in range(3, len(rain)+1) if sum(rain[i-3:i]) >= 60)
    assert first == 5
    regional = list(csv.DictReader((ROOT / 'daily_rainfall.csv').open()))
    assert len(regional) == 122 and all(r['available_at'] == '' and r['replay_eligible'] == 'false' for r in regional)
    values = [float(r['rainfall_mm']) for r in regional]
    assert not any(sum(values[i-3:i]) >= 60 for i in range(3, len(values)+1))
    assert round(sum(float(r['rainfall_mm']) for r in regional if r['date'].startswith('2023-08')),2) == 74.54
    outcome = json.loads((ROOT / 'outcomes.json').read_text())
    assert outcome['weather_only_loss_usd'] is None and outcome['proven_savings_usd'] is None
    print('PASS: 122 missing daily records remain blank; 3 unknown geometries remain null; incident times unknown; simulated inputs separate; first illustrative trigger step 5; no savings claim.')

if __name__ == '__main__':
    verify()
