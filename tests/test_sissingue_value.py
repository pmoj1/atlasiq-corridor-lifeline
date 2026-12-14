"""Counterfactual contribution: arithmetic, bounds, costs, and missing values."""
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / 'corridor_lifeline/dashboard_assets/sissingue-value.js'
NODE = shutil.which('node')

@unittest.skipUnless(NODE, 'Node is required for the pure browser financial model')
class SissingueValueTests(unittest.TestCase):
    def run_node(self, script):
        result = subprocess.run([NODE, '-e', script, str(MODEL)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_presets_have_explicit_costs_and_preserve_losses(self):
        self.run_node(r'''
const assert=require('node:assert/strict'),m=require(process.argv[1]);
const base=m.calculate(m.PRESETS.base);
assert.ok(Math.abs(base.protectedOunces-152.75623463419362)<1e-9);
assert.ok(Math.abs(base.grossRevenue-301540.8071678982)<1e-7);
assert.ok(Math.abs(base.netContribution-149479.17488118226)<1e-7);
assert.equal(base.variableCost,105000);assert.equal(base.preparationCost,25000);assert.equal(base.softwareCost,10000);
assert.ok(Math.abs(base.royaltyCost-12061.63228671593)<1e-7);
assert.ok(Math.abs(m.calculate(m.PRESETS.downside).netContribution-(-51916.665727864834))<1e-7);
assert.equal(m.calculate(m.PRESETS.downside).status,'cost');
assert.ok(Math.abs(m.calculate(m.PRESETS.upside).netContribution-397812.51760253333)<1e-7);
assert.equal(base.actualHistoricalSavings,null);assert.equal(base.lifetimeSavings,null);
assert.equal(m.REPORT.productionGapOunces,3465);
assert.equal(Object.isFrozen(m.PRESETS.base),true);
''')

    def test_caps_are_explicit_and_inapplicable_grade_has_no_gold_gain(self):
        self.run_node(r'''
const assert=require('node:assert/strict'),m=require(process.argv[1]);
const full=m.calculate({...m.PRESETS.base,tonnes:1e12,grade:10});
assert.equal(full.tonnes,348373);assert.equal(full.tonnesCapped,true);
assert.equal(full.protectedOunces,3465);assert.equal(full.ouncesCapped,true);
const capped=m.calculate({...m.PRESETS.base,tonnes:348373,grade:10});
assert.equal(capped.netContribution,full.netContribution);
for(const grade of [0,1,1.04]){
 const r=m.calculate({...m.PRESETS.base,grade});
 assert.equal(r.protectedOunces,0);assert.equal(r.grossRevenue,0);assert.equal(r.netContribution,-140000);
 assert.equal(r.breakevenTonnes,null);
}
const zero=m.calculate({...m.PRESETS.base,tonnes:0});
assert.equal(zero.protectedOunces,0);assert.equal(zero.netContribution,-35000);
assert.equal(m.calculate({...m.PRESETS.base,tonnes:0,preparationCost:0,softwareCost:0}).netContribution,0);
''')

    def test_invalid_unknown_inputs_are_not_zero_and_costs_cannot_be_negative(self):
        self.run_node(r'''
const assert=require('node:assert/strict'),m=require(process.argv[1]);
for(const input of [null,undefined,[],{},''])assert.throws(()=>m.calculate(input));
for(const field of ['tonnes','grade','unitCost','preparationCost','softwareCost','royaltyPct']){
 for(const value of ['',null,undefined,true,NaN,Infinity,'35000',-1]){
  assert.throws(()=>m.calculate({...m.PRESETS.base,[field]:value}),undefined,`${field}: ${value}`);
 }
}
assert.throws(()=>m.calculate({...m.PRESETS.base,royaltyPct:100.01}));
assert.throws(()=>m.calculate({...m.PRESETS.base,unitCost:1e308}));
const allRoyalty=m.calculate({...m.PRESETS.base,royaltyPct:100});
assert.equal(allRoyalty.netContribution,-140000);assert.equal(allRoyalty.breakevenTonnes,null);
''')

    def test_break_even_and_independent_incremental_costs(self):
        self.run_node(r'''
const assert=require('node:assert/strict'),m=require(process.argv[1]);
const base=m.calculate(m.PRESETS.base);assert.ok(base.breakevenTonnes>6600&&base.breakevenTonnes<6650);
assert.ok(Math.abs(m.calculate({...m.PRESETS.base,tonnes:base.breakevenTonnes}).netContribution)<1e-7);
assert.ok(m.calculate({...m.PRESETS.base,tonnes:base.breakevenTonnes-1}).netContribution<0);
const moreSoftware=m.calculate({...m.PRESETS.base,softwareCost:10001});assert.equal(base.netContribution-moreSoftware.netContribution,1);
const impossible=m.calculate({...m.PRESETS.base,preparationCost:1e9});
assert.equal(impossible.breakevenTonnes,null);assert.equal(impossible.breakevenFeasible,false);
const noUplift=m.calculate({...m.PRESETS.base,grade:1.04,unitCost:0,preparationCost:0,softwareCost:0});
assert.equal(noUplift.breakevenTonnes,0);assert.equal(noUplift.status,'break-even');
const noRoyalty=m.calculate({...m.PRESETS.base,royaltyPct:0});
assert.ok(Math.abs((noRoyalty.netContribution-base.netContribution)-base.royaltyCost)<1e-7);
assert.ok(base.netContribution<base.grossRevenue);assert.ok(base.netContribution<1000000);
assert.equal(m.REPORT.sourcePages.includes('7'),true);assert.match(m.REPORT.sourceUrl,/perseusmining.com/);
''')

if __name__ == '__main__':
    unittest.main()
