"""Opt-in background point forecasts; no verified mine telemetry or incident detection."""
import copy
from datetime import datetime, timezone, timedelta
import json
import math
import os
from pathlib import Path
import threading
import time
from urllib.parse import urlencode
from urllib.request import urlopen
from .weather import ANALYST_FIELDS, MODEL, SOURCE, UNITS, NATIONAL_SITES, series

SITES = (
    {'name': 'Demo mine', 'lat': 7.2, 'lon': -5.6},
    {'name': 'Regional depot', 'lat': 6.1, 'lon': -4.7},
    {'name': 'Coastal supplier', 'lat': 5.3, 'lon': -4.0},
    {'name': 'Alternative depot', 'lat': 6.0, 'lon': -6.5},
)
MAX_BYTES = 250000
AUSTRALIA_SITES = tuple(dict(name=name, state=state, lat=lat, lon=lon)
                        for name, state, lat, lon in NATIONAL_SITES)


def utcnow():
    return datetime.now(timezone.utc)


def fetch_weather():
    return _fetch_points(SITES, MAX_BYTES)


def fetch_australia_weather():
    """Separate national coverage; does not mutate the four mining forecasts."""
    result = _fetch_points(AUSTRALIA_SITES, 1_200_000)
    result['coverage'] = '17 Australian reference localities across all states/territories; point forecasts, not continuous hazard coverage or site telemetry.'
    return result


def _fetch_points(sites, max_bytes):
    now = utcnow()
    result = {'status': 'unavailable', 'fetched_at': now.isoformat(), 'model': MODEL,
              'source_url': SOURCE, 'model_run_at': None, 'sites': [], 'error': None,
              'fetched_at_basis': 'Request started; not observation or model initialization time',
              'temporal_resolution': 'Hourly API interpolation from native 6-hour AIFS output',
              'precipitation_period': 'Preceding hour total; not instantaneous rain rate',
              'coverage': 'Real model point forecasts at illustrative coordinates; not verified mine telemetry, flooding or road status',
              'service_use': 'Evaluation prototype; commercial API licence not configured'}
    try:
        query = urlencode({'latitude': ','.join(str(s['lat']) for s in sites),
                           'longitude': ','.join(str(s['lon']) for s in sites),
                           'hourly': ','.join([k for k in UNITS if k != 'time'] + list(ANALYST_FIELDS)),
                           'forecast_hours': 48, 'models': 'ecmwf_aifs025_single', 'timezone': 'GMT'})
        result['request_url'] = 'https://api.open-meteo.com/v1/forecast?' + query
        with urlopen(result['request_url'], timeout=10) as response:
            raw = response.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise ValueError('Oversize response')
        rows = json.loads(raw)
        if not isinstance(rows, list) or len(rows) != len(sites):
            raise ValueError('Missing sites')
        parsed = [series(row, site, now) for row, site in zip(rows, sites)]
        fields = ['temp_c', 'rain_mm', 'wind_kmh'] + [f[0] for f in ANALYST_FIELDS.values()]
        missing = any(h[field] is None for s in parsed for h in s['hours'] for field in fields)
        result.update(sites=parsed, status='partial' if missing else 'ok',
                      error='Some forecast measurements are unavailable.' if missing else None)
    except (ValueError, OSError, TypeError, KeyError, IndexError, OverflowError):
        result['error'] = 'AIFS point forecast could not be fetched or validated.'
    return result


def _timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed if parsed.tzinfo is not None else None
    except (AttributeError, TypeError, ValueError):
        return None


def _valid_snapshot(weather):
    if not isinstance(weather, dict) or _timestamp(weather.get('fetched_at')) is None:
        return False
    sites = weather.get('sites')
    return (isinstance(sites, list) and bool(sites) and all(
        isinstance(site, dict) and isinstance(site.get('hours'), list) and bool(site['hours']) and
        all(isinstance(hour, dict) and _timestamp(hour.get('time')) is not None for hour in site['hours'])
        for site in sites))


def _current_forecast_coverage(weather, now):
    """Require a current hourly frame at every point, independently of fetch age.

    Retained 48-hour series naturally start in the past. Ageing only their first
    frame incorrectly expires the whole series while current frames still exist.
    This checks forecast validity, not observations or model initialization.
    Missing current hours remain a gap even if distant endpoints span now.
    """
    sites = weather.get('sites')
    if not isinstance(sites, list) or not sites:
        return False
    for site in sites:
        hours = site.get('hours') if isinstance(site, dict) else None
        if not isinstance(hours, list) or not hours:
            return False
        times = [_timestamp(hour.get('time')) if isinstance(hour, dict) else None
                 for hour in hours]
        if any(value is None for value in times):
            return False
        # Preserve the existing one-hour validity/five-minute clock tolerance,
        # applying it to available current frames rather than the oldest frame.
        if not any(-300 <= (now - value).total_seconds() <= 3600 for value in times):
            return False
    return True


class Monitor:
    def __init__(self, path, fetch_fn=None, interval_seconds=900):
        if isinstance(interval_seconds, bool) or not isinstance(interval_seconds, (int, float)) or not math.isfinite(interval_seconds) or interval_seconds <= 0:
            raise ValueError('Monitor interval must be finite and positive')
        self.path = Path(path)
        self.fetch_fn = fetch_fn or fetch_weather
        self.interval_seconds = interval_seconds
        self.condition = threading.Condition()
        self.enabled = False
        self.closed = False
        self.thread = None
        self.due = None
        self.next_check_at = None
        self.checking = False
        self.weather = None
        self.history = []
        self.last_check_at = None
        self.error = None
        try:
            saved = json.loads(self.path.read_text())
            candidate = saved.get('weather')
            if candidate is not None and not _valid_snapshot(candidate):
                raise ValueError('Malformed saved weather snapshot')
            self.weather = candidate
            self.history = saved.get('history', [])[-24:] if isinstance(saved.get('history'), list) else []
            self.last_check_at = saved.get('last_check_at')
            self.error = saved.get('error')
        except FileNotFoundError:
            pass
        except (ValueError, OSError, TypeError, AttributeError):
            self.error = 'Saved monitoring state unavailable; enable monitoring for a new check.'

    def start(self):
        with self.condition:
            if self.closed:
                raise ValueError('Monitor is stopped')
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, name='AtlasIQ-mining-weather', daemon=True)
                self.thread.start()
        return self.status()

    def configure(self, enabled):
        if not isinstance(enabled, bool):
            raise ValueError('enabled must be a boolean')
        self.start()
        with self.condition:
            changed = self.enabled != enabled
            self.enabled = enabled
            if not enabled:
                self.due = None
                self.next_check_at = None
            elif changed:
                self.due = time.monotonic()
                self.next_check_at = utcnow().isoformat()
            self.condition.notify_all()
        return self.status()

    def status(self):
        with self.condition:
            weather = copy.deepcopy(self.weather)
            now = utcnow()
            stale = False
            if weather:
                retrieved = _timestamp(weather.get('fetched_at'))
                retrieval_current = (retrieved is not None and
                                     -300 <= (now - retrieved).total_seconds() <= 3600)
                stale = (bool(self.error) or not retrieval_current or
                         not _current_forecast_coverage(weather, now))
                if stale:
                    weather['status'] = 'stale'
                    weather['freshness_notice'] = 'Retrieval is stale, current forecast hours are missing, or the latest check failed. Original source timestamps preserved.'
            state = ('checking' if self.checking else 'stale' if stale else
                     weather.get('status', 'unavailable') if weather else
                     'error' if self.error else 'not_checked')
            return {'enabled': self.enabled, 'interval_seconds': self.interval_seconds,
                    'last_check_at': self.last_check_at, 'next_check_at': self.next_check_at,
                    'status': state, 'weather': weather, 'history': copy.deepcopy(self.history),
                    'freshness_basis': 'Retrieval age and current hourly forecast coverage; not observation freshness or verified model initialization.',
                    'error': self.error, 'restart_policy': 'Monitoring is disabled after restart; enable explicitly.',
                    'notice': 'Weather checks run while this server is running; no verified mine impact, road closure or AI monitoring implied.'}

    def _persist(self):
        payload = {'enabled': False, 'weather': self.weather, 'history': self.history,
                   'last_check_at': self.last_check_at, 'error': self.error}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + '.tmp')
        try:
            with temporary.open('w') as output:
                json.dump(payload, output, allow_nan=False)
                output.flush()
                os.fsync(output.fileno())
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def _run(self):
        while True:
            with self.condition:
                while not self.closed:
                    if self.enabled and self.due is not None:
                        delay = self.due - time.monotonic()
                        if delay <= 0:
                            break
                        self.condition.wait(delay)
                    else:
                        self.condition.wait()
                if self.closed:
                    return
                self.checking = True
                self.next_check_at = None
            started = utcnow().isoformat()
            try:
                result = self.fetch_fn()
                if not _valid_snapshot(result) or result.get('status') not in ('ok', 'partial'):
                    raise ValueError('No usable forecast')
                json.dumps(result, allow_nan=False)
                failure = None
            except Exception:
                result = None
                failure = 'Latest weather check failed; no current all-clear is available.'
            with self.condition:
                self.checking = False
                self.last_check_at = started
                self.error = failure
                if result is not None:
                    self.weather = copy.deepcopy(result)
                self.history.append({'checked_at': started, 'status': result['status'] if result else 'error',
                                     'source_fetched_at': result.get('fetched_at') if result else None,
                                     'site_count': len(result.get('sites', [])) if result else 0})
                self.history = self.history[-24:]
                if self.enabled:
                    self.due = time.monotonic() + self.interval_seconds
                    self.next_check_at = (utcnow() + timedelta(seconds=self.interval_seconds)).isoformat()
                try:
                    self._persist()
                except (OSError, ValueError, TypeError):
                    self.error = 'Monitoring state could not be saved. Latest check may not survive restart.'
                self.condition.notify_all()

    def stop(self):
        with self.condition:
            self.enabled = False
            self.closed = True
            self.due = None
            self.next_check_at = None
            self.condition.notify_all()
            thread = self.thread
        if thread and thread is not threading.current_thread():
            thread.join(timeout=11)
