import copy
import json
import tempfile
import unittest
from unittest.mock import patch
from corridor_lifeline.api_v1 import create_app, dispatch
from corridor_lifeline.mining_server import MiningService
from corridor_lifeline.geospatial import features, in_view


def polygon():
    return {'type':'Polygon','coordinates':[[[144,-37],[145,-37],[145,-36],[144,-36],[144,-37]],[[144.2,-36.8],[144.3,-36.8],[144.3,-36.7],[144.2,-36.7],[144.2,-36.8]]]}


class FreeFeedIntegrationTests(unittest.TestCase):
    def test_polygon_layers_keep_provenance_holes_and_public_restrictions(self):
        with tempfile.TemporaryDirectory() as directory:
            service=MiningService(directory)
            try:
                item={'type':'Feature','id':'vic-flood','geometry':polygon(),
                      'properties':{'id':'vic-flood','layer':'floods','source_id':'vic','source':'State of Victoria','geometry_role':'official_warning_area','temporal_state':'unknown','observed_at':None,'status':'stale'}}
                snapshot=service.hazard_intelligence.status()
                snapshot['features']=[item];snapshot['layers'][0].update(available=True,status='ok',count=1)
                with patch.object(service.hazard_intelligence,'status',return_value=snapshot):
                    result=features(service,west=143,east=146,south=-38,north=-35,limit=1)
                    self.assertEqual(result['features'][0]['geometry'],polygon())
                    self.assertEqual(result['features'][0]['properties']['temporal_state'],'unknown')
                    self.assertEqual(result['features'][0]['properties']['geometry_role'],'official_warning_area')
                    self.assertIsNone(result['features'][0]['properties']['observed_at'])
                    service.public_origin='https://example.invalid'
                    public=features(service,west=143,east=146,south=-38,north=-35)
                    self.assertFalse(any(f['properties'].get('source_id')=='vic' for f in public['features']))
                    layer=next(l for l in public['layers'] if l['id']=='floods')
                    self.assertFalse(layer['available']);self.assertEqual(layer['status'],'limited_coverage')
            finally:service.close()

    def test_all_free_api_is_authenticated_strict_compact_and_reports_partial(self):
        from fastapi.testclient import TestClient
        with tempfile.TemporaryDirectory() as directory:
            service=MiningService(directory)
            try:
                app=create_app(service);base='/api/v1/geospatial/'
                for name in ('hazards','operations','connections'):
                    self.assertEqual(TestClient(app).get(base+name).status_code,403)
                    body,status=dispatch(app,'GET',base+name,{})
                    self.assertEqual(status,200)
                    if name!='connections':self.assertNotIn('features',body)
                self.assertIsNone(service._live_agents)
                headers={'content-type':'application/json'}
                self.assertEqual(dispatch(app,'POST',base+'connections',headers,b'{"url":"https://evil.invalid"}')[1],422)
                h=service.hazard_intelligence.status();h['status']='partial';h['features']=[{'geometry':polygon()}]
                h['sources']=[{'id':'fixture','features':[{'geometry':polygon()}],'error':'Controlled provider failure'}]
                with patch.object(service.global_intelligence,'refresh',return_value=service.global_intelligence.status()),patch.object(service.hazard_intelligence,'refresh',return_value=h),patch.object(service.open_operations,'refresh',return_value=service.open_operations.status()),patch.object(service.news_intelligence,'refresh',return_value=service.news_intelligence.status()):
                    result,status=dispatch(app,'POST',base+'connections',headers,b'{}')
                self.assertEqual(status,202);self.assertTrue(result['hazards']['accepted'])
                self.assertTrue(result['news']['accepted']);self.assertNotIn('features',result['news'])
                self.assertEqual(result['hazards']['status'],'partial')
                self.assertEqual(result['hazards']['feature_count'],1)
                self.assertNotIn('features',result['hazards'])
                self.assertNotIn('features',result['hazards']['sources'][0])
                self.assertEqual(result['hazards']['sources'][0]['error'],'Controlled provider failure')
            finally:service.close()

    def test_bounded_polygon_display_culling_not_risk_intersection(self):
        self.assertTrue(in_view(polygon(),143,146,-38,-35))
        self.assertFalse(in_view(polygon(),110,111,-32,-31))
        # A viewport inside a polygon hole remains a bbox candidate; this is
        # intentionally not a claim of exact intersection or operational exposure.
        self.assertTrue(in_view(polygon(),144.21,144.29,-36.79,-36.71))
        with self.assertRaises(ValueError):in_view({'type':'Polygon','coordinates':[[[float('nan'),0]]]},-1,1,-1,1)
