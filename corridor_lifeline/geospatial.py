"""Read-only GeoJSON display queries. Not authoritative PostGIS exposure analysis."""
import copy
import math
from datetime import datetime, timezone


def timestamp(value):
    try:
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return parsed if parsed.tzinfo is not None else None
    except (AttributeError, ValueError, TypeError):
        return None


def point(lon, lat):
    return (type(lon) in (int, float) and type(lat) in (int, float) and
            math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90)


def in_view(geometry, west, east, south, north):
    coords = [geometry['coordinates']] if geometry['type'] == 'Point' else geometry['coordinates']
    ymin, ymax = min(p[1] for p in coords), max(p[1] for p in coords)
    if ymax < south or ymin > north:
        return False
    intervals = [(west, east)] if west <= east else [(west, 180), (-180, east)]
    # Conservative bounding boxes only. Crossing the antimeridian is split for
    # viewport culling; no route/hazard intersection or distance is inferred.
    xs = [p[0] for p in coords]
    ranges = [(min(xs), max(xs))]
    if max(xs)-min(xs) > 180:
        ranges = [(min(x for x in xs if x >= 0), 180), (-180, max(x for x in xs if x < 0))]
    return any(a <= d and c <= b for a, b in ranges for c, d in intervals)


def features(service, west=-180, east=180, south=-90, north=90, at=None, limit=500):
    requested = timestamp(at) if at is not None else datetime.now(timezone.utc)
    if requested is None:
        raise ValueError('Forecast time must be a timezone-aware ISO timestamp')
    network = service.domain.network()
    monitor = service.monitor.status()  # Cached read only; no provider collection.
    weather = monitor.get('weather') or {}
    with service.lock:
        sources = copy.deepcopy(service.source_state)
    result, invalid = [], 0
    layers = [dict(id=key, name=name, source=source, coverage=coverage, notice=notice,
                   available=True, status='available', count=0, total_count=0)
              for key, name, source, coverage, notice in [
                  ('assets', 'Mining and logistics assets', 'AtlasIQ fictional demonstration seed', 'Four fictional West African locations', 'Synthetic assets; no customer telemetry.'),
                  ('routes', 'Supply corridors', 'AtlasIQ fictional demonstration seed', 'Schematic demonstration routes', 'Synthetic routes; not surveyed road geometry or closure evidence.'),
                  ('events', 'Earthquake reports', 'USGS earthquake catalogue', 'Cached source reports only', 'Earthquake reports do not establish mine impact.'),
                  ('weather', 'Point forecasts', 'ECMWF AIFS via Open-Meteo', 'Four illustrative reference points, hourly forecasts', 'Forecast values at points; not hazard polygons, observations or mine telemetry.')]]

    def add(identity, geometry, props):
        nonlocal invalid
        coords = [geometry['coordinates']] if geometry['type'] == 'Point' else geometry['coordinates']
        if (not isinstance(identity, (str,int)) or isinstance(identity,bool) or
                not coords or (geometry['type']=='LineString' and len(coords)<2) or
                not all(isinstance(p,(list,tuple)) and len(p)>=2 and point(p[0],p[1]) and
                        all(type(v) in (int,float) and math.isfinite(v) for v in p) for p in coords)):
            invalid += 1
            return
        geometry = dict(geometry, coordinates=list(coords[0][:2]) if geometry['type']=='Point' else [list(p[:2]) for p in coords])
        result.append({'type':'Feature', 'id':identity, 'geometry':geometry, 'properties':props})

    for asset in network.get('assets', []):
        add(asset['id'], {'type':'Point','coordinates':[asset.get('lon'),asset.get('lat')]},
            dict(id=asset['id'], key=asset['key'], name=asset['name'], kind=asset.get('type'), layer='assets',
                 simulated=True, source=asset['source'], status='synthetic', retrieved_at=asset.get('updated_at')))
    for route in network.get('routes', []):
        add(route['id'], {'type':'LineString','coordinates':route.get('coordinates',[])},
            dict(id=route['id'], key=route['key'], name=route['name'], layer='routes', simulated=True,
                 source=route['source'], status='synthetic', geometry_kind=route.get('geometry_kind'), retrieved_at=route.get('updated_at')))
    for event in sources.get('evidence', []):
        if 'lat' not in event and 'lon' not in event:
            continue
        observed = timestamp(event.get('observed_at'))
        age = (datetime.now(timezone.utc)-observed).total_seconds()/3600 if observed else None
        maximum = event.get('max_age_hours')
        status = 'unknown' if age is None or type(maximum) not in (int,float) or not math.isfinite(maximum) or maximum<=0 or age < -5/60 else 'current' if age<=maximum else 'stale'
        add(event.get('id'), {'type':'Point','coordinates':[event.get('lon'),event.get('lat')]},
            dict(id=event.get('id'), name=event.get('title','Source report'), title=event.get('title'), layer='events',
                 simulated=False, source='USGS earthquake catalogue', source_url=event.get('url'),
                 observed_at=event.get('observed_at'), retrieved_at=event.get('retrieved_at'), status=status))
    for i, site in enumerate(weather.get('sites', [])):
        hours = [(timestamp(h.get('time')),h) for h in site.get('hours',[]) if isinstance(h,dict)]
        hour = next((h for time,h in hours if time is not None and time <= requested and (requested-time).total_seconds()<3600), None)
        if hour is None:
            continue
        values = {key:hour.get(key) if type(hour.get(key)) in (int,float) and math.isfinite(hour[key]) else None for key in ('rain_mm','wind_kmh','temp_c')}
        add('forecast-'+str(i), {'type':'Point','coordinates':[site.get('lon'),site.get('lat')]},
            dict(id='forecast-'+str(i), name=site.get('name','Forecast point'), layer='weather', simulated=False,
                 source='ECMWF AIFS via Open-Meteo', source_url=weather.get('request_url') or 'https://open-meteo.com/en/docs/ecmwf-api',
                 retrieved_at=weather.get('fetched_at'), valid_at=hour.get('time'),
                 status='stale' if monitor.get('status')=='stale' else 'partial' if any(v is None for v in values.values()) else 'forecast',
                 model_run_at=weather.get('model_run_at'), coordinate_basis='Illustrative reference point, not customer telemetry or a weather station',
                 notice='Point forecast; model initialization is unknown when model_run_at is null. No verified mine impact.', **values))
    visible = [f for f in result if in_view(f['geometry'],west,east,south,north)]
    returned = visible[:limit]
    for layer in layers:
        layer['total_count'] = sum(f['properties']['layer']==layer['id'] for f in result)
        layer['count'] = sum(f['properties']['layer']==layer['id'] for f in returned)
        if layer['id'] in ('events','weather'):
            layer['status'] = (monitor.get('status') if layer['id']=='weather' else sources.get('status')) or 'not_fetched'
            layer['available'] = layer['total_count'] > 0
            layer['retrieved_at'] = weather.get('fetched_at') if layer['id']=='weather' else sources.get('fetched_at')
            layer['source_url'] = 'https://open-meteo.com/en/docs/ecmwf-api' if layer['id']=='weather' else 'https://earthquake.usgs.gov/earthquakes/feed/'
            if layer['id']=='weather' and weather.get('sites') and not layer['total_count']:
                layer['status'] = 'no_valid_frame'
                layer['notice'] += ' No valid hourly frame for the selected time.'
    for identity,name in [('floods','Flood polygons'),('fires','Fire perimeters'),('cyclones','Cyclone warnings'),('roads','Verified roads'),('rail','Verified rail'),('vessels','Vessels'),('aircraft','Aircraft'),('fleet','Customer fleet'),('news','Geopolitical events')]:
        layers.append(dict(id=identity,name=name,available=False,status='unavailable',count=0,total_count=0,
                           source='No authorised integration configured',coverage='No records',notice='Unavailable; no locations or geometry are fabricated.'))
    return {'type':'FeatureCollection','features':returned,'layers':layers,
            'meta':{'returned':len(returned),'total':len(visible),'truncated':len(visible)>limit,'invalid_coordinates':invalid,
                    'scope':'demo','coordinate_dimensions':2,'at':requested.isoformat(),'bbox':[west,south,east,north],
                    'spatial_analysis':'display_bbox_only_not_postgis','basemap':'Natural Earth public-domain coarse reference',
                    'notice':'Viewport display culling only. No authoritative route exposure, verified closure or tenant isolation is established.'}}
