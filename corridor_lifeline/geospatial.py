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


def geometry_points(geometry):
    """Flatten only bounded display geometries, never infer new geometry."""
    kind=geometry.get('type')
    depth={'Point':0,'MultiPoint':1,'LineString':1,'MultiLineString':2,'Polygon':2,'MultiPolygon':3}.get(kind)
    if depth is None: raise ValueError('Unsupported display geometry')
    result=[]
    def visit(value,level):
        if not isinstance(value,(list,tuple)):raise ValueError('Malformed display geometry')
        if level==0:
            if len(value)<2 or not point(value[0],value[1]) or not all(type(v) in (int,float) and math.isfinite(v) for v in value):raise ValueError('Invalid coordinate')
            result.append(value)
            if len(result)>60000:raise ValueError('Display geometry is too large')
        else:
            if len(value)>60000:raise ValueError('Display geometry is too large')
            for child in value:visit(child,level-1)
    visit(geometry.get('coordinates'),depth)
    if not result:raise ValueError('Empty display geometry')
    return result


def in_view(geometry, west, east, south, north):
    coords=geometry_points(geometry)
    ymin,ymax=min(p[1] for p in coords),max(p[1] for p in coords)
    if ymax<south or ymin>north:return False
    intervals=[(west,east)] if west<=east else [(west,180),(-180,east)]
    xs=[p[0] for p in coords];ranges=[(min(xs),max(xs))]
    if max(xs)-min(xs)>180:
        if geometry['type'] in ('Polygon','MultiPolygon'):
            return True  # Conservative display culling; never an exposure test.
        ranges=[(min(x for x in xs if x>=0),180),(-180,max(x for x in xs if x<0))]
    return any(a<=d and c<=b for a,b in ranges for c,d in intervals)


def features(service, west=-180, east=180, south=-90, north=90, at=None, limit=500):
    requested = timestamp(at) if at is not None else datetime.now(timezone.utc)
    if requested is None:
        raise ValueError('Forecast time must be a timezone-aware ISO timestamp')
    network = service.domain.network()
    monitor = service.monitor.status()  # Cached read only; no provider collection.
    weather = monitor.get('weather') or {}
    global_context = service.global_intelligence.status()
    catalogue = global_context['events']
    australian_weather = global_context['australia']
    hazards = service.hazard_intelligence.status()
    operations = service.open_operations.status()
    news = service.news_intelligence.status()
    with service.lock:
        sources = copy.deepcopy(service.source_state)
    result, invalid = [], 0
    layers = [dict(id=key, name=name, source=source, coverage=coverage, notice=notice,
                   available=True, configured=True, status='available', count=0, total_count=0)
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
    canonical_event_ids={str(f['properties'].get('id')) for f in catalogue.get('features', [])}
    for event in sources.get('evidence', []):
        if str(event.get('id')) in canonical_event_ids:
            continue
        if 'lat' not in event and 'lon' not in event:
            continue
        observed = timestamp(event.get('observed_at'))
        age = (datetime.now(timezone.utc)-observed).total_seconds()/3600 if observed else None
        maximum = event.get('max_age_hours')
        status = 'unknown' if age is None or type(maximum) not in (int,float) or not math.isfinite(maximum) or maximum<=0 or age < -5/60 else 'current' if age<=maximum else 'stale'
        if status=='current':
            retrieval=timestamp(event.get('retrieved_at') or sources.get('fetched_at'))
            retrieval_age=(datetime.now(timezone.utc)-retrieval).total_seconds() if retrieval else None
            status='unknown' if retrieval_age is None else 'stale' if not -300<=retrieval_age<=1800 or sources.get('status') not in ('ok','partial') else 'current'
        add(event.get('id'), {'type':'Point','coordinates':[event.get('lon'),event.get('lat')]},
            dict(id=event.get('id'), name=event.get('title','Source report'), title=event.get('title'), layer='events',
                 simulated=False, source='USGS earthquake catalogue', source_url=event.get('url'),
                 observed_at=event.get('observed_at'), retrieved_at=event.get('retrieved_at'), status=status))
    known_events={str(f['properties'].get('id')) for f in result if f['properties']['layer']=='events'}
    for item in catalogue.get('features', []):
        if str(item['properties'].get('id')) not in known_events:
            add(item['id'], item['geometry'], copy.deepcopy(item['properties']))
    for dataset, dataset_status, prefix, region in ((weather, monitor.get('status'), 'forecast-', 'West African demo reference points'),
            (australian_weather, australian_weather.get('status'), 'australia-forecast-', 'Australia')):
      for i, site in enumerate(dataset.get('sites', [])):
          hours = [(timestamp(h.get('time')),h) for h in site.get('hours',[]) if isinstance(h,dict)]
          hour = next((h for time,h in hours if time is not None and time <= requested and (requested-time).total_seconds()<3600), None)
          if hour is None:
              continue
          values = {key:hour.get(key) if type(hour.get(key)) in (int,float) and math.isfinite(hour[key]) else None for key in ('rain_mm','wind_kmh','temp_c')}
          add(prefix+str(i), {'type':'Point','coordinates':[site.get('lon'),site.get('lat')]},
              dict(id=prefix+str(i), region=region, state=site.get('state'), name=site.get('name','Forecast point'), layer='weather', simulated=False,
                   source='ECMWF AIFS via Open-Meteo', source_url=dataset.get('request_url') or 'https://open-meteo.com/en/docs/ecmwf-api',
                   retrieved_at=dataset.get('fetched_at'), valid_at=hour.get('time'),
                   status='stale' if dataset_status=='stale' else 'partial' if any(v is None for v in values.values()) else 'forecast',
                   model_run_at=dataset.get('model_run_at'), coordinate_basis='Illustrative reference point, not customer telemetry or a weather station',
                   notice='Point forecast; model initialization is unknown when model_run_at is null. No verified mine impact.', **values))
    extension_layers=[]
    for snapshot in (hazards,operations,news):
        for item in snapshot.get('features',[]):
            try:
                geometry_points(item['geometry'])
                result.append(copy.deepcopy(item))
            except (ValueError,TypeError,KeyError):
                invalid+=1
        extension_layers.extend(copy.deepcopy(snapshot.get('layers',[])))
    # Public-origin deployment must resolve the documented VIC source rights.
    if service.public_origin:
        result=[f for f in result if f.get('properties',{}).get('source_id')!='vic']
    # Keep the small operational/forecast sets visible before capping dense
    # event catalogues. Caps remain explicit and never manufacture coverage.
    result.sort(key=lambda f: {'assets':0,'routes':1,'weather':2,'floods':3,'fires':4,'cyclones':5,'roads':6,'aircraft':7,'events':8,'news':9}.get(f['properties']['layer'],4))
    visible = [f for f in result if in_view(f['geometry'],west,east,south,north)]
    returned = visible[:limit]
    for layer in layers:
        layer['total_count'] = sum(f['properties']['layer']==layer['id'] for f in result)
        layer['count'] = sum(f['properties']['layer']==layer['id'] for f in returned)
        if layer['id']=='events':
            layer.update(status=catalogue.get('status') if catalogue.get('fetched_at') else sources.get('status') or 'not_checked',
                         available=bool(catalogue.get('available') or layer['total_count']), configured=True,
                         retrieved_at=catalogue.get('fetched_at') or sources.get('fetched_at'), source_url=catalogue.get('source_url') or 'https://earthquake.usgs.gov/earthquakes/feed/',
                         coverage=catalogue.get('coverage') or 'Worldwide M2.5+ earthquake catalogue, past 7 days; no cached global retrieval yet.',
                         error=catalogue.get('error'), gaps=catalogue.get('gaps', []))
        if layer['id']=='weather':
            datasets=[(weather,monitor.get('status')),(australian_weather,australian_weather.get('status'))]
            present=[(data,status) for data,status in datasets if data.get('sites')]
            states=[status for _,status in present]
            layer.update(status='stale' if 'stale' in states else 'partial' if 'partial' in states else 'forecast' if states else 'not_checked',
                         available=bool(present), configured=True,
                         retrieved_at=max([data.get('fetched_at') or '' for data,_ in present],default=None),
                         source_url='https://open-meteo.com/en/docs/ecmwf-api',
                         coverage='17 configured Australian reference localities plus 4 illustrative West African demo points; not continuous global weather or telemetry.',
                         gaps=australian_weather.get('gaps', []), error=australian_weather.get('error'))
            if present and not layer['total_count']:
                layer['status']='no_valid_frame'
                layer['notice'] += ' No valid hourly frame for the selected time.'
    for layer in extension_layers:
        layer['total_count']=sum(f['properties']['layer']==layer['id'] for f in result)
        layer['count']=sum(f['properties']['layer']==layer['id'] for f in returned)
        layer['doc_url']=layer.get('doc_url') or layer.get('source_url')
        if service.public_origin and layer['id'] in ('floods','fires'):
            layer['available']=bool(layer['total_count'])
            if not layer['available']:
                layer['status']='limited_coverage'
                layer['permission_notice']='Victoria warning polygons excluded; public-use permission is unresolved.'
            layer['notice']=layer.get('notice','')+' Victoria warning data is excluded here until public-use rights are resolved.'
        layers.append(layer)
    layers.append(dict(id='rail',name='Rail network reference (map tiles)',configured=True,available=True,status='basemap_reference',count=None,total_count=None,source='OpenFreeMap / OpenStreetMap',source_url='https://openfreemap.org/',doc_url='https://openfreemap.org/',coverage='Rail cartography where mapped in vector tiles; detail depends on zoom and source coverage.',notice='Reference geometry only; live rail operating status and closures are not connected.',runtime_required='detailed_vector_basemap'))
    blockers=[
        ('vessels','Vessel positions','No verified free accountless live AIS feed connected. Existing AISStream keys are required; new signups are closed.','https://aisstream.io/documentation.html'),
        ('fleet','Customer fleet','Requires an authorised customer telematics data source; no customer positions are invented.',''),
]
    for identity,name,reason,url in blockers:
        layers.append(dict(id=identity,name=name,available=False,configured=False,status='not_configured',count=0,total_count=0,
                           source='No usable source connection',coverage='No records',requirements=reason,reason=reason,doc_url=url,
                           notice='Unavailable; no positions, closures or events are fabricated.'))
    return {'type':'FeatureCollection','features':returned,'layers':layers,
            'meta':{'returned':len(returned),'total':len(visible),'truncated':len(visible)>limit,'invalid_coordinates':invalid,
                    'scope':'demo','coordinate_dimensions':2,'coordinate_dimensions_notice':'Renderer uses longitude/latitude; provider geometry may retain source altitude','at':requested.isoformat(),'bbox':[west,south,east,north],
                    'spatial_analysis':'display_bbox_only_not_postgis','basemap':'Detailed OpenFreeMap/OpenStreetMap global reference, Natural Earth offline fallback',
                    'global_sources_updated_at':[catalogue.get('fetched_at'),australian_weather.get('fetched_at'),hazards.get('fetched_at'),operations.get('fetched_at'),news.get('fetched_at')],
                    'notice':'Viewport display culling only. No authoritative route exposure, verified closure or tenant isolation is established.'}}
