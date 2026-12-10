import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch
from corridor_lifeline.geospatial import features, in_view
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.api_v1 import create_app, dispatch


class GeospatialTests(unittest.TestCase):
    def test_provenance_bounds_limits_and_missing_layers(self):
        with tempfile.TemporaryDirectory() as directory:
            service=MiningService(directory)
            try:
                with patch('urllib.request.urlopen', side_effect=AssertionError('No network allowed')):
                    world=features(service)
                self.assertEqual(len(world['features']),6)
                self.assertTrue(all(f['properties']['simulated'] for f in world['features']))
                self.assertEqual(world['meta']['spatial_analysis'],'display_bbox_only_not_postgis')
                self.assertFalse(next(l for l in world['layers'] if l['id']=='vessels')['available'])
                local=features(service,west=-5.7,east=-5.5,south=7.1,north=7.3,limit=1)
                self.assertEqual(len(local['features']),1)
                self.assertTrue(local['meta']['truncated'])
                self.assertTrue(all(f['properties']['source'] for f in local['features']))
                empty=features(service,west=100,east=101,south=-30,north=-29)
                self.assertEqual(empty['features'],[])
                self.assertIsNone(service._live_agents)
            finally:service.close()

    def test_forecast_frames_nulls_and_stale_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            service=MiningService(directory)
            try:
                snapshot={'status':'stale','weather':{'fetched_at':'2020-01-01T00:00:00+00:00','sites':[
                    {'name':'Reference point','lon':-5,'lat':7,'hours':[{'time':'2020-01-01T00:00:00+00:00','rain_mm':None,'wind_kmh':12,'temp_c':30}]}]}}
                with patch.object(service.monitor,'status',return_value=snapshot):
                    data=features(service,at='2020-01-01T00:30:00+00:00')
                    weather=[f for f in data['features'] if f['properties']['layer']=='weather'][0]
                    self.assertIsNone(weather['properties']['rain_mm'])
                    self.assertEqual(weather['properties']['status'],'stale')
                    self.assertEqual(weather['properties']['valid_at'],'2020-01-01T00:00:00+00:00')
                    missing=features(service,at='2020-01-01T02:00:00+00:00')
                    self.assertEqual(next(l for l in missing['layers'] if l['id']=='weather')['status'],'no_valid_frame')
            finally:service.close()

    def test_antimeridian_and_malformed_coordinates(self):
        self.assertTrue(in_view({'type':'LineString','coordinates':[[170,0],[175,0],[-175,0],[-170,0]]},169,171,-5,5))
        self.assertTrue(in_view({'type':'Point','coordinates':[179,0]},170,-170,-10,10))
        self.assertFalse(in_view({'type':'Point','coordinates':[0,0]},170,-170,-10,10))
        self.assertFalse(in_view({'type':'LineString','coordinates':[[179,0],[-179,0]]},-10,10,-5,5))
        with tempfile.TemporaryDirectory() as directory:
            service=MiningService(directory)
            try:
                network=service.domain.network(); network['assets'][0]['lat']=float('nan')
                with patch.object(service.domain,'network',return_value=network):
                    self.assertEqual(features(service)['meta']['invalid_coordinates'],1)
                network=service.domain.network(); network['routes'][0]['coordinates'][0].append(float('nan'))
                with patch.object(service.domain,'network',return_value=network):
                    self.assertEqual(features(service)['meta']['invalid_coordinates'],1)
                service.source_state={'status':'ok','evidence':[{'id':'test','title':'Unverified point','lat':7,'lon':-5,'observed_at':None,'url':'https://earthquake.usgs.gov/'}]}
                data=features(service)
                event=next(f for f in data['features'] if f['properties']['layer']=='events')
                self.assertEqual(event['properties']['status'],'unknown')
            finally:service.close()

    def test_api_query_validation_and_auth(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as directory:
            service=MiningService(directory)
            try:
                app=create_app(service); base='/api/v1/geospatial/features'
                self.assertEqual(TestClient(app).get(base).status_code,403)
                for query in ('?west=NaN','?east=181','?south=20&north=10','?limit=2001','?at=2020-01-01','?at=bad'):
                    self.assertEqual(dispatch(app,'GET',base+query,{})[1],422,query)
                result,status=dispatch(app,'GET',base+'?west=170&east=-170&limit=1',{})
                self.assertEqual(status,200);self.assertEqual(result['features'],[])
            finally:service.close()
