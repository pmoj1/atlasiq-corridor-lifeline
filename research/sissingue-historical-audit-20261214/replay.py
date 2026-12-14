"""Offline audit of existing AtlasIQ code; no product changes or external calls."""
from pathlib import Path
import argparse,hashlib,json,csv,subprocess,sys,contextlib,io
from decimal import Decimal
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
from corridor_lifeline.__main__ import load_config,run_once
from corridor_lifeline.adapters import timestamp
from corridor_lifeline.mining import calculate_continuity
from corridor_lifeline.roadwatch import assess,validated

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--out',type=Path,required=True);args=parser.parse_args()
 if args.out.exists():raise SystemExit('Use a new temporary output folder; existing evidence is never overwritten')
 args.out.mkdir(parents=True)
 baseline=json.loads((HERE/'code-baseline.json').read_text())
 assert all(hashlib.sha256((ROOT/f).read_bytes()).hexdigest()==h for f,h in baseline['product_files'].items())
 assert hashlib.sha256((HERE/'inputs/published-sissingue-value.js').read_bytes()).hexdigest()==baseline['published_calculator_sha256']
 config=load_config(HERE/'inputs/config.json');log=io.StringIO()
 with contextlib.redirect_stdout(log):
  # Decision before the reported quarter. No outcome data enters this call.
  result=run_once(config,HERE/'inputs',args.out/'as-of-20230701',timestamp('2023-07-01T00:00:00Z'))
  failures={}
  try:calculate_continuity(json.loads((HERE/'inputs/customer-missing.json').read_text()))
  except ValueError as e:failures['continuity']=str(e)
  # A regional reference coordinate is used ONLY to probe the existing Australian bounds, not as verified mine geometry.
  try:validated({'road':'Unverified regional diagnostic','permit':'Research only','points':[{'name':'Regional reference A','lat':10.3666667,'lon':-6.2166667},{'name':'Regional reference B','lat':10.37,'lon':-6.22}]})
  except ValueError as e:failures['road_configuration']=str(e)
  road=assess({'road':'Unknown haul route','permit':'Research only','points':[]},[],timestamp('2023-07-01T00:00:00Z'),{'status':'unavailable','frames':[]})
  print('Missing data / supported geography:',failures)
  print('No hourly forecasts:',json.dumps(road))
 assert result['level']=='UNKNOWN' and result['score']==0 and result['coverage']=='incomplete'
 assert road['status']=='unknown' and road['draft'] is None
 assert 'fuel_l' in failures['continuity'] and 'outside Australian' in failures['road_configuration']
 # Retrospective context stays separate from advance-warning inputs.
 rows=list(csv.DictReader((HERE/'inputs/published-daily_rainfall.csv').open()))
 assert len(rows)==122 and all(r['available_at']=='' and r['replay_eligible']=='false' for r in rows)
 rains=[Decimal(r['rainfall_mm']) for r in rows]
 three=[sum(rains[i-2:i+1]) for i in range(2,len(rains))]
 regional={'rows':len(rows),'august_total_mm':float(sum(Decimal(r['rainfall_mm']) for r in rows if r['date'].startswith('2023-08'))),'q3_total_mm':float(sum(Decimal(r['rainfall_mm']) for r in rows if r['date']>='2023-07-01')),'max_three_day_mm':float(max(three)),'crossings_at_existing_illustrative_60mm_rule':sum(x>=60 for x in three),'historical_alert_eligible':False,'mine_measurement':False}
 js="const a=require(process.argv[1]);const out={};for(const [n,x] of Object.entries(a.PRESETS))out[n]={input:x,output:a.calculate(x)};try{a.calculate({})}catch(e){out.missingInputError=e.message};console.log(JSON.stringify(out));"
 proc=subprocess.run(['node','-e',js,str(HERE/'inputs/published-sissingue-value.js')],capture_output=True,text=True,check=True)
 financial=json.loads(proc.stdout);assert financial['downside']['output']['netContribution']<0 and financial['base']['output']['netContribution']>0
 assert all(financial[n]['output']['actualHistoricalSavings'] is None for n in ('downside','base','upside'))
 (args.out/'existing-financial-scenarios.json').write_text(json.dumps(financial,indent=2)+'\n')
 r=json.loads((HERE/'inputs/reported-outcomes-NOT-advance-input.json').read_text());j=r['june'];s=r['september']
 gap=j['produced_oz']-s['produced_oz'];revenue_proxy=gap*s['price_usd_per_oz'];aisc_bridge=(s['aisc_usd_per_oz']-j['aisc_usd_per_oz'])*s['produced_oz']
 bridges={'production_difference_oz':gap,'production_change_pct':(s['produced_oz']/j['produced_oz']-1)*100,'gross_value_of_difference_usd_NOT_loss_or_savings':revenue_proxy,'rounded_notional_cashflow_change_usd_m':s['notional_cashflow_usd_m_rounded']-j['notional_cashflow_usd_m_rounded'],'aisc_difference_usd_per_oz':s['aisc_usd_per_oz']-j['aisc_usd_per_oz'],'aisc_difference_times_current_production_NOT_weather_loss_usd':aisc_bridge,'reported_stripping_cost_usd_rounded':s['excess_waste_stripping_usd_rounded'],'arithmetic_aisc_excluding_rounded_stripping_NOT_restatement_usd_per_oz':s['aisc_usd_per_oz']-s['excess_waste_stripping_usd_rounded']/s['produced_oz'],'documented_weather_only_loss_usd':None,'demonstrated_avoidable_savings_usd':None}
 (args.out/'outcome-financial-bridges.json').write_text(json.dumps(bridges,indent=2)+'\n')
 summary={'decision_utc':'2023-07-01T00:00:00Z','decision_available_inputs':'No compatible timestamped local warning/forecast or operating data recovered; no later outcomes inserted. Seasonal March outlook is contextual and not an issued hourly forecast.','advance_warning':{'level':result['level'],'score':result['score'],'issues':result['issues'],'verdict':'insufficient evidence to test advance warning'},'failures':failures,'road_result':road,'regional_reconstruction':regional,'actual_savings_usd':None,'financial_scenario_type':'Already-published retrospective editable what-if; NOT savings validation','product_code_unchanged':True,'audited_remote_main':baseline['audited_remote_main'],'paid_calls':0}
 (args.out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n');(args.out/'stdout.txt').write_text(log.getvalue())
 assert all(hashlib.sha256((ROOT/f).read_bytes()).hexdigest()==h for f,h in baseline['product_files'].items())
 print(log.getvalue(),end='');print(json.dumps({'regional':regional,'financial_bridges':bridges,'base_contribution_scenario_ONLY':financial['base']['output']['netContribution']},indent=2));print('PASS: existing behavior, missing data, no-code-change and scenario checks')
if __name__=='__main__':main()
