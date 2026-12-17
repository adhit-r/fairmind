# Routes returning HTTP 501

Searched the four client trees for paths, path segments, and references to the endpoint constants. A URL declaration alone does not send a request. All routes below are relative to `/api/v1`. Frontend file references are relative to `apps/frontend/src`.

```sh
rg -ni 'datasets|provenance|/dna\b|/metrics\b|/test/image|/test/text|/templates|/libraries/|/india/|gender_bias|custom_templates|/violations/.+acknowledge|/compliance/reports|country-metrics|/auth/users' apps/{frontend/src,cli,sdk,mcp}
rg -n 'testImage|testText|installLibrary|countryMetrics|\.templates\b|\.biasDetection\b|\.monitoring\b|\.auth\.users|API_ENDPOINTS\[' apps/{frontend/src,cli,sdk,mcp}
```

## Removed 13 operations

| Router | Method and path | Caller check |
| --- | --- | --- |
| `datasets.py` | GET `/datasets/`, GET and DELETE `/datasets/{dataset_id}`, POST `/datasets/{dataset_id}/validate`, GET `/datasets/{dataset_id}/schema` | No calls. `lib/api/hooks/useDatasets.ts:52,88` uses `/core/datasets` via `lib/api/endpoints.ts:224-225`. Upload and cleanup remain mounted on the datasets router. |
| `provenance.py` | GET `/provenance/{model_id}/dna` | No DNA request. The hook calls the parent route. |
| `monitoring.py` | GET `/monitoring/metrics` | Only a declaration at `lib/api/endpoints.ts:230`. POST and per-model GET remain. |
| `bias_detection.py` | POST `/bias-detection/test/image`, `/bias-detection/test/text`, `/bias-detection/templates` and `/bias-detection/libraries/{library_name}/install` | Declarations at `lib/api/endpoints.ts:61-65` have no POST callers. GET templates and libraries remain. |
| `auth.py` | POST `/auth/users` | `app/(dashboard)/admin/users/page.tsx:37-38` uses GET only. |
| `database.py` | GET `/database/country-metrics` | Only a declaration at `lib/api/endpoints.ts:51`. |

The last two operations were additional uncalled 501 handlers found during the scan. No router became empty. No `_include_router` line needs removal from `apps/backend/api/main.py`. The unused frontend declarations remain in the other engineer's files.

## Kept two operations with callers

| Method and path | Frontend call |
| --- | --- |
| PATCH `/compliance/violations/{violation_id}/acknowledge` | `lib/api/compliance-automation-service.ts:208` calls `api.patch`. |
| GET `/compliance/reports` | `lib/api/compliance-automation-service.ts:227` calls `api.get`. |

Two working POST routes had unsupported options with no callers. `/india/bias-detection` now validates new requests against the five implemented bias types and preserves the historical result type. `/bias-detection/detect` still accepts built-in templates. A request for `gender_bias` on the former or nonempty `custom_templates` on the latter now returns 422.

## Verification

Six tests passed with `uv run --offline --no-sync --with pytest pytest --noconftest -q tests/test_auth_fail_closed.py tests/test_api.py::TestDatasetsEndpoints` in development mode. A separate FastAPI smoke check verified 13 removals and 13 retained methods in OpenAPI, four HTTP responses, and nine validation cases. The PostgreSQL-backed tests in `test_org_isolation_audit.py` and `test_no_fabricated_numbers.py` were updated but could not run without a disposable PostgreSQL server.

## Later: provenance removed

`GET /provenance/{model_id}` was kept above because `lib/api/hooks/useProvenance.ts` requested it, but no page imported that hook. The route, its router mount, the hook and its endpoint constants were removed together.
