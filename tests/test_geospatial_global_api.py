import copy
import json
import tempfile
import unittest
from datetime import datetime,timezone
from unittest.mock import patch
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.api_v1 import create_app,dispatch
from corridor_lifeline.geospatial import features


class GlobalMapAPITests(unittest.TestCase):
    def test_cached_global_australian_features_and_canonical_precedence(self):
        with tempfile.TemporaryDirectory() as directory:
            service=MiningService(directory)
            try:
                now=datetime.now(timezone.utc).replace(minute=0,second=0,microsecond=0).isoformat()
                snapshot=service.global_intelligence.status()
                event={'type':'Feature','id':'usgs:record','geometry':{'type':'Point','coordinates':[140,-21]},
                       'properties':{'id':'record','layer':'events','name':'Provider fixture','status':'stale','source':'USGS','observed_at':now}}
                snapshot['events'].update(features=[event],status='stale',available=True,fetched_at=now)
                snapshot['australia'].update(status='ok',available=True,fetched_at=now,sites=[{'name':'Perth','lat':-31.95,'lon':115.86,'hours':[{'time':now,'rain_mm':None,'temp_c':20,'wind_kmh':10}]}])
                service.source_state={'status':'ok','fetched_at':now,'evidence':[{'id':'record','lat':-20,'lon':130,'observed_at':now,'max_age_hours':168,'title':'Old record'}]}
                with patch.object(service.global_intelligence,'status',return_value=snapshot):
                    data=features(service,at=now)
                    records=[f for f in data['features'] if f['properties'].get('id')=='record']
                    self.assertEqual(len(records),1)
                    self.assertEqual(records[0]['geometry']['coordinates'],[140,-21])
                    self.assertEqual(records[0]['properties']['status'],'stale')
                    au=features(service,west=112,east=154,south=-45,north=-10,at=now)
                    forecasts=[f for f in au['features'] if f['properties']['layer']=='weather']
                    self.assertEqual(len(forecasts),1)
                    self.assertEqual(forecasts[0]['properties']['region'],'Australia')
                    self.assertIsNone(forecasts[0]['properties']['rain_mm'])
                    empty=features(service,west=1,east=2,south=1,north=2,at=now)
                    self.assertEqual(empty['features'],[])
                    self.assertTrue(next(l for l in empty['layers'] if l['id']=='weather')['configured'])
            finally:service.close()

    def test_source_routes_auth_strict_refresh_and_compact_health(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as directory:
            service=MiningService(directory)
            try:
                app=create_app(service);path='/api/v1/geospatial/sources'
                self.assertEqual(TestClient(app).get(path).status_code,403)
                result,status=dispatch(app,'GET',path,{})
                self.assertEqual(status,200);self.assertNotIn('sites',result['australia']);self.assertNotIn('features',result['events'])
                self.assertFalse(result['enabled']);self.assertIsNone(service._live_agents)
                headers={'content-type':'application/json'}
                for body in ({'events':'yes'},{'events':False,'australia':False},{'events':True,'url':'http://localhost'}):
                    self.assertEqual(dispatch(app,'POST',path,headers,json.dumps(body).encode())[1],422)
                snapshot=service.global_intelligence.status()
                with patch.object(service.global_intelligence,'refresh',return_value=snapshot) as refresh:
                    result,status=dispatch(app,'POST',path,headers,b'{"events":true,"australia":false}')
                    self.assertEqual(status,202);refresh.assert_called_once_with(events=True,australia=False)
                    self.assertEqual(result['australia']['cached_hour_count'],0)
            finally:service.close()
