# GREENS 2027 #43: camera-ready changes against the reviews

Decision: Accepted as is (HotCRP, seen 2026-12-18). Camera-ready due 29 Jan 2027
through the IEEE CPS author kit. Limit for position papers: 5 pages. The
revised camera_ready.pdf is 5 pages, references included.

| Review | Point | Change |
|---|---|---|
| A, C | Hard to follow; dense abstract | Abstract rewritten in plain steps; Section I now states the position and a roadmap of the paper |
| C | Paper category unclear | Abstract and Section I say "position paper" |
| C | Related work and background | Section II "Background and related work" (split out of the old Section I) |
| B | NUSAP unexplained | Spelled out (Numeral, Unit, Spread, Assessment, Pedigree) with what it does |
| B | Section II unstructured | Mechanism opens with what the gate takes, returns, and its three steps |
| B, C | Source of classes, ranges, bands | Stated as our policy choices, with the ordering rationale (pedigree idea), why ranges are stacked, why the band cut-offs sit where they do, and that calibration is open |
| B | Fig. 1(b) cited before (a) | Matrix moved to Table I; Fig. 1 is first cited as (a), then (b) |
| B | Fig. 1(a) compares incomparable things? | Caption and text say both panels are two estimates of the same runs; neither is ground truth |
| B | ENV controls in parentheses | "Controls" paragraph lists ENV-1 to ENV-6 one by one |
| A, C | Fit with release practice; implementation setting | Section IV describes the platform setting and a "Fit with release practice" paragraph (approval workflow, HTTP 409, usable as a CI step) |
| B | "Classical ML" | Defined: cross-validated logistic regression, no neural network |
| B, C | Workloads not described | "Workloads and hosts" paragraph |
| B | Codecarbon reference | Cited (Zenodo DOI, codecarbon.io) |
| B | FLOP model, FLOP undefined | "Methods" paragraph: floating-point operations, 4.0 GFLOP/s per watt constant, PUE 1.0; Green Algorithms cited as the same kind of calculator |
| B | MAPE undefined | Spelled out |
| B | Why rerun those three mitigations | Mitigations paragraph: the three that change computation, one per workload; region/time shift change only the emission factor; M4 repeats because one run can mislead |
| B | Why Apple, not RAPL | Developer laptops are the hardware in question; no readable counter without admin rights; RAPL bare-metal follow-up under way |
| B | Codecarbon uses powermetrics | Text says codecarbon could not read a counter on these Macs and fell back to its load model |
| B | Title says carbon, study reports energy | Carbon is energy times one grid factor per host, same for both methods, so energy is compared |
| B | URLs for refs 1-4 and 16 | Added (EVS listing for CEN TR 18145, iso.org 86177, entreprises.gouv.fr G7 PDF, EUR-Lex ELI for the AI Act and CSRD) |
| B | Ref 9 to ICML 2026 | Now "Proc. 43rd ICML, 2026" per the HuggingCarbon README; no PMLR volume or pages published there yet |
| B | Ref 10 to the journal version | Sustainable Production and Consumption 70, 320-347, 2026, doi:10.1016/j.spc.2026.11.003 (Crossref) |

Not changed: the study numbers, figures and claims.

Before upload: check the HuggingCarbon PMLR entry once ICML proceedings are
out; the CEN link is a national-body catalogue page because CEN has no
public per-document page.
