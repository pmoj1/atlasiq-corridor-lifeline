"""Separate national parser reuses actual AIFS contracts; no live requests."""
import copy
from datetime import datetime,timezone,timedelta
import io
import json
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit
from corridor_lifeline import mining_monitor as mm

class NationalWeatherTests(unittest.TestCase):
    def rows(self):
        start=datetime.now(timezone.utc).replace(minute=0,second=0,microsecond=0)
        units=dict(mm.UNITS);values={'temperature_2m':25,'wind_speed_10m':12,'precipitation':0}
        for key,(_,unit,_,_) in mm.ANALYST_FIELDS.items():units[key]=unit;values[key]=1000 if key=='pressure_msl' else 50
        return [{'latitude':s['lat'],'longitude':s['lon'],'utc_offset_seconds':0,'hourly_units':units,
                 'hourly':dict(time=[(start+timedelta(hours=i)).strftime('%Y-%m-%dT%H:%M') for i in range(48)],**{key:[value]*48 for key,value in values.items()})} for s in mm.AUSTRALIA_SITES]
    def test_all17_reference_points_816_hours_preserves_mine_contract(self):
        rows=self.rows()
        with patch.object(mm,'urlopen',return_value=io.BytesIO(json.dumps(rows).encode())) as request:
            result=mm.fetch_australia_weather()
        self.assertEqual(result['status'],'ok');self.assertEqual(len(result['sites']),17);self.assertEqual(sum(len(s['hours']) for s in result['sites']),816)
        query=parse_qs(urlsplit(request.call_args.args[0]).query)
        self.assertEqual(query['models'],['ecmwf_aifs025_single']);self.assertEqual(len(query['latitude'][0].split(',')),17)
        self.assertEqual(request.call_args.kwargs['timeout'],10);self.assertIsNone(result['model_run_at'])
        self.assertEqual({s['state'] for s in result['sites']},{'WA','NT','QLD','SA','NSW','ACT','VIC','TAS'})
        with patch.object(mm,'urlopen',return_value=io.BytesIO(json.dumps(rows[:4]).encode())):
            # National rows cannot be silently relabelled as mine points.
            self.assertEqual(mm.fetch_weather()['status'],'unavailable')
        self.assertEqual(len(mm.SITES),4)
    def test_missing_values_keep_partial_unit_and_size_fail_closed(self):
        rows=self.rows();rows[3]['hourly']['precipitation'][7]=None
        with patch.object(mm,'urlopen',return_value=io.BytesIO(json.dumps(rows).encode())):
            partial=mm.fetch_australia_weather()
        self.assertEqual(partial['status'],'partial');self.assertIsNone(partial['sites'][3]['hours'][7]['rain_mm'])
        rows[0]['hourly_units']=dict(rows[0]['hourly_units'],precipitation='inches')
        with patch.object(mm,'urlopen',return_value=io.BytesIO(json.dumps(rows).encode())):
            self.assertEqual(mm.fetch_australia_weather()['status'],'unavailable')
        with patch.object(mm,'urlopen',return_value=io.BytesIO(b'x'*1_200_001)):
            self.assertEqual(mm.fetch_australia_weather()['status'],'unavailable')
