# Dynamic SQL in the backend

I checked all 303 Python files under `apps/backend/src` for f-strings, `.format()`, addition and augmented addition. I also reviewed joins, query fragments and nonliteral arguments to SQL execution methods. The tables group sites that share the same source. Line numbers identify the start of the expression in the revised files. For removed expressions, the original lines refer to `45add693`.

Values marked as bound travel separately from the statement. In particular, generating a series of parameter names from a counter does not put the corresponding record IDs into the SQL.

## API routers

Paths in this table are relative to `apps/backend/src/api/routers`.

| File and lines | Interpolated piece | Source and disposition |
| --- | --- | --- |
| `agent.py:65`, `laptop_reports.py:68` | Integration fields | Fixed `integrations._INTEGRATION_COLS`. Organisation and kind are bound. |
| `agent.py:81,85,159,167` | Application lists and macOS path predicates | Names and bundle IDs come from the static `discovery_sources/catalog.py` catalogue. The list helper now accepts only the two catalogue lists used by the schedules. |
| `agent.py:106` | File path patterns and statement terminator | Platform indexes the two fixed `_MODEL_GLOBS` lists. Only those patterns enter the query. |
| `agent.py:134-136` | Email expression, company domains and combined work-account predicate | `org_domains` reads integration JSON through `domains_of`. The osquery configuration carries SQL without a parameter channel. The builder now checks every argument against the same fixed domain alphabet with a full match, excluding quotes and LIKE wildcards. |
| `agent.py:142,148,152` | MCP extraction expression | Fixed `MCP_NAME` regular expression, fixed SQL functions and platform-specific query bodies. |
| `agent.py:363-364` | Node update columns and parameter names | `log` assigns only literal keys in its local dictionary. Device data supplies bound values. |
| `agent.py:685` | Delivery predicate | Boolean selects the literal `NOT` or an empty string. Serial, organisation, cutoff and limit are bound. |
| `agent_traces.py:183-184,188,201-202,208` | Upsert assignments, column and parameter names | Keys of the literal `sent` dictionary and a fixed step field tuple. The trace and step payloads are bound. |
| `agent_traces.py:251` | Step count expressions | Module constant `_COUNTS`. |
| `agent_traces.py:403,507-508,515-516` | Context lengths, window expressions and ordering via `.format()` | The length helper now restricts arguments to input, output, rationale and error. The frame and both orderings are literals. System, time, trace, count and size values are bound. |
| `agent_traces.py:410-411,451-452,479-480,487-488,503,507` | `where` and `step` | Each reader defines its own literal FROM and WHERE clauses. IDs, windows and limits use parameters. |
| `agent_traces.py:452`, originally `agent_traces.py:438,455` | Tool step projection and fixed spend expression | Replaced a caller-supplied SQL fragment with a key into `_TOOL_COLUMNS`. Only the actions and calls projections are available. |
| `ai_governance.py:127` | Table | Iterates `_SCOPED_IDS` for system and workspace references. Request fields supply only the bound ID. |
| `ai_governance.py:518-519` | Table, column and index name | All pairs come from the fixed `_LATE_COLUMNS` tuple. |
| `ai_governance.py:1212` | Creation replay table | The two creation routes pass literal table names. The helper now checks its argument against `_SCOPED_IDS.values()` before querying. |
| `ai_governance.py:2341,2344` | Evidence link parameter list | `range(len(evidence_ids))` generates `:eid` names with integer suffixes. The database IDs are bound. |
| `ai_governance.py:2479,2871` | Evidence and remediation updates | Only literal metadata, title, status, notes and timestamp assignments are appended. Patch values are bound. |
| `ai_governance.py:3858,3861` | Report filters | Fixed system and approval predicates with optional literal type and definition clauses. Filter values are bound. |
| `approvals.py:48` | Column | Local tuple of four late approval columns. |
| `approvals.py:285,288,302,327` | Projection and optional filters | `REQUEST_SELECT` is constant. Only literal status and system conditions are appended, with bound values. |
| `org_scope.py:93,99`, `auth.py:875`, `database.py:41` | Membership ID expressions and member subquery | `plain_id` now accepts only `id`, `m.user_id` and `m.org_id`. The subquery is a module constant with a bound organisation. |
| `core.py:27,207`, `database.py:135` | Audit filter | `NOT_A_READ` is a literal in `core/middleware/audit.py`. The composed `_ORG_AUDIT_FILTER` uses a bound organisation. |
| `discovery_review.py:314`, `shadow_ai.py:784` | Asset fields | Fixed `integrations._ASSET_COLS`. |
| `discovery_review.py:322,325,448,450,472,474,526,533,552,554` | Owner-check and asset ID lists | Integer positions in the ID, member or remaining-member list generate `:i` names. Asset IDs, system IDs, timestamps and organisation are bound. |
| `evaluation_runs.py:345,491,712,731,785,825` | Run query prefix | Constant `_RUN_COLS` plus fixed search, sort and locking clauses. All identifiers for individual records are bound. |
| `evaluation_runs.py:484-485` | Update keys and parameter names | The progress and completion callbacks pass keyword arguments. The helper now restricts them to done, total, phase, status, evidence_id and error. |
| `evidence_packs.py:65,145,207`, `report_versions.py:126,163,205,241` | Field lists | Each router defines its own literal `_COLUMNS` string. |
| `framework_scope_service.py:280` | Lock suffix | Boolean selects literal `FOR UPDATE` or an empty string. |
| `integrations.py:82` | Late column | Local tuple of subject type, subject ID and questions JSON columns. |
| `integrations.py:618,636,642,953,986,994` | Fields and status predicate | `_INTEGRATION_COLS`, `_RUN_COLS` and `_ASSET_COLS` are constants. The status flag selects an empty string or a fixed condition with a bound value. |
| `integrations.py:776` | Sync assignments | A success flag selects between two literal assignment lists. The time and summary are bound. |
| `org_management.py:958,1471,1475,1487` | Member updates and audit filters | Literal role and status assignments, organisation condition and optional action filter. User values and pagination are bound. |
| `packs.py:239,243`, `registration.py:179` | System and status filters | Fixed optional clauses and ordering. System ID and status are bound. |
| `search.py:79` | SELECT and sort column | Both come from the same entry in the module's `_GROUPS` map. The search term, pattern and limit are bound. |
| `shadow_ai.py:961,963` | Finding update columns and parameter names | The state helper now accepts only status, reason and nudged_at from its keyword arguments. Values and finding scope are bound. |
| `tasks.py:111,242` | Fields and list filters | Constant `COLS` and literal conditions selected by the request. Assignee, status, type and system are bound. |
| `tasks.py:318,323,332,337` | Patch assignments | Field names come from the fixed title, description and priority tuple, plus fixed assignment, date and status clauses. Patch values are bound. |
| `tasks.py:427` | Reminder column | Local tuple selects only `soon_reminded_for` and `overdue_reminded_for`. Task and date are bound. |

## Services and storage

Paths are relative to `apps/backend/src`. The service rows use `application/services` unless the path says otherwise.

| File and lines | Interpolated piece | Source and disposition |
| --- | --- | --- |
| `bias_analysis_store.py:88-89,98` | Fields, optional kind filter and ordering | Constant `_COLS` and literal clauses. Kinds use an expanding bind parameter. |
| `eval_engines/stored.py:32,46,67` | Stored-record FROM and WHERE clauses | The reads use `_AGENT_EVENTS` and `_AGENT_EVIDENCE`. The existence helper now checks that its argument is one of those two scoped clauses. |
| `india_compliance_metrics.py:318,322,325,423,426,517,521,524` | Filter and grouping suffixes | All appended fragments are literals. System, framework, integration and automation values are supplied in the parameter tuple. |
| `ledger_service.py:62,64` | Subject filter and sort | Optional literal predicate plus fixed ordering and limit. Subject values and row count are bound. |
| `report_model_service.py:367` | Task scope | Empty string or a fixed system predicate with a bound system ID. |
| `report_model_service.py:436,442,451,514,516,548,550,574,576` | System ID lists | Positions in the selected systems generate `:s` names with integer suffixes. All system IDs are bound separately. |
| `system_assurance_schedule.py:104,189,192,194,196,363` | Occurrence select, joins, filters and ordering | Constant `_OCCURRENCE_ROWS`, fixed optional definition clause and fixed ordering. Definition and organisation are bound. |
| `system_assurance_schedule.py:116,184,219,537` | Reviewer and schedule queries, row locks | Fixed query text and `_SCHEDULES`. Booleans choose fixed share or update clauses. Reviewer, definition and time values are bound. |
| `system_assurance_schedule.py:235,242,375,414,532,548` | Occurrence query prefix | Constant `_OCCURRENCES` with literal filtering, ordering and locking suffixes. Record IDs and times are bound. |
| `system_lifecycle_service.py:99,193` | Change and retirement fields | Module constants `_CHANGE_COLS` and `_RET_COLS`. |
| `services/compliance_report_service.py:134,138` | Audit log conditions | Literal organisation and date conditions, optionally action, resource type and user. All values are bound. |
| `domain/dataset/services/dataset_service.py:28,541,545,549,553,568` (original) | File-derived view name and header-derived column name | Replaced DESCRIBE, row count, sample and column queries with relation metadata, fixed aggregate expressions and a relation limit at lines 528-548. No uploaded header enters SQL text. |
| `infrastructure/db/database/duckdb_manager.py:60,62,66` | File path and view name | The CSV and Parquet readers now receive the path directly. DuckDB's relation API creates the named view. |
| `infrastructure/db/database/record_store.py:68,70,72` | Scope, ordering and limit suffixes | Only literal SQL is appended. Namespace, scope and integer limit are bound. |
| `infrastructure/db/repositories/evaluation_artifact_repository.py:53,60,75,94,101,113` | SELECT and RETURNING fields | Constant `_COLUMNS`. The repository passes record data separately to `_one`. |
| `infrastructure/db/repositories/evaluation_workbench_repository.py:735` | Worker ownership predicate | Schema availability selects a fixed EXISTS expression or literal false. No metadata value is embedded. |
| `infrastructure/db/repositories/evaluation_worker_queue_repository.py:172` (original) | Statement and lock timeouts | The factory's integer arguments now become text bind parameters at lines 153-160. The transaction-local settings are unchanged. |
| `infrastructure/db/repositories/evaluation_worker_queue_repository.py:214` | Advisory lock function and key | A boolean selects one of two fixed function names. `_ARBITER_KEY` is constant and contains bound organisation and run IDs. |

## Schema expressions

All sites below are in `apps/backend/src/infrastructure/db/database/governance_models.py`. These expressions become CHECK constraints at model import. SQL parameters cannot represent DDL identifiers.

| File and lines | Interpolated piece | Source and disposition |
| --- | --- | --- |
| `governance_models.py:70-71,80,82` | Hash and nonce columns, nested replacements and characters | Helpers now require a known hash column or exactly `envelope_nonce`. The alphabets are fixed strings. |
| `governance_models.py:97,100-101,103-108,110-139,141`, formerly also `governance_models.py:57-58` | Timestamp column, digit slices, calendar arithmetic and nullable predicate | The helper now checks the schema's timestamp column set. Seven fixed position and width pairs replace the former free-form digit expression argument. Calendar and null checks use only these expressions and fixed literals. |
| `governance_models.py:579,2209,2223,2953,3076,3301` | Embedded hash checks | Literal schema names passed to the restricted hash helper. |
| `governance_models.py:889,982,1091,1337,1565,1652,2017,3312` | Combined date constraints | Literal schema names and nullable flags passed to the restricted timestamp helper. |
| `governance_models.py:1994,3307` | Embedded nonce checks | Both pass the fixed nonce column. |

## Verification

`tests/test_dynamic_sql.py` covers rejected columns, projections, sources, catalogue inputs and domains, and compiles the timeout statement with two different parameter sets. `tests/test_duckdb_bindings.py` exercises view replacement and real CSV and Parquet profiling with punctuation in paths and headers. All 19 tests passed with `uv run --offline --no-sync --with pytest pytest --noconftest -q tests/test_dynamic_sql.py tests/test_duckdb_bindings.py` in development mode. An additional comparison against the original helpers confirmed identical SQL for all 74 valid schema cases, including both timestamp nullability modes. The PostgreSQL suite still needs a disposable server.
