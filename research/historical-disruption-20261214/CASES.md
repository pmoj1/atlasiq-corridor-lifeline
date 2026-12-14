# Four documented mining transport disruptions

Checked 14 December 2026. These are real company events with possible AtlasIQ applications, not AtlasIQ customer case studies. Publication dates below come from documents/pages; a precise time is marked unknown unless recovered. Retrieval times are separate in sources/manifest.json. Extracts are deliberately short.

## 1. Selected: BHP WA Iron Ore — Cyclone Veronica, March 2019

**Company/site/location/corridor:** BHP's WA Iron Ore network, Pilbara to Port Hedland, Western Australia. Company-level rail/port evidence; no particular mine, train or surveyed segment assigned.

**Event and outcome:** Cyclone disruption in late March; BHP's release of 2 April reports port/rail suspension followed by ramp-up, flooding restricting train movements and reduced port capacity. It gives a preliminary production-impact estimate of 6–8 million tonnes, 100% basis; not a monetary loss or a final measured total. No claim of fuel shortage.

**Before-event evidence:** [Shire-hosted BOM/DFES advice](https://www.ashburton.wa.gov.au/news/take-action-now-for-major-flooding-in-parts-of-the-pilbara-districts/262), page publication date 22 March 2019, nominal 00:00; embedded advice as at 14:36 that day. Those clocks conflict, so exact online time is unknown. Extract: “Some roads may become impassable and some communities may become isolated.” It anticipates late-weekend flooding. No numerical forecast is converted into observed station rainfall.

**Later evidence, excluded from model input:** [BHP release via SEC, 2 April 2019](https://www.sec.gov/Archives/edgar/data/811809/000119312519095045/d721667d6k.htm), marked IMMEDIATE but clock unknown. Extract: “isolated flooding both on site and sections of the rail leading into the port has limited train movements.” [BOM event history](https://www.bom.gov.au/cyclone/history/veronica.shtml), retrospective publication date/time not established, describes regional flood impacts. [AIDR 2018–19 incident report, printed page 46](https://www.aidr.org.au/media/7087/aidr_major-incidents-report_web_2019-08-22.pdf#page=48), published 2019, exact release time unknown: Port Hedland closure began 22 March. Thus the recovered warning cannot establish warning before port shutdown.

**Fit and gaps:** Existing configurable warning engine can process transcribed text; no automatic council-page adapter, mine-specific network, verified as-of rail state, station observations, shipment/inventory/cost data or original RSS archive. Conditional exposure flag is meaningful; closure prediction and continuity impact are untestable. See actual replay and timing limitations in FINDINGS.md.

## 2. Rio Tinto Pilbara iron ore — Cyclone Zelia, February 2025

**Company/site/location/corridor:** Rio Tinto's Pilbara mines feeding Cape Lambert and Dampier, Western Australia. Portfolio-level information; exact mine/train not supplied.

**Before landfall, already disrupted:** [Rio release filed with SEC](https://www.sec.gov/Archives/edgar/data/887028/000162828025009379/ex02d13mr_safety.htm), dated 13 February 2025, exact publication clock unknown. Extract: “there are no longer any ships or trains operating at our ports.” The release describes the forecast coast crossing on Friday and says closure duration/impact are uncertain. This is pre-landfall information, **not** pre-closure evidence.

**Outcome:** [Rio update](https://www.riotinto.com/news/releases/2025/rio-tinto-provides-iron-ore-update-following-tropical-cyclone-zelia), 16 February 2025, time unknown. Coast crossing occurred 14 February; loading resumed 15 February. It reports year-to-date 10 closure days at Dampier and 13 at Cape Lambert across Sean, Taliah, Vince and Zelia together. Those totals cannot be assigned to Zelia alone. Annual shipment guidance was unchanged; no standalone Zelia loss amount established. Extract: “Ship loading resumed at Cape Lambert and Dampier Ports on 15 February”.

**Fit and gaps:** Good evidence for an already-known export interruption, but no recovered original pre-closure forecast feed, affected shipment schedule, stock, verified alternate capacity or costs. A review brief could organize status; earlier alert or avoided delay is not established. Rejected for primary replay because the strongest pre-impact release already reports shutdown.

## 3. South32 GEMCO — Cyclone Megan, March 2024

**Company/site/location/corridor:** South32's Groote Eylandt Mining Company manganese mine and export wharf, Groote Eylandt, Northern Territory. Marine export dependency, not a verified mainland rail corridor.

**Event/outcome:** [South32 ASX announcement, issuer document mirrored by AFR](https://company-announcements.afr.com/asx/s32/4ba888d3-e4a5-11ee-b126-ce5dce0e3aca.pdf), 18 March 2024; time unknown. Operations temporarily suspended; wharf structural damage; production/sales effect not yet quantified. Extract: “Initial inspections indicate the cyclone has caused structural damage to the wharf.” [BOM retrospective](https://www.bom.gov.au/cyclone/history/megan2024.shtml), exact publication date unknown, locates damaging winds and vessel/wharf damage late on 16 March, before 18 March mainland landfall. A warning on landfall day cannot be claimed to precede the wharf damage.

**Before-event evidence and limitation:** [BOM FOI released documents](https://www.bom.gov.au/sites/default/files/2025-10/foi30-165-released-documents.pdf), document 9, PDF pages 36–37, contains an email dated 15 March 2024 16:28 (zone not printed), referring to a public video current at midday ACST and cyclone/flood advice. The FOI bundle was released later; its URL's 2025-10 directory is not a precise publication date. We did not recover a verified original public video transcript/issue-time feed. The email's existence does not establish public access to its entire contents in March 2024. It is excluded from replay inputs.

**Fit and gaps:** Regional hazard review possible; port-specific damage and continuity decisions need wharf condition, vessel movement, material stocks and shipping records. Existing rail adapter does not represent this marine system. Strong disruption evidence, weaker reproducible public-as-of input; not selected.

## 4. OZ Minerals Prominent Hill — South Australian floods, January 2022

**Company/site/location/corridor:** OZ Minerals' Prominent Hill, with Carrapateena also affected, South Australia; highway/rail supply chain and site-access roads. Exact mine delivery itinerary not supplied. Regional Stuart Highway context is not a surveyed site route.

**Event/outcome:** [Original ASX first-quarter report, 22 April 2022](https://announcements.asx.com.au/asxpdf/20220422/pdf/4586sh8nph5y3t.pdf), pages 1, 6–7; publication clock unknown. January highway/rail closures caused supply disruption; Prominent Hill lacked road access about three days and had limited access for 12 days. Weather-related production impact at Prominent Hill was approximately 130 kt ore mined; about 100 kt was separately associated with COVID. Do not assign the combined group interruption entirely to flooding. Higher logistics costs are discussed but no standalone flood loss is quantified. Extract: “no site access via road for ~3 days and limited access for 12 days.”

**Corroborating outcomes:** [BOM SA January summary](https://www.bom.gov.au/climate/current/month/sa/archive/202201.summary.shtml), 1 February 2022, exact clock unknown, records transport links cut. Extract: “Major transport routes, including the Stuart Highway, Olympic Dam Highway, and Trans-Australian railway line, were cut by flood waters”. [ARTC rolling update](https://www.artc.com.au/2022/02/15/south-australia-flooding-and-track-closure-update/), page dated 15 February, includes separately dated January statements. Do not treat its whole final page as available in January.

**Before-event evidence:** No original timestamped pre-closure warning/forecast suitable for this test recovered. Monthly rainfall is later observation, not a forecast. No pre-event hours or warning success assigned.

**Fit and gaps:** Strong potential customer-validation case for supply continuity; missing stock, burn, shipment delays, contingency feasibility and original forecasts prevent an evidence-based fuel/financial test. Rejected for this replay because it would require inventing inputs. A future de-identified operator dataset could make it preferable to Veronica.

## Search boundaries and unsuccessful checks

Queries covered BHP/OZ SA flooding in 2022/2024, Rio Veronica/Zelia, GEMCO Megan, BOM event/forecast archives and government notices. Original source pages and PDFs were opened, rather than relying only on snippets. Exact publication clocks often remain unavailable. Direct SEC downloads returned HTTP403 even though browser research opened and read both originals; failures remain in manifest. A guessed South32 news URL failed; its issuer PDF was recovered instead. A guessed OZ PDF URL failed; the correct ASX document above opened successfully and was downloaded. The HotCopper mirror downloaded, but the research browser could not open it; it is superseded by the original ASX copy.

No suitable warning/non-disruption pair was established. No absence-of-news assumption, purchased data, company contact, model call or cloud operation was used to fill these gaps. Source snapshots are local research evidence; no commercial data licence is implied.
