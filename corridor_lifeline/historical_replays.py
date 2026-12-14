"""Read-only projections of saved historical research. Starts no investigation."""
import json
from pathlib import Path

# Immutable copies of the four published research summaries, packaged with app source.
RESEARCH = Path(__file__).resolve().parent / 'historical_evidence'


def replay_cases():
    bhp = json.loads((RESEARCH / 'historical-disruption-20261214/actual-output/summary.json').read_text())
    sis = json.loads((RESEARCH / 'sissingue-historical-audit-20261214/actual-output/summary.json').read_text())
    outcomes = json.loads((RESEARCH / 'sissingue-historical-audit-20261214/inputs/reported-outcomes-NOT-advance-input.json').read_text())
    values = json.loads((RESEARCH / 'sissingue-historical-audit-20261214/actual-output/existing-financial-scenarios.json').read_text())
    site = outcomes['september']
    result = sis['advance_warning']
    cases = [{
        'id': 'sissingue', 'title': 'Perseus · Sissingué',
        'subtitle': 'Côte d’Ivoire · July–September 2023 · ore haulage',
        'event': 'Perseus reported that wet conditions restricted mining and delivery of higher-grade ore to the mill. A local March report describes the planned haul corridor; exact wet-weather restriction dates and surveyed route remain unverified.',
        'real_metrics': [
            {'label': 'Reported quarter rain', 'value': f">{site['quarter_rainfall_mm_lower_bound_exclusive']} mm"},
            {'label': 'Gold produced', 'value': f"{site['produced_oz']:,} oz"},
            {'label': 'Prior-quarter production', 'value': f"{outcomes['june']['produced_oz']:,} oz"},
            {'label': 'Report published', 'value': '24 October 2023 · after the event'},
            {'label': 'June-end high-grade stockpile', 'value': '165,000 t at 1.31 g/t · published 24 August'},
            {'label': 'Stockpile evidence boundary', 'value': 'Snapshot, not daily movements or spare feed'},
            {'label': 'Planned haul route · local report', 'value': 'Via Bolona, San, Daragnani / A5 and Tengréla · 17 March 2023'}],
        'test': {'verdict': 'Early warning not demonstrated',
            'summary': 'Original test: 1 July 2023, with missing inputs. Follow-up research recovered a regional forecast sample and public stockpile snapshot; these have not been admitted to a new as-of replay. The original result below is unchanged.',
            'results': [
                {'label': 'As-of test', 'value': f"{result['level']} · {result['score']}/100 · incomplete"},
                {'label': 'Regional rainfall rule crossings', 'value': str(sis['regional_reconstruction']['crossings_at_existing_illustrative_60mm_rule'])},
                {'label': 'New forecast archive sample', 'value': '216 hourly values · JMA GSM · 1–3 July 2023'},
                {'label': 'Forecast timing and location', 'value': 'Original issue times and mine location unverified · not rerun'},
                {'label': 'Road restrictions / daily movements / response costs', 'value': 'Not recovered · public summaries are partial'},
                {'label': 'Demonstrated savings', 'value': 'Unknown · not zero'},
                {'label': 'Warning lead time', 'value': 'Unknown'}],
            'limits': ['Regional NASA rainfall differs substantially from the company’s site totals and is retrospective, not an archived forecast.',
                'June-end aggregate stockpiles are public, but daily movements, accessible suitable feed, exact restrictions and incremental response costs remain unverified.',
                'New JMA sample: 72 hours at each of three lead offsets. Regional reference, not a surveyed mine; fixed-lead values are not one frozen run. Original dissemination times are unverified.',
                'The stockpile release is dated 24 August, after the 1 July cutoff. Existing high-grade stock is not automatically additional feed that could be protected.',
                'Local March route/bypass reporting is secondary evidence, not an official wet-weather closure notice or granted permit.',
                'The existing road-watch configuration accepts Australian locations only; it was not treated as a working Ivorian route monitor.',
                'The reported US$3m cash-flow swing is not avoidable loss. September costs include a US$3m waste-stripping item.']},
        'scenario': {'available': True, 'link': '/sissingue-replay',
            'summary': 'What if suitable higher-grade feed had been moved to the mill before access deteriorated? These are retrospective quarterly contribution scenarios, not historical savings.',
            'base_usd': round(values['base']['output']['netContribution']),
            'downside_usd': round(values['downside']['output']['netContribution']),
            'upside_usd': round(values['upside']['output']['netContribution']),
            'assumptions': ['Base: 35,000 tonnes of suitable feed; 1.19 g/t grade is a prior-quarter blended proxy, not verified additional accessible feed. Published June-end high-grade stock was 165,000 t at 1.31 g/t; that later snapshot does not validate this assumption.',
                'Actual rain-response costs are unrecovered. Published mining US$4.85/t and processing US$17.08/t are operating averages, not incremental action costs.',
                'Assumed extra cost US$3/t, preparation US$25,000, software allocation US$10,000 and incremental royalty 4%.',
                'Reported recovery and price are used retrospectively; timely preparation and sale within the quarter are unverified.',
                'Total processing tonnes stay fixed. Gold brought forward may not be a permanent lifetime gain.']},
        'sources': [
            {'title': 'Perseus quarterly report · 24 October 2023 · pp.6–8', 'url': outcomes['source_url']},
            {'title': 'Company stockpile snapshot · 24 August 2023 · Table 10', 'url': 'https://announcements.asx.com.au/asxpdf/20230824/pdf/05szcmdfw3lp75.pdf'},
            {'title': 'Local route-planning report · 17 March 2023 · secondary source', 'url': 'https://infodirecte.net/tengrela-plan-dexecution-transport-du-minerai-fimbiasso-usine-de-traitement-de-sissengue-presente'},
            {'title': 'Forecast archive method · fixed lead offsets', 'url': 'https://open-meteo.com/en/docs/previous-runs-api'},
            {'title': 'New forecast and stockpile evidence audit', 'url': 'https://github.com/pmoj1/atlasiq-corridor-lifeline/blob/main/research/sissingue-evidence-followup-20261214/FINDINGS.md'},
            {'title': 'Road restrictions, movements and response-cost search', 'url': 'https://github.com/pmoj1/atlasiq-corridor-lifeline/blob/main/research/sissingue-operational-records-20261214/FINDINGS.md'},
            {'title': 'Full Sissingué evidence and savings audit', 'url': 'https://github.com/pmoj1/atlasiq-corridor-lifeline/blob/main/research/sissingue-historical-audit-20261214/FINDINGS.md'}]
    }, {
        'id': 'bhp', 'title': 'BHP · Cyclone Veronica',
        'subtitle': 'Western Australia · March 2019 · rail and port exposure',
        'event': 'BHP later reported that flooding limited trains into Port Hedland and reduced port capacity. The recovered regional warning described flood and transport exposure; it did not verify a particular mine or train.',
        'real_metrics': [
            {'label': 'Company’s preliminary production impact', 'value': '6–8 million tonnes · not a dollar loss'},
            {'label': 'Warning advice dated', 'value': '22 March 2019 · 14:36 WA context'},
            {'label': 'Company update', 'value': '2 April 2019 · after the event'}],
        'test': {'verdict': 'Partial evidence · timing unresolved',
            'summary': 'The same recovered warning was tested at different clocks using the shipped three-hour freshness limit. The fresh result assumes online availability that has not been proven.',
            'results': [{'label': r['run'].replace('-', ' '), 'value': f"{r['level']} · {r['score']}/100 · incomplete"} for r in bhp['runs']] + [
                {'label': 'Default east–west configuration', 'value': f"{bhp['default_east_west_keywords']['level']} · {bhp['default_east_west_keywords']['score']}/100"},
                {'label': 'Demonstrated savings / lead time', 'value': 'Unknown'}],
            'limits': ['Conservative run: 23 March 00:00 AWST. Conditional fresh run: 22 March 16:00 AWST. Stale diagnostic: 23 March 16:00 AWST.',
                'The warning was manually normalized, not recovered as original RSS. Exact online publication time is unresolved.',
                'Port Hedland was already closing on 22 March. No warning before port closure is claimed.',
                'Rainfall observations, verified rail status, mine supplies, shipments and costs were missing.',
                'The score is an explainable rule indicator, not a closure probability. UNKNOWN is not an all-clear.']},
        'scenario': {'available': False, 'link': None, 'summary': 'No defensible financial estimate. Shipment, inventory, costs and feasible response data are missing.', 'base_usd': None, 'downside_usd': None, 'upside_usd': None, 'assumptions': []},
        'sources': [
            {'title': 'Shire-hosted BOM advice · 22 March 2019', 'url': 'https://www.ashburton.wa.gov.au/news/take-action-now-for-major-flooding-in-parts-of-the-pilbara-districts/262'},
            {'title': 'BHP company release · 2 April 2019', 'url': 'https://www.sec.gov/Archives/edgar/data/811809/000119312519095045/d721667d6k.htm'},
            {'title': 'Full BHP historical test', 'url': 'https://github.com/pmoj1/atlasiq-corridor-lifeline/blob/main/research/historical-disruption-20261214/FINDINGS.md'}]
    }]
    return {'as_of': '2026-12-14', 'mode': 'saved historical research; not live monitoring', 'cases': cases}
