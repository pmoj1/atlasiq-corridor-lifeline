'use strict';
/* Retrospective decision scenario, not a historical prediction or measured saving. */
(function (root) {
  const REPORT = Object.freeze({
    period: 'July–September 2023',
    publishedDate: '2023-10-24',
    currency: 'USD',
    oreMilledTonnes: 348373,
    headGrade: 1.04,
    recovery: 0.905,
    salesPricePerOunce: 1974,
    priorQuarterHeadGrade: 1.19,
    priorQuarterProductionOunces: 14035,
    productionOunces: 10570,
    productionGapOunces: 3465,
    troyOunceGrams: 31.1034768,
    sourceUrl: 'https://perseusmining.com/wp-content/uploads/2023/10/FY2023-24-September-Quarterly-Activities-Report.pdf',
    sourcePages: '6–8; operating table on page 7',
    scenarioBasis: 'Suitable higher-grade feed substitutes for the same tonnes of lower-grade feed. Extra ounces are assumed sold in the quarter at the reported average price.',
    gradeProxy: '1.19 g/t is the prior-quarter blended head grade, used only as an editable proxy. It is not a verified available stockpile or Fimbiasso grade.',
    costBasis: 'Only incremental costs are deducted. Existing processing volume is unchanged. AISC is not used as a marginal cost.',
    timingBasis: 'This is modeled quarterly contribution protected. Some gold may only shift between quarters; lifetime savings and actual historical savings remain unknown.'
  });
  const fixed = {preparationCost: 25000, softwareCost: 10000, royaltyPct: 4};
  const PRESETS = Object.freeze({
    downside: Object.freeze({...fixed, tonnes: 10000, grade: 1.10, unitCost: 5}),
    base: Object.freeze({...fixed, tonnes: 35000, grade: 1.19, unitCost: 3}),
    upside: Object.freeze({...fixed, tonnes: 75000, grade: 1.19, unitCost: 2.5})
  });
  const fields = Object.freeze(['tonnes', 'grade', 'unitCost', 'preparationCost', 'softwareCost', 'royaltyPct']);
  function calculate(input) {
    if (input === null || typeof input !== 'object' || Array.isArray(input)) throw new TypeError('Provide scenario inputs.');
    for (const field of fields) {
      if (typeof input[field] !== 'number' || !Number.isFinite(input[field])) throw new TypeError(`${field} must be a finite number; missing values stay unknown.`);
      if (input[field] < 0) throw new RangeError(`${field} must be zero or greater.`);
    }
    if (input.royaltyPct > 100) throw new RangeError('royaltyPct must be between 0 and 100.');
    const requestedTonnes = input.tonnes;
    const tonnes = Math.min(requestedTonnes, REPORT.oreMilledTonnes);
    const gradeUplift = Math.max(input.grade - REPORT.headGrade, 0);
    const ouncesPerTonne = gradeUplift * REPORT.recovery / REPORT.troyOunceGrams;
    const unconstrainedOunces = tonnes === 0 ? 0 : tonnes * ouncesPerTonne;
    const protectedOunces = Math.min(unconstrainedOunces, REPORT.productionGapOunces);
    const grossRevenue = protectedOunces * REPORT.salesPricePerOunce;
    const royaltyCost = grossRevenue * input.royaltyPct / 100;
    const variableCost = tonnes * input.unitCost;
    const preparationCost = input.preparationCost;
    const softwareCost = input.softwareCost;
    const fixedCost = preparationCost + softwareCost;
    const totalIncrementalCost = variableCost + fixedCost + royaltyCost;
    const netContribution = grossRevenue - totalIncrementalCost;
    const unitNetContributionBeforeFixedCosts = ouncesPerTonne * REPORT.salesPricePerOunce * (1 - input.royaltyPct / 100) - input.unitCost;
    for (const value of [grossRevenue, royaltyCost, variableCost, fixedCost, totalIncrementalCost, netContribution, unitNetContributionBeforeFixedCosts]) {
      if (!Number.isFinite(value)) throw new RangeError('Scenario exceeds the supported numeric range.');
    }
    let breakevenTonnes = null;
    let breakevenReason = 'The incremental value per tonne does not cover the incremental cost.';
    if (unitNetContributionBeforeFixedCosts > 0) {
      const candidate = fixedCost / unitNetContributionBeforeFixedCosts;
      const productionCapTonnes = ouncesPerTonne > 0 ? REPORT.productionGapOunces / ouncesPerTonne : Infinity;
      if (Number.isFinite(candidate) && candidate <= REPORT.oreMilledTonnes && candidate <= productionCapTonnes) {
        breakevenTonnes = candidate;
        breakevenReason = 'First break-even volume within the reported processing-volume and production-gap caps.';
      } else {
        breakevenReason = 'Break-even is outside the reported processing-volume or production-gap cap.';
      }
    } else if (unitNetContributionBeforeFixedCosts === 0 && fixedCost === 0) {
      breakevenTonnes = 0;
      breakevenReason = 'No modeled gain or loss before the production cap; zero fixed cost.';
    }
    return Object.freeze({
      requestedTonnes, tonnes, gradeUplift, protectedOunces,
      tonnesCapped: requestedTonnes > tonnes,
      ouncesCapped: unconstrainedOunces > protectedOunces,
      grossRevenue, royaltyCost, variableCost, preparationCost, softwareCost,
      totalIncrementalCost, netContribution,
      unitNetContributionBeforeFixedCosts,
      breakevenTonnes, breakevenFeasible: breakevenTonnes !== null, breakevenReason,
      status: netContribution > 0 ? 'benefit' : netContribution < 0 ? 'cost' : 'break-even',
      lifetimeSavings: null, actualHistoricalSavings: null,
      currency: REPORT.currency
    });
  }
  const api = Object.freeze({REPORT, PRESETS, calculate});
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.AtlasIQSissingueValue = api;
})(typeof globalThis === 'undefined' ? this : globalThis);
