# Feature: FastAPI Backend & Pipeline Orchestration

**Subsystem Directory:** `backend/`  
**Primary Responsibilities:**
- Expose RESTful and Server-Sent Events (SSE) streaming API endpoints.
- Orchestrate end-to-end execution from SAR detection through drift hindcasting to attribution.
- Serve canonical defense benchmark scenarios from precomputed caches and `data/live_ais.db`.
- Validate all incoming payloads and outgoing responses using Pydantic v2.
- Generate court-admissible Admiralty Seizure Dossier PDF reports sealed with SHA-256 checksums.

---

## 1. Core Endpoints & API Contracts

### 1.1 Synchronous Run (`POST /pipeline/run`)
- **Request Body:** `PipelineRunRequest` (`spill_id`, optional uploaded GeoJSON or scene ID).
- **Response:** `PipelineRunResponse` containing `detection`, `drift`, and `attribution` results.

### 1.2 SSE Progress Streaming (`GET /pipeline/stream?spill_id={spill_id}`)
- **Protocol:** `text/event-stream`
- **Events Emitted:**
  - `status`: Current pipeline stage (`"Calibrating SAR"`, `"Running OpenDrift RK4"`, `"Ray-tracing AIS"`).
  - `progress`: Integer percentage ($0 \dots 100$).
  - `telemetry`: Interim metocean vector readings and candidate count.
  - `result`: Final serialized `PipelineRunResponse` payload.

### 1.3 Benchmark Scenarios (`GET /scenarios`, `GET /scenarios/{id}`)
- Loads verified scenarios from `data/cache/scenarios/` and correlates candidate vessels against `data/live_ais.db`.

### 1.4 Admiralty Seizure Dossier (`GET /reports/dossier?spill_id={spill_id}`)
- Generates a multi-page legal evidence PDF dossier with ReportLab including slick geometry, origin cones, AIS tracks, SHAP decomposition, and cryptographic hash seal.

---

## 2. Cryptographic Integrity & Dossier Contract

```json
{
  "spill_id": "string",
  "generated_at": "ISO8601 UTC",
  "payload_sha256": "64-character lowercase hex string",
  "detection": { ... },
  "drift": { ... },
  "attribution": { ... }
}
```

---

## 3. Critical Code "Gotchas" & Invariants (DO NOT REFACTOR)

> [!CAUTION]
> 1. **Contract Parity Guard:**  
>    Any modifications to Pydantic models in `backend/app/models.py` MUST maintain exact structural sync with `contracts/schema.ts` and `schemas.md`. Always run `python scripts/check_contract_sync.py` to verify parity before committing.
>
> 2. **Cryptographic SHA-256 Hashing:**  
>    The `payload_sha256` in dossiers and export responses must be dynamically computed by hashing the serialized canonical JSON bytes (`hashlib.sha256(json_bytes).hexdigest()`). Hardcoded hashes or placeholder strings are strictly prohibited.
>
> 3. **CORS & Multi-Origin Settings:**  
>    In `backend/app/main.py`, CORS middleware is configured to accept requests from the Vite frontend development port (`http://localhost:5173`) and production hosts. Do not restrict origins without updating frontend environment configs.
>
> 4. **Exception Handling & Error Format:**  
>    All endpoints must return structured errors matching `backend/app/errors.py` (`error_code`, `message`, `details`, `timestamp`) with proper HTTP status codes ($400, 404, 422, 500).
