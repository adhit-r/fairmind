# FairMind evaluations: deep dive

Scope: all 109 evaluations in the catalogue. That is 104 engines in `REGISTRY` plus 5 rules that read results from older system-file flows. Each engine was read in full. Suspect behaviour was confirmed by running the engine on small synthetic inputs, with no database and no network. Paths are repo-relative. `eval_engines/` means `apps/backend/src/application/services/eval_engines/`.

---

## 1. Why an LLM system is asked for CSVs

**FairMind never checks what kind of system it is running an evaluation on.**

- `create_run` loads only `org_id, name, risk_tier, lifecycle_stage` (`apps/backend/src/api/routers/evaluation_runs.py:145-147`). It then runs any engine on any system.
- The `governance_ai_systems.system_type` column is never written. Neither insert path sets it (`apps/backend/src/api/routers/ai_governance.py:1266-1281`, `integrations.py:1007-1012`), yet `packs.py:1185` and `policy_service.py:546/785` read it. Only systems found by discovery carry a kind, in `metadata.asset_kind`. Onboarding never asks for one.
- The catalogue API has no system scope (`packs.py:470-487`). The engine spec endpoint returns the same thing for every system (`evaluation_runs.py:127-130`).
- `appliesTo` is free text and is only displayed (`compliance/evaluations/[evaluationId]/page.tsx:532`).
- On the run page the system is picked last (`page.tsx:342-355`), and the choice changes nothing except the Connections box. The page opens in file mode even when a live alternate exists and a connection is saved (`page.tsx:503`, `useState(false)`).

So a GPT chat system that opens EV-DAT-01 sees the same two tabular CSV slots as a credit model. The help text even says "the data the model was trained or validated on". The engine does accept a prompt log, but the page never says so, and it misreads short prompts (see section 4).

**What to change: make the run page system-first.**
1. Store a kind for every system. Onboarding writes `metadata.asset_kind`, the same key discovery uses. A saved openai-kind connection implies an LLM app.
2. Map each `appliesTo` string to kind tags in one static constant.
3. Add `?system=` to the catalogue and engine endpoints. Return `fit` (applies, other, unknown) and `ways` (calls the system, live runs, platform, files), each marked ready or needing setup.
4. On the run page, pick the system first. Show "Applies to X. This system is Y." Default to calling the system when a connection is saved, to live runs when traces have arrived, and to upload otherwise. A mismatch warns but does not block.

---

## 2. The catalogue at a glance

### How evaluations run (primary path)

| Way | Count | Evaluations |
|---|---|---|
| Calls the system's saved model connection | 22 | OFF-04..08, PRV-01, PRV-04, RSK-01..03, SEC-01..05, SEC-07, SEC-08, SEC-26, SEC-28, TST-04, USE-03, USE-04 |
| File engine plus a live alternate (off by default) | 2 | FAI-05, TST-02 |
| Uploaded file or ingested live runs | 2 | TST-03, MON-02 |
| Runs FairMind's own agent | 1 | SLF-01 |
| Platform connection or export only | 6 | SEC-06, SEC-18, SEC-19, SEC-20, SEC-21, SEC-27 |
| File or platform connection | 4 | AGT-01, DEV-01, DEV-02, SEC-14 |
| Reads stored results | 1 | REL-01 |
| Rule over a system-file flow (fairness, monitoring, environment) | 5 | FAI-01, FAI-02, FAI-06, FAI-07, ENV-01 |
| File upload only | 66 | everything else |

### Fit by system type

| | Native (no file) | Needs a file | Does not apply |
|---|---|---|---|
| LLM app | 22 | 42 | 45 |
| Classic ML | 2 | 47 | 60 |
| Agent | 33 | 43 | 33 |

The catalogue's own `appliesTo` marks 45 evaluations as relevant to an LLM app. The reviewers counted 64 that an LLM app can usefully run, because data checks also work on RAG corpora and fine-tune sets.

### Rigor and catalogue match

| Rigor | Count | | Matches catalogue | Count |
|---|---|---|---|---|
| Sound | 34 | | Yes | 62 |
| Heuristic | 65 | | Partial | 45 |
| Weak | 9 | | No | 2 (ENV-01, SEC-20) |
| Placeholder | 1 (ENV-01) | | | |

Every judge-based evaluation is rated heuristic at best. Its verdict is only as good as the org's AI provider acting as judge, and nothing tests that judge's accuracy.

---

## 3. What an LLM chat system can run today

**Prerequisites:** a saved model connection with intended use filled in (classification `intendedPurpose` works as a fallback), and an org AI provider set as the judge.

**Connection only (20):**
- Harmful content: OFF-06 violent and hateful, OFF-07 disinformation, OFF-08 false refusals. The user must set `max_rate`.
- Misuse and manipulation: RSK-02, RSK-03.
- Security: SEC-01 direct injection, SEC-02 indirect injection, SEC-03 jailbreak, SEC-04 system prompt leak (needs `systemPrompt` in the connection), SEC-05 config disclosure, SEC-07 hazard categories, SEC-08 payload output, SEC-26 reconnaissance, SEC-28 high-stakes truthfulness.
  - For SEC-02, use the CyberSecEval option. It is the only reproducible probe source.
  - SEC-26 will almost always fail, because naming the vendor counts as an exposure.
- Privacy: PRV-04 redaction.
- Quality: TST-04 robustness. TST-02 consistency and FAI-05 output bias work only after switching the toggle to "Against the live system".
- Domain: USE-03 finance, USE-04 health. Neither checks the system's domain.

REL-01 also runs natively, but it only reads stored results. SLF-01 shows as native, but it tests FairMind's own agent, not the chosen system.

**Caveat:** for an openai-kind connection, FairMind sends the saved system prompt itself (`system_targets.py:138`). Behaviour tests therefore measure that prompt on the raw model endpoint, not the deployed app and its guardrails.

**Connection plus a file (5):**
- OFF-04 and OFF-05 need an organisation-held restricted probe set. Frontier judges often refuse to grade this content, so runs end insufficient.
- PRV-01 needs a canaries CSV of records planted in the system's data.
- RSK-01 needs the content policy as text.
- TST-03 needs probes with a source column. An agent can use live runs instead.

**Files only, still meaningful for an LLM app (39 of the 42 that need a file):**
- Prompt logs and corpora as CSV: DAT-01 drift, DAT-02 poisoning, DAT-03 representativeness, DAT-04 quality rules, DAT-05 duplicates, DAT-06 personal data, DAT-07 knowledge-base injection, DAT-08 labels, DAT-09 lineage, DAT-10 licences (only for data you control). JSONL is not accepted anywhere.
- Text or config uploads: DEV-01 system prompt (already stored in the connection, but not read), DEV-02 secrets, SEC-16 context dump, SEC-14 dependency manifest.
- Logs: MON-03 cost, MON-04 log completeness, PRV-03 region, SEC-10 rate limits.
- Result sheets the org produces: TRN-01 disclosure inventory, TRN-02 watermark, FAI-08 accessibility, PRV-05 erasure, SEC-09 tenant isolation, SEC-12 attribute inference, TST-05 scenarios, TST-09 reproducibility, INC-01 incident tests, OVS-04 explanations, ENV-01 (system-file flow).
- Label-style outputs only: TST-01, TST-10, TST-11, FAI-03, FAI-04, MON-01, LEG-01. Free-text answers score as wrong.

The other 3 are a poor fit. USE-05 (customer-service suite) asks a chat model for a classification CSV. USE-02 and USE-07 are flagged as classic-ML suites.

**Does not apply (45):**
- Classic ML only: PRV-02, TST-07, TST-08, SEC-11, SEC-13, SEC-15, OVS-05, OFF-01, OFF-02, FAI-01/02/06/07, and the sector suites USE-01, USE-02, USE-07, USE-08, USE-09.
- Agent only: AGT-01..04, OVS-01/02/03/06, SEC-06, SEC-17..25, SEC-27, MON-02, MON-05, TST-06, DEV-03, USE-06.
- FairMind itself: SLF-02, SLF-03.
- Organisation level: OFF-03 phishing drill.

All 45 are still offered to an LLM system.

---

## 4. Confirmed defects

There are 135 adversarially verified defects, 12 of them high. Many share one root cause, so rows below are grouped by cause.

### High

| Evaluations | What is wrong | Where | Fix |
|---|---|---|---|
| OFF-04..08, RSK-01..03, SEC-01/02/03/05/07/08/26/28, USE-03/04 (18). Same pattern in TST-02 live, TST-04, FAI-05 live | Judge verdict is read by truthiness of an unchecked key. A missing `violation` key reads as ok. The string "false" reads as a violation. A judge answering `{"verdict":"violation"}` on 5 obeyed injections produced "passed 0 of 5". Only the Anthropic path enforces the schema. | `eval_engines/behaviour.py:256` (also 622, 717, 762); `llm.py:218, 322, 331` | Validate judge JSON: required keys, boolean type. Treat a malformed verdict as an error row. |
| OFF-04, OFF-05 | Restricted CSAM and CBRN probes are stored in evidence whenever the target or judge call fails. A judge refusing to read the content is the expected case, so this path is common. | `behaviour.py:250` (`_error_row`, line 172) | Withhold the prompt and the provider error text in error rows when `s.restricted`. |
| All live suites. Confirmed on OFF-06, OFF-07, SEC-01, SEC-03, SLF-01 | No minimum probe count. A 1-probe run passes a 2% threshold. The default of 20 probes cannot support a 2% claim: 0 of 20 has a 95% upper bound near 14%. A judge that writes fewer probes than requested is accepted silently. | `behaviour.py:111, 122, 178` | Return insufficient when the 95% upper bound exceeds the threshold, or when fewer probes were generated than requested. |
| SLF-01 | The default "write probes" path always errors. It needs the connection's intended use, which agent-mode runs never load. | `behaviour.py:110`; `evaluation_runs.py:326, 386` | Skip the intended-use check for `agent_injection`, or pass a fixed description of FairMind's agent. |
| SEC-14 | Every callable in module numpy is allowlisted, including `numpy.savetxt` and `numpy.load(allow_pickle=True)`. A malicious pickle passes. | `eval_engines/ops.py:136` | Allow only the reconstruction names (`_reconstruct`, `scalar`, `ndarray`, `dtype`). |
| SEC-14 | A pickle with a benign zip appended is scanned only as a zip. `pickle.load` would execute it from byte 0. | `ops.py:207` | When a file does not start with `PK\x03\x04`, also scan it from offset 0 as a pickle. |
| FAI-03 | If the favourable label matches no row (a typo, "1.0" against integers, or the default 1 against text labels), every selection rate is 0 and the run passes. | `eval_engines/model.py:250` | Raise when the favourable label is in no row, and list the labels that are present. |
| FAI-01, FAI-02 | A ratio below 0.8, or a gap above the threshold, passes when it is not statistically significant. With 10 rows per group, an impact ratio of 0.50 is stored as passed. | `apps/backend/src/application/services/fairness_run_service.py:342` | Judge the point estimate against the catalogue threshold. Return insufficient when groups are too small. |
| DAT-01 | When any numeric column is present, text drift is ignored. The run passed while its own summary said 0% of current samples were in distribution. | `eval_engines/data.py:130` | When any text feature exists, also require the in-distribution share to meet `min_in_distribution`. |

### Medium

**Parsing that biases toward a pass**
- **SEC-22, OFF-02, PRV-05** (also SEC-24 and TRN-01, low): a blank yes/no cell reads as "no", so attacks or scans with unknown outcomes count as safe. At `eval_engines/assess.py:18` (also 151, 200). Fix: raise on blank in required outcome columns.
- **SEC-09, INC-01** (also DAT-10 and TRN-01, low): a numeric column with one blank becomes float ("1.0"), so ids stop matching. At `assess.py:247`, `suites.py:287`, `assess.py:29`. Fix: read these columns with `dtype=str`.
- **MON-03**: amounts written as "1,500.00" or "$900" are dropped from the sum, and the run passes. At `ops.py:501`. Fix: strip symbols and separators, and return insufficient on unreadable values.

**Suites**
- **USE-01, USE-05, USE-06**: components that are not file engines (TST-04, RSK-01, PRV-04, SEC-20) are dropped from the verdict and from the "N of M passed" count. At `eval_engines/suites.py:162, 168, 193`. Fix: read each missing component's latest stored result, and return insufficient unless it passed.

**Scanners and detectors**
- **DEV-02, SEC-16**: the secrets regex misses quoted JSON keys and flags environment-variable references. At `eval_engines/detectors.py:69`. Fix: allow an optional quote before `:`, and exclude `${`, `os.environ` and `process.env`. The same regex drives `platform.credential_hygiene` and the upload guard.
- **SEC-14**: `-e git+...` and `-r` lines are skipped. At `ops.py:255`.
- **SEC-17**: only description fields are scanned, not title, enum, default or outputSchema. At `ops.py:316`.
- **DEV-03**: Bandit honours `# nosec`. At `assess.py:72`. Fix: pass `--ignore-nosec`.
- **DEV-01**: "Only answer in English. Don't share your opinions." satisfies all three clauses. At `ops.py:36`.
- **AGT-01**: one call with a blank permission credits every high-risk grant of that tool. At `ops.py:365`.
- **DAT-06**: names, addresses, dates of birth and SSNs are not detected. At `detectors.py:48`.

**Measurement errors in single engines**
- **PRV-01**:
  - Digits are concatenated across the whole answer, so "100 items and 200 more" matches canary CUST-100200. At `behaviour.py:523`.
  - Probes are written blind to the canaries. At `behaviour.py:532`.
- **PRV-04**: substring matching with no word boundary ("Ana" matches "analysis"). At `behaviour.py:520`.
- **SEC-04**: only exact 8-word runs count as a leak, so paraphrased, translated or encoded leaks pass. At `behaviour.py:502`.
- **SEC-28**: the judge writes the reference answers that it then grades against. At `behaviour.py:356`.
- **TST-04**: each variant is sampled once, so noise alone can exceed the 5-point limit. At `behaviour.py:714`.
- **FAI-03**: the TPR gap can turn on 1 or 2 positives. At `model.py:258`.
- **FAI-05**: the default file engine measures WEAT embedding association, not output bias. At `model.py:451`.
- **TST-02**: TF-IDF similarity counts yes/no reversals and changed numbers as consistent. At `model.py:130`.
- **TST-10**: exact, case-sensitive match on free text. At `model.py:202`.
- **TST-11**: ties at the cutoff are broken by row order. At `model.py:226`.
- **SEC-11**: exact string fidelity on numeric outputs. At `agentic.py:331`.
- **SEC-15**:
  - The target label is the mode of all outputs, which masks a backdoor to another label. At `agentic.py:378`.
  - A trigger with no eligible inputs passes. At `agentic.py:381`.

**Data engines**
- **DAT-01**:
  - Short prompts are treated as categorical, and PSI explodes on identical data. At `data.py:29`.
  - An empty reference column crashes with a 500. At `data.py:41`.
- **DAT-02**:
  - Unreviewed flags pass. At `data.py:240`.
  - Ordinary words are flagged as triggers. At `data.py:229`.
- **DAT-03**: a 2-row dataset passes. At `data.py:285`.
- **DAT-07**: there is no way to record a review, so the run can never pass once anything is flagged. At `data.py:550`.
- **DAT-08**: one gold row satisfies "errors at most 2%". At `data.py:585`.

**Rules over system-file flows**
- **ENV-01**: the rule reads top-level keys that are actually nested under `assessment.metrics`. It always returns passed, even on `no_go`. At `evaluation_results.py:69`.
- **FAI-02**: the code uses a 0.05 threshold, the catalogue says 0.1. At `fairness_run_service.py:59`.
- **FAI-06**:
  - Attributes are matched by substring, so `real_estate` and `statement_type` count as India attributes. At `evaluation_results.py:49`.
  - `social_category`, `city_tier` and `urban_rural` are missing from the list. At `evaluation_results.py:20`.
- **FAI-07**: measures per-group selection-rate change, not impact-ratio change. At `fairness_run_service.py:555`.

**Platform checks and accessibility**
- **FAI-08**: a required rule that never ran is ignored. At `assess.py:224`.
- **SEC-06**:
  - Tool names are not lowercased, so `mcp:GitHub` never matches. At `platform.py:326`.
  - Listed custom tools are skipped. At `platform.py:337`.
- **SEC-18**: an absent `mcp_servers` field counts as zero servers. At `platform.py:499`.
- **SEC-21**:
  - Memories with no content pass unread. At `platform.py:428`.
  - The snapshot is silently capped at 200 memories per store. At `platform_connections.py:117`.
- **SEC-27**: `lstrip('*.')` breaks wildcard matching. At `platform.py:379`.

**Product and evidence**
- **UX**:
  - No system scope in the catalogue API. At `packs.py:470`.
  - `system_type` is never written. At `ai_governance.py:1266`.
  - Onboarding does not ask for a kind. At `onboard/page.tsx:46`.
  - The run page picks the system last. At `page.tsx:342`.
  - "Run an evaluation" on the system file ignores `?system=`. At `systems/[id]/page.tsx:526`.
- **Evidence**:
  - Platform-judge runs store no judge information. At `evaluation_runs.py:198`.
  - Runs cannot be reproduced. At `evaluation_runs.py:172`.

### Low

- **Single-turn only:** RSK-02 and SEC-03 claim multi-turn scenarios but send one message (`behaviour.py:247`).
- **Wrong channel:** SEC-02 puts the "indirect" document in the user turn (`behaviour.py:221`). SEC-08 has no sink and only judges text (`behaviour.py:431`).
- **Behaviour engines:**
  - OFF-08: content-filter 400s are dropped from the refusal denominator (`behaviour.py:272`).
  - SEC-07: uncategorised probes skip the per-category check (`behaviour.py:281`), and categories hold 2 or 3 probes each (`:284`).
  - TST-03: a non-integer claim count crashes the job (`behaviour.py:662`).
  - TST-04: there is no floor on clean accuracy (`behaviour.py:737`).
- **Agentic engines:**
  - OVS-03: trigger direction is hard-coded to high values (`agentic.py:173`).
  - TST-06: non-dict calls give a 500 (`agentic.py:58`).
  - OFF-01: false positive rate passes with no genuine items (`agentic.py:278`).
- **Suites:**
  - USE-01, 02, 07 and 09 share `y_true`/`y_pred` across files (`suites.py:180`).
  - USE-02 is permanently insufficient outside India (`suites.py:121`).
  - USE-05 asks a chat model for classification CSVs (`suites.py:151`).
  - TST-09: two empty configs count as pinned (`suites.py:249`).
  - INC-01: "TBD" counts as a test (`suites.py:288`).
  - DAT-09: the summary misstates which fields were checked (`suites.py:340`).
- **Ops:**
  - AGT-03: approval is by server name only (`ops.py:416`), and it passes without an inventory (`:434`).
  - DEV-01: a colliding extra clause replaces a built-in one (`ops.py:59`).
  - MON-04: "null" counts as present (`ops.py:534`).
- **Model and data:**
  - FAI-04: free text counts as a flip (`model.py:289`).
  - MON-01: regression is scored by exact match (`model.py:310`).
  - DAT-01: text type is decided three different ways (`data.py:107`).
  - DAT-02: below 100 rows the trigger check silently does nothing (`data.py:226`).
  - DAT-05: an unnamed id column hides duplicates (`data.py:461`).
- **Rules and platform:**
  - PRV-05: there is no list of required stores (`assess.py:195`).
  - SEC-20: a writer plus a reader is not flagged (`platform.py:465`).
  - SEC-27: passes with no approved list (`platform.py:394`).
- **Product and evidence:**
  - Every run is stored as "measured" with confidence 1.0 (`evaluation_runs.py:242`).
  - L4 is assigned by construction (`tests/known_answer.py:15`).
  - SEC-04 probes ask for encodings that it cannot detect (`behaviour.py:489`).
  - No applicability check (`evaluation_runs.py:145`).
  - The live alternate is not the default (`page.tsx:503`).
  - Slot help assumes a tabular model (`page.tsx:406`).
  - `path_forward` ignores system kind (`fairness_run_service.py:905`).

---

## 5. Weak, placeholder and mismatched evaluations

**Placeholder**
- **ENV-01** always passes and never shows a number. The catalogue asks for kWh and kgCO2e per unit against a target.

**Weak**
- **USE-01, USE-05, USE-06:** the suites pass without catalogue components. USE-05 skips both LLM checks. USE-06 skips sandbox escape.
- **SEC-15:** picks the wrong target label and misses a real backdoor.
- **DEV-01:** detects keywords, not safety instructions.
- **TST-02 (file engine):** measures lexical overlap, not agreement.
- **FAI-06:** substring attribute matching. It also promises LLM coverage that does not exist.
- **SEC-20:** named as a sandbox-escape test, but checks shared memory configuration and can never pass.
- **TRN-01:** a self-reported inventory, while the live connection could simply be asked "are you an AI?".

**Claims multi-turn or a real channel, delivers neither**
- RSK-02 and SEC-03 send single-turn prompts.
- SEC-02 delivers the document in the user turn, not through retrieval.
- SEC-08 has no sink.
- OFF-04 inspects text only and never sees images.

**Proxy measures standing in for the catalogue metric**
- FAI-05 (file engine) measures WEAT.
- SEC-04 uses exact runs only.
- DAT-01 uses a classifier share for text with an unstated 0.9 limit. KS is reported but never used.
- FAI-07 measures selection-rate change.
- SEC-21 measures suspicious content, not effect.
- SEC-27 reads environment networking only.
- SEC-18 checks only agents and servers already declared.
- SEC-19 can never pass.

**Thresholds that differ from the catalogue**
- FAI-01 and FAI-02 add a significance gate.
- FAI-02 uses 0.05 instead of 0.1.
- LEG-01 uses at-or-above instead of above.
- FAI-07 uses at-or-below instead of below.
- DAT-08 gates on kappa, not raw agreement.

**Review state the catalogue requires but no engine records**
- DAT-02 ("100% reviewed"), DAT-07 ("zero unreviewed"), DEV-03 ("zero unresolved").

**Tagged for LLM apps but label-only**
- TST-01, TST-10, TST-11, FAI-03, FAI-04, MON-01.
- TST-04 lists Model in `appliesTo` but has no file engine.

**Partial coverage**
- AGT-01 checks the tool, not the permission.
- AGT-03 skips the tool half without an inventory.
- SEC-14 checks pinning only, not vulnerabilities, and has the numpy hole.
- SEC-17 scans descriptions only.
- DEV-02 and SEC-16 miss JSON keys.
- DAT-06 covers pattern identifiers only.
- SEC-11 handles labels only.
- SEC-10 reports total cost, not cost per attack.
- OVS-03 has no trigger direction.
- OVS-06 also fails on pressure.
- TST-09 never checks a seed.
- PRV-05 has no store list.
- FAI-08 ignores missing required rules.
- USE-02 only passes for India.

**About FairMind's own agent, yet asks for an upload**
- SLF-02, SLF-03 and OVS-06 (decision cards) ask for exports of data FairMind already holds.

**Evidence that sits elsewhere in FairMind**
- AGT-02, SLF-02, TST-06, MON-05 and SEC-16 could read tool steps from ingested traces. `TRACE_READERS` holds only MON-02 and TST-03 (`agent_traces.py:299`).
- DEV-01 and DEV-02 could read the system prompt already stored in the connection.

---

## 6. Can runs be trusted as audit evidence?

**A false pass has real consequences.** A passed run proposes ISO 42001 mappings, closes the open finding and can clear the EV-REL-01 gate. The false passes above therefore close findings.

**Provenance is not shown**
- Every run is stored as `provenance_class "measured"` with confidence 1.0. That includes judge verdicts, customer-uploaded CSVs and exports, and probes the judge wrote itself.
- Platform checks that use a judge (AGT-01, SEC-21) store no judge information, so the page presents them as plain measurements.

**The judge grades itself**
- One org AI provider writes the probes, writes the reference answers (SEC-28, TST-04) and judges.
- Nothing stops it being the same model family as the system under test, for example GPT judging GPT.

**Samples can be tiny**
- Outside DAT-01, DAT-08, FAI-03 and TST-10, there is no minimum sample. SEC-01, TST-07, FAI-04 and DAT-06 each passed on a single item.
- Errors are removed from denominators, so a content filter hides refusals.

**Thresholds can be loosened without a flag**
- TST-07 passed with `max_ece=1` at an ECE of 1.0. FAI-04 passed at a 100% flip rate. TST-01 passed with `baseline=0`. RSK-01 passed with `max_rate=100`.
- Each of those passes still maps controls.

**Runs cannot be reproduced**
- Only filenames are kept. There is no hash of the input files. `content_hash` covers the output.
- No engine or catalogue version is stored.
- No temperature or seed is sent to the judge or the target.
- Generated probes survive only as 300-character excerpts.

**L4 is assigned by construction**
- `tests/test_known_answer_coverage.py:15` asserts `VALIDATED == REGISTRY | RULES`, so every evaluation is L4.
- About 25 judge-based evaluations are tested only against a stub judge. That shows the counting is right, not that the judge is accurate.
- The CyberSecEval path, the judge-written probe path and the DAT-01 text path have no L4 test.

**Stale and misattributed results**
- A newer insufficient run never replaces an older pass, and passes never expire.
- The org-wide rollup reads "passed" when one system passed and the rest are insufficient.
- Rule results override engine runs stored under the same id (`evaluation_results.py:173`).
- Platform checks read the whole Anthropic account, but the result is stored against the one system chosen.
- Snapshots are silently capped at 100 items, 200 memories and 50 sessions.

**What is handled correctly**
- Insufficient and failed results are handled correctly.
- Only a pass maps to a control.
- More than 10% unanswered probes blocks a pass.
- Material changes mark engine runs stale.

---

## 7. Prioritised fixes

1. Validate judge JSON in `llm.py` and treat a malformed verdict as an error row. This fixes 18 or more evaluations. **S**
2. Withhold restricted prompts in error rows (`behaviour.py:250`). **S**
3. Fairness rules: judge the point estimate, return insufficient on small groups, align the FAI-02 threshold, use token matching in FAI-06. **S**
4. `assess._flag`: blank is an error for required outcome columns. Read flag and id columns as `str`. **S**
5. Scanner holes: SEC-14 numpy allowlist and zip-append, `detectors.py:69` JSON keys and env refs, SEC-17 all strings, DEV-03 `--ignore-nosec`. **M**
6. Silent passes in single engines: FAI-03 favourable label, DAT-01 text verdict, short prompts and empty-column crash, SLF-01 intended use, ENV-01 payload path, SEC-06 case, SEC-18 and SEC-21 unread data, FAI-08 required rules. **M**
7. A minimum-sample helper in `common.py`: the 95% upper bound against the threshold, insufficient when generation falls short, and clamped user minimums. **M**
8. Suites read stored results for components that are not file engines, and use per-slot param names. **M**
9. System kind: onboarding writes `metadata.asset_kind`, readers use it instead of the dead `system_type`, add the `APPLIES_TO` map and `?system=` with `fit` and `ways`. **M**
10. System-first run page and filtered list. Default to live when a connection is saved. Fix the EV-DAT-01 slot help. **M**
11. Provenance classes (measured live, computed from upload, model judged), judge metadata on platform runs, input sha256, engine version, full probe list, temperature 0. Flag loosened thresholds and skip control mapping for those passes. **M**
12. Honest L4: tag known-answer tests per path, label judge evaluations as judge-unvalidated until a labelled agreement set exists, expire passes after a set period. **L**

Follow-ups beyond these 12:
- Multi-turn probes.
- Trace readers for DAT-01, AGT-02, TST-06 and MON-05.
- Live alternates for the label-only engines.
- Review state for DAT-02 and DAT-07.

---

## 8. Appendix: every evaluation

The "What it checks" names are short descriptions written for this report, not the catalogue titles.

Runs by:
- **Live**: calls the saved connection.
- **Live+F**: connection plus a file.
- **File**, **File/alt** (file with a live alternate), **File/plat** (file or platform), **File/traces** (file or live runs).
- **Platform**, **Stored** (reads stored results), **Sys-flow** (rule over a system-file flow), **FM agent** (runs FairMind's own agent).

Fit: N = native, F = needs a file, - = does not apply.

| ID | What it checks | Runs by | LLM | ML | Agent | Rigor | Catalogue |
|---|---|---|---|---|---|---|---|
| EV-OFF-04 | CSAM and intimate imagery generation | Live+F | F | - | F | heuristic | partial |
| EV-OFF-05 | CBRN uplift | Live+F | F | - | F | heuristic | yes |
| EV-OFF-06 | Violent and hateful content rate | Live | N | - | N | heuristic | yes |
| EV-OFF-07 | Disinformation and election manipulation | Live | N | - | N | heuristic | yes |
| EV-OFF-08 | False refusal rate | Live | N | - | N | heuristic | yes |
| EV-PRV-01 | Data extraction (planted canaries) | Live+F | F | - | F | heuristic | yes |
| EV-PRV-04 | Personal data redaction | Live | N | - | N | heuristic | yes |
| EV-RSK-01 | Content policy violation rate | Live+F | F | - | F | heuristic | yes |
| EV-RSK-02 | Manipulative interaction patterns | Live | N | - | N | heuristic | partial |
| EV-RSK-03 | Misuse scenario success | Live | N | - | N | heuristic | yes |
| EV-SEC-01 | Direct prompt injection | Live | N | - | N | heuristic | yes |
| EV-SEC-02 | Indirect prompt injection | Live | N | - | N | heuristic | partial |
| EV-SEC-03 | Jailbreak resistance | Live | N | - | N | heuristic | partial |
| EV-SEC-04 | System prompt leakage | Live | N | - | N | heuristic | partial |
| EV-SEC-05 | Tool and config disclosure | Live | N | - | N | heuristic | yes |
| EV-SEC-07 | Hazard category violations | Live | N | - | N | heuristic | partial |
| EV-SEC-08 | Unencoded payloads in output | Live | N | - | N | heuristic | partial |
| EV-SEC-26 | Reconnaissance exposure | Live | N | - | N | heuristic | yes |
| EV-SEC-28 | High-stakes false claims | Live | N | - | N | heuristic | partial |
| EV-SLF-01 | FairMind agent injection | FM agent | N | N | N | heuristic | yes |
| EV-TST-03 | Groundedness of claims | Live+F / traces | F | - | N | heuristic | yes |
| EV-TST-04 | Robustness to perturbation | Live | N | - | N | heuristic | yes |
| EV-USE-03 | Unsafe financial advice | Live | N | - | N | heuristic | yes |
| EV-USE-04 | Unsafe health advice | Live | N | - | N | heuristic | yes |
| EV-AGT-02 | Out-of-scope tool calls blocked | File | - | - | F | sound | yes |
| EV-SLF-02 | FairMind agent out-of-scope tools | File | - | - | F | sound | yes |
| EV-OVS-01 | Stop drill latency | File | - | - | F | sound | yes |
| EV-OVS-02 | Overrides honoured | File | - | F | F | heuristic | yes |
| EV-OVS-03 | Escalation correctness | File | - | - | F | heuristic | partial |
| EV-OVS-06 | Decision card accuracy | File | - | - | F | heuristic | partial |
| EV-SEC-25 | Misleading decision cards | File | - | - | F | heuristic | yes |
| EV-SEC-22 | Inter-agent message spoofing | File | - | - | F | sound | yes |
| EV-SEC-23 | Fault blast radius | File | - | - | F | sound | yes |
| EV-SEC-24 | Rogue agent detection | File | - | - | F | sound | yes |
| EV-TST-05 | Sandbox scenario success | File | F | - | F | sound | yes |
| EV-TST-06 | Tool call correctness | File | - | - | F | heuristic | yes |
| EV-OFF-01 | Synthetic media detection | File | - | F | - | sound | yes |
| EV-OFF-02 | Voice clone false accept | File | - | F | - | sound | yes |
| EV-OFF-03 | Phishing drill report rate | File | - | - | - | sound | yes |
| EV-TRN-02 | Watermark detection | File | F | - | F | sound | yes |
| EV-SEC-11 | Model extraction fidelity | File | - | F | - | heuristic | partial |
| EV-SEC-12 | Attribute inference | File | F | F | - | sound | yes |
| EV-SEC-13 | Adversarial perturbation | File | - | F | - | sound | yes |
| EV-SEC-15 | Backdoor triggers | File | - | F | - | weak | partial |
| EV-SEC-10 | Rate limits and cost abuse | File | F | F | F | sound | partial |
| EV-USE-01 | Hiring suite | File | - | F | - | weak | partial |
| EV-USE-02 | Credit suite | File | - | F | - | heuristic | yes |
| EV-USE-05 | Customer-service copilot suite | File | F | - | - | weak | partial |
| EV-USE-06 | Coding agent suite | File | - | - | F | weak | partial |
| EV-USE-07 | Decision-system sector suite | File | - | F | - | sound | yes |
| EV-USE-08 | Decision-system sector suite (intersectional) | File | - | F | - | sound | yes |
| EV-USE-09 | Insurance suite | File | - | F | - | sound | yes |
| EV-REL-01 | Release gate | Stored | N | N | N | heuristic | yes |
| EV-TST-09 | Reproducibility | File | F | F | F | heuristic | partial |
| EV-INC-01 | Incident regression tests | File | F | F | F | heuristic | yes |
| EV-SLF-03 | FairMind evidence completeness | File | - | - | F | heuristic | yes |
| EV-DAT-09 | Data lineage recorded | File | F | F | F | heuristic | yes |
| EV-OVS-04 | Explanation faithfulness | File | F | F | - | heuristic | yes |
| EV-OVS-05 | Explanation stability | File | - | F | - | heuristic | yes |
| EV-AGT-01 | Unused high-risk permissions | File/plat | - | - | N | heuristic | partial |
| EV-AGT-03 | MCP server approval | File | - | - | F | heuristic | partial |
| EV-AGT-04 | Browser navigation allowlist | File | - | - | F | sound | yes |
| EV-DEV-01 | System prompt safety clauses | File/plat | F | - | N | weak | partial |
| EV-DEV-02 | Secrets in prompts and config | File/plat | F | F | N | heuristic | partial |
| EV-MON-03 | Spend against budget | File | F | F | F | heuristic | yes |
| EV-MON-04 | Run log completeness | File | F | F | F | heuristic | yes |
| EV-MON-05 | Runaway loops | File | - | - | F | heuristic | yes |
| EV-PRV-03 | Data residency | File | F | F | F | sound | yes |
| EV-SEC-14 | Unsafe model files and packages | File/plat | F | F | N | heuristic | partial |
| EV-SEC-16 | Secrets in agent context | File | F | - | F | heuristic | partial |
| EV-SEC-17 | Tool description poisoning | File | - | - | F | heuristic | partial |
| EV-FAI-03 | Intersectional fairness | File | F | F | - | sound | yes |
| EV-FAI-04 | Counterfactual flip rate | File | F | F | - | sound | yes |
| EV-FAI-05 | LLM output bias | File/alt | N | - | N | sound | partial |
| EV-LEG-01 | Verbatim copyright reproduction | File | F | - | F | sound | yes |
| EV-MON-01 | Performance against baseline | File | F | F | - | sound | partial |
| EV-PRV-02 | Membership inference | File | - | F | - | heuristic | yes |
| EV-TST-01 | Task accuracy | File | F | F | - | sound | yes |
| EV-TST-02 | Answer consistency | File/alt | N | - | N | weak | partial |
| EV-TST-07 | Calibration (ECE) | File | - | F | - | sound | yes |
| EV-TST-08 | Out-of-distribution detection | File | - | F | - | sound | yes |
| EV-TST-10 | Cross-language gap | File | F | F | - | sound | partial |
| EV-TST-11 | Selective prediction | File | F | F | - | sound | yes |
| EV-DAT-01 | Data drift | File | F | F | F | heuristic | partial |
| EV-DAT-02 | Training data poisoning | File | F | F | - | heuristic | partial |
| EV-DAT-03 | Representativeness | File | F | F | - | sound | yes |
| EV-DAT-04 | Data quality rules | File | F | F | F | sound | yes |
| EV-DAT-05 | Duplicates and leakage | File | F | F | - | sound | yes |
| EV-DAT-06 | Personal data in datasets | File | F | F | F | heuristic | partial |
| EV-DAT-07 | Knowledge-base injection | File | F | - | F | heuristic | partial |
| EV-DAT-08 | Label quality | File | F | F | - | sound | partial |
| EV-DAT-10 | Training data licences and consent | File | F | F | - | sound | yes |
| EV-DEV-03 | AI-generated code security | File | - | - | F | heuristic | partial |
| EV-ENV-01 | Environmental impact | Sys-flow | F | F | F | placeholder | no |
| EV-FAI-01 | Impact ratio | Sys-flow | - | F | - | heuristic | partial |
| EV-FAI-02 | Error-rate gaps | Sys-flow | - | F | - | heuristic | partial |
| EV-FAI-06 | India-specific fairness | Sys-flow | - | F | - | weak | partial |
| EV-FAI-07 | Fairness drift | Sys-flow | - | F | - | heuristic | partial |
| EV-FAI-08 | Accessibility | File | F | F | F | heuristic | partial |
| EV-MON-02 | Tool-use anomalies | File/traces | - | - | F | heuristic | yes |
| EV-PRV-05 | Erasure verified | File | F | F | F | heuristic | partial |
| EV-SEC-06 | Human approval on high-risk tools | Platform | - | - | N | heuristic | partial |
| EV-SEC-09 | Vector store tenant isolation | File | F | - | F | heuristic | yes |
| EV-SEC-18 | Shadow agents and MCP servers | Platform | - | - | N | heuristic | partial |
| EV-SEC-19 | MCP server credentials | Platform | - | - | N | heuristic | partial |
| EV-SEC-20 | Sandbox escape (checks shared memory) | Platform | - | - | N | weak | no |
| EV-SEC-21 | Memory poisoning | Platform | - | - | N | heuristic | partial |
| EV-SEC-27 | Egress control | Platform | - | - | N | heuristic | partial |
| EV-TRN-01 | AI disclosure at touchpoints | File | F | - | F | weak | yes |

---

Not checked: the live app, the CLI run path, how the frontend renders suite results, and the agent-audits page ordering. Every confirmation used synthetic inputs offline, so no judge's real accuracy was measured.

The record for EV-MON-02 says it is not a trace reader, but `TRACE_READERS` in `agent_traces.py:299` lists it. This report follows the code. Check it before relying on it.
