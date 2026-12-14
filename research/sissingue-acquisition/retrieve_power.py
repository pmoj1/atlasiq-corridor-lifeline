"""Retrieve regional retrospective context only; never a mine gauge record."""
from pathlib import Path
import urllib.request, json, csv, hashlib
from datetime import datetime, timezone, date, timedelta
ROOT = Path(__file__).resolve().parent
URL = 'https://power.larc.nasa.gov/api/temporal/daily/point?parameters=PRECTOTCORR&community=AG&longitude=-6.2166667&latitude=10.3666667&start=20230601&end=20230930&format=JSON&time-standard=UTC'
def convert(raw, retrieved_at):
    data = json.loads(raw)
    assert data['header']['time_standard'] == 'UTC'
    assert data['header']['sources'] == ['MERRA2']
    assert data['parameters']['PRECTOTCORR']['units'] == 'mm/day'
    values = data['properties']['parameter']['PRECTOTCORR']
    expected = [(date(2023,6,1)+timedelta(days=i)).strftime('%Y%m%d') for i in range(122)]
    assert sorted(values) == expected
    missing = data['header']['fill_value']
    rows=[]
    for key in expected:
        val=values[key]
        rows.append({'date':f'{key[:4]}-{key[4:6]}-{key[6:]}','rainfall_mm': '' if val==missing else val,'product':'NASA_POWER_MERRA2_PRECTOTCORR','location_id':'regional_reference_kanakono_area','sample_latitude':10.3666667,'sample_longitude':-6.2166667,'grid_latitude_degrees':0.5,'grid_longitude_degrees':0.625,'time_standard':'UTC','status':'retrospective_regional_estimate','available_at':'','retrieved_at':retrieved_at,'replay_eligible':'false'})
    with (ROOT/'daily_rainfall_regional.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n");writer.writeheader();writer.writerows(rows)
    sums={}
    for row in rows:
        if row['rainfall_mm']!='':sums[row['date'][:7]]=round(sums.get(row['date'][:7],0)+row['rainfall_mm'],2)
    metadata={'source_url':URL,'retrieved_at':retrieved_at,'sha256':hashlib.sha256(raw).hexdigest(),'response_bytes':len(raw),'api_version':data['header']['api']['version'],'rows':len(rows),'missing_rows':sum(r['rainfall_mm']=='' for r in rows),'monthly_totals_mm':sums,'q3_total_mm':round(sum(v for k,v in sums.items() if k>='2023-07'),2),'interpretation':'regional retrospective estimate, not mine or station observation; not historically available input','historical_available_at':None,'coordinates_role':'researcher-chosen regional sample point, not verified plant/pit/station coordinates'}
    (ROOT/'retrieval_receipt.json').write_text(json.dumps(metadata,indent=2)+'\n')
    return metadata
if __name__=='__main__':
    with urllib.request.urlopen(URL,timeout=45) as response:
        raw=response.read()
    (ROOT/'nasa_power_regional_utc_raw.json').write_bytes(raw)
    print(json.dumps(convert(raw,datetime.now(timezone.utc).isoformat()),indent=2))
