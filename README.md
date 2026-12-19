# EBT API
![EBT API](public/ebt-banner.svg)

A FastAPI backend for searching EBT/SNAP-authorized retailers and Restaurant Meals Program locations. By default every request queries the USDA's official ArcGIS layer live; a Supabase Postgres copy remains available as a fallback (see [Data source](#data-source)).

The API supports filtered store search, pagination, full-text search, and individual store lookup by USDA `record_id`.

## Tech Stack

- Python
- FastAPI
- httpx (USDA ArcGIS)
- SQLAlchemy
- PostgreSQL
- Supabase
- Uvicorn
- Pytest

## Setup

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Running the API

```bash
uvicorn main:app --reload
```

Once running, visit:

```txt
http://localhost:8000/docs
```

FastAPI will expose interactive Swagger docs at `/docs`.

---

# Endpoints

## List Stores

```http
GET /stores
```

Returns a paginated list of stores.

This endpoint supports filtering by state, city, ZIP code, store type, and search query.

### Query Parameters

| Parameter    |    Type | Required | Description                                                      |
| ------------ | ------: | -------: | ---------------------------------------------------------------- |
| `state`      |  string |       No | Two-letter state code. Example: `CA`                             |
| `city`       |  string |       No | City name. Example: `Los Angeles`                                |
| `zip_code`   |  string |       No | Five-digit ZIP code                                              |
| `store_type` |  string |       No | USDA store type                                                  |
| `q`          |  string |       No | Full-text search query                                           |
| `limit`      | integer |       No | Number of results to return. Min: `1`, Max: `500`, Default: `50` |
| `offset`     | integer |       No | Number of records to skip. Default: `0`                          |

### Example Requests

```http
GET /stores?state=CA
```

```http
GET /stores?city=Los Angeles&state=CA
```

```http
GET /stores?zip_code=90001
```

```http
GET /stores?store_type=Supermarket
```

```http
GET /stores?q=hot food&state=CA
```

```http
GET /stores?state=CA&limit=25&offset=50
```

### Response Shape

```json
{
  "total": 1234,
  "limit": 50,
  "offset": 0,
  "items": [
    {
      "id": 1,
      "record_id": 123456,
      "store_name": "Example Market",
      "city": "Los Angeles",
      "state": "CA",
      "zip_code": "90001",
      "store_type": "Supermarket"
    }
  ]
}
```

The exact fields inside `items` depend on the `StoreRead` schema.

---

## Get Store by Record ID

```http
GET /stores/{record_id}
```

Returns a single store by its USDA `record_id`.

### Path Parameters

| Parameter   |    Type | Required | Description          |
| ----------- | ------: | -------: | -------------------- |
| `record_id` | integer |      Yes | USDA store record ID |

### Example Request

```http
GET /stores/123456
```

### Successful Response

```json
{
  "id": 1,
  "record_id": 123456,
  "store_name": "Example Market",
  "city": "Los Angeles",
  "state": "CA",
  "zip_code": "90001",
  "store_type": "Supermarket"
}
```

### Error Response

If no store exists with the requested `record_id`, the API returns:

```json
{
  "detail": "Store not found"
}
```

Status code:

```http
404 Not Found
```

---

# Pagination

The `/stores` endpoint supports offset-based pagination.

Use `limit` to control page size.

Use `offset` to skip records.

Example:

```http
GET /stores?limit=50&offset=0
GET /stores?limit=50&offset=50
GET /stores?limit=50&offset=100
```

The response includes `total`, so clients can calculate the number of pages.

---

# Filtering

Filters can be combined.

Example:

```http
GET /stores?state=CA&city=Los Angeles&store_type=Supermarket&q=market
```

This returns stores matching all provided filters.

Supported filters:

* `state`
* `city`
* `zip_code`
* `store_type`
* `q`

---

# MCP Server

The same data is exposed as an [MCP](https://modelcontextprotocol.io) server over Streamable HTTP (stateless, JSON responses) at:

```txt
http://localhost:8000/mcp
```

Tools are defined in `app/mcp_server.py` with the MCP Python SDK. They call the same query functions as the HTTP routes (`app/queries.py`) directly, return structured output, and are annotated read-only.

| Tool                        | Purpose                                                           |
| --------------------------- | ----------------------------------------------------------------- |
| `search_stores`             | Search all SNAP-authorized retailers (`GET /stores`)              |
| `search_grocery_stores`     | Search grocery stores, supermarkets, and super stores             |
| `search_convenience_stores` | Search SNAP-authorized convenience stores                         |
| `get_store`                 | Get one retailer by USDA `record_id` (`GET /stores/{id}`)         |
| `search_rmp_restaurants`    | Search Restaurant Meals Program (RMP) locations (`GET /rmp`)      |
| `get_rmp_restaurant`        | Get one RMP location by USDA `record_id` (`GET /rmp/{id}`)        |
| `list_states`               | List states with SNAP or RMP coverage (`rmp_only=True`) and counts |
| `list_rmp_counties`         | List RMP-participating counties in a state with location counts   |
| `get_dataset_freshness`     | Data source and when USDA last updated it                         |

List tools cap `limit` at 100 (the HTTP API allows 500) to keep results within a model's context.

Connect from Claude Code:

```bash
claude mcp add --transport http ebt-snap http://localhost:8000/mcp
```

Or open the MCP Inspector:

```bash
npx -y @modelcontextprotocol/inspector@2.13.0 --web --transport http --server-url http://127.0.0.1:8000/mcp
```

**Deploying / connecting from Claude or ChatGPT:** `/mcp` is open to any MCP client by default: Claude, ChatGPT, Claude Code, the MCP Inspector, or a browser-based client, whatever hostname or `Origin` it arrives with. The data is public and read-only with no auth, so DNS-rebinding protection (the SDK's Host/Origin checks) is off unless you turn it on.

To lock `/mcp` down to specific hostnames, set `MCP_ALLOWED_HOSTS`:

```dotenv
MCP_ALLOWED_HOSTS=ebt.example.com            # comma-separated, any port
MCP_ALLOWED_ORIGINS=https://your-client.example.com
```

With it set, only those hosts, `localhost`/`127.0.0.1`/`[::1]`, and `RAILWAY_PUBLIC_DOMAIN` (automatic on Railway) are accepted; others get `421 Misdirected Request`. Browser `Origin`s must be in `MCP_ALLOWED_ORIGINS` (with `https://`, no path or trailing slash) or get 403; requests with no `Origin` header, which includes Claude and ChatGPT connectors, pass. An empty value or `*` leaves it open. Restart the server after changing these. This is MCP transport validation, not CORS; browser clients calling cross-origin may also need CORS middleware.

To connect, use the public `https://ebtapi.com/mcp` URL with no authentication:
- **Claude (Web / Desktop):** Settings → Connectors → Add custom connector → paste `https://ebtapi.com/mcp` (no auth).
- **Claude Code:** `claude mcp add --transport http ebt-snap https://ebtapi.com/mcp`
- **ChatGPT (MCP Connector / Apps):** Enable Developer mode → Add connector → paste `https://ebtapi.com/mcp` (No authentication).
- **ChatGPT (Custom GPT Action):** Import `https://ebtapi.com/openapi.json` (Authentication: None; Privacy policy: `https://ebtapi.com/privacy`).

Optional deployment env vars for directory listings:

```dotenv
PUBLIC_BASE_URL=https://ebtapi.com           # OpenAPI servers[0].url (default: https://ebtapi.com)
CONTACT_EMAIL=you@example.com                # Displayed on /privacy
OPENAI_APPS_CHALLENGE=<challenge-token>      # Served at /.well-known/openai-apps-challenge
```

### OpenAI domain verification

The public `GET /.well-known/openai-apps-challenge` route returns
`OPENAI_APPS_CHALLENGE` as plain text (HTTP 200, no JSON wrapper or newline).
When unset or blank, it returns 404. This route is registered before the MCP
mount and does not change MCP authentication or client compatibility.

From the linked Railway project, set the production challenge and trigger a
deployment of the existing application:

```bash
railway variable set OPENAI_APPS_CHALLENGE=bHvroiSNz54U3RnG6lj7hS9wRo4rgZvjxGsFocoN7qc --service ebt-rmp-api --environment production
curl -i https://ebtapi.com/.well-known/openai-apps-challenge
```

`mcp` is pinned `<2`: the server uses the 1.x `FastMCP` API.

---

# Data source

Store data comes from the USDA SNAP Retailer Locator feature layer:

```txt
https://services1.arcgis.com/RLQu0rK7h4kbsBq5/arcgis/rest/services/snap_retailer_location_data/FeatureServer/0
```

`DATA_SOURCE` picks where the REST routes and MCP tools read from:

| `DATA_SOURCE` | Reads from | Needs |
| --- | --- | --- |
| `arcgis` (default) | The USDA layer, live, on each request (`app/usda/`) | Outbound HTTPS to `services1.arcgis.com` |
| `postgres` | The Supabase copy (`app/queries.py`, unchanged) | `DATABASE_URL` |

Both return the same response shapes. Under `arcgis`:

- `id` and `record_id` are both the USDA `Record_ID`. ArcGIS `ObjectId`s are reassigned whenever USDA republishes the layer, so they are returned as `object_id` but never used as identifiers.
- `store_type` keeps this API's snake_case codes (`restaurant_meals_program`, `convenience_store`, …), mapped from USDA's labels (`Restaurant Meals Program`, `Convenience Store`, …).
- RMP tools filter on USDA's `Restaurant Meals Program` type exactly, so ordinary restaurants and specialty stores never appear in RMP results.
- USDA lists some `Record_ID`s more than once (for example as a convenience store and as an RMP restaurant). `get_rmp_restaurant` returns the RMP listing; `get_store` returns the lowest-`ObjectId` listing.
- City, county and state filters are case-insensitive. Results are ordered by `Store_Name, Record_ID`.
- Queries are sent as form-encoded POSTs, so long `WHERE` clauses never hit URL limits. Every user value is quoted with `''` escaping, and `LIKE` wildcards in `q` are escaped.
- Responses are cached in memory for `USDA_ARCGIS_CACHE_TTL_SECONDS` (default 300). Failures are not cached.
- HTTP 429/5xx, timeouts, connection errors, and ArcGIS error objects returned with HTTP 200 for codes 429/5xx are retried with exponential backoff and full jitter (`USDA_ARCGIS_MAX_RETRIES`, default 3). Anything else fails fast. Clients see a 503 / MCP tool error saying the USDA service is temporarily unavailable; the cause is logged.

## Freshness

`GET /metadata/freshness` and the `get_dataset_freshness` MCP tool report the source, its URL, and USDA's last data edit time (`editingInfo.dataLastEditDate`). USDA republishes roughly every two weeks.

Limitations: the data is only as current as USDA's last publish. An authorization record does not guarantee that a retailer still accepts EBT today or that its payment terminal works; the MCP instructions tell assistants to suggest confirming with the store. Under `postgres`, the copy's import date isn't tracked, so freshness reports `data_mode: "snapshot"` and `sync_status: "unknown"`.

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATA_SOURCE` | `arcgis` | `arcgis` or `postgres` |
| `USDA_ARCGIS_LAYER_URL` | the layer above | Override for testing or a mirror |
| `USDA_ARCGIS_TIMEOUT_SECONDS` | `15` | Per-request timeout |
| `USDA_ARCGIS_MAX_RETRIES` | `3` | Retries for transient failures |
| `USDA_ARCGIS_CACHE_TTL_SECONDS` | `300` | In-memory response cache; `0` disables |
| `DATABASE_URL` | — | Only needed for `DATA_SOURCE=postgres` |

## Local development

```bash
uv sync
uv run uvicorn main:app --reload           # live USDA data
DATA_SOURCE=postgres uv run uvicorn main:app --reload   # Supabase copy
uv run pytest
```

Tests never call USDA: `tests/test_arcgis.py` mocks the layer with `httpx.MockTransport` backed by an in-memory SQLite table using USDA's real field names, so the generated `WHERE`, ordering, paging and statistics queries are actually executed.

Quick check against the real layer:

```bash
curl -G 'https://services1.arcgis.com/RLQu0rK7h4kbsBq5/arcgis/rest/services/snap_retailer_location_data/FeatureServer/0/query' \
  --data-urlencode 'where=1=1' --data-urlencode 'outFields=*' \
  --data-urlencode 'returnGeometry=false' --data-urlencode 'resultRecordCount=10' \
  --data-urlencode 'f=json' | jq
```

## Deploying and rolling back

No migration is needed. On Railway, `DATA_SOURCE` can be left unset (defaults to `arcgis`). After deploying, check:

```bash
curl -s https://ebtapi.com/metadata/freshness | jq
curl -s 'https://ebtapi.com/rmp?state=CA&limit=1' | jq .total
```

To roll back to the Supabase copy without reverting code:

```bash
railway variable set DATA_SOURCE=postgres --service ebt-rmp-api --environment production
```

(Railway restarts the service when a variable changes.) Set it back to `arcgis` to return to live data.

---

# Development Notes

Store filtering for the Postgres backend is handled by `apply_store_filters`; the ArcGIS backend builds the equivalent `WHERE` clause in `app/usda/queries.py:build_where`.

Each list request runs two queries: one for the current page of results and one count for `total`.

---

# Project Goals

This API is designed to make EBT/SNAP retailer data easier to search and expose through a clean backend interface.

It can support:

* Public store lookup tools
* Restaurant Meals Program directories
* Local food access apps
* Internal civic data tools
* Search interfaces for SNAP-authorized retailers

# Live Site

- Home: https://ebtapi.com
- MCP endpoint: https://ebtapi.com/mcp
- OpenAPI schema: https://ebtapi.com/openapi.json
- Interactive REST docs: https://ebtapi.com/docs
- Privacy policy: https://ebtapi.com/privacy
- Terms of service: https://ebtapi.com/terms

Independent third-party project using public USDA SNAP retailer data; not affiliated with or endorsed by the USDA.
## Releases

[Release Please](https://github.com/googleapis/release-please-action) runs on pushes to
`main` and can also be started manually from the **Release** workflow on `main`.
It collects Conventional Commits into a release PR that updates `pyproject.toml`,
the application's version in `uv.lock`, `Settings.app_version`, and `CHANGELOG.md`.
Merge that PR when ready: the next workflow run creates a `vX.Y.Z` tag and GitHub
release with the changelog notes. The workflow does not merge its own PRs.

| Commit example | Version change |
| --- | --- |
| `fix(stores): handle missing coordinates` | Patch: `0.1.0` → `0.1.1` |
| `feat(mcp): add retailer search` | Minor: `0.1.0` → `0.2.0` |
| `feat(api)!: change the store response format` | Major: `0.1.0` → `1.0.0` |

A `BREAKING CHANGE:` footer also signals a major release. Multiple changes are
combined into one release using the largest applicable bump. Ordinary `chore:`,
`test:`, and `ci:` changes do not trigger releases by themselves. Use the colon
and space after the type/scope: `fix(api): description`, not `fix(api) description`.
When squash-merging, use a Conventional Commit PR title because it becomes the
commit message on `main`.

The starting version is `0.1.0`. The configured bootstrap commit marks the end of
existing history, so the first release considers only commits after that point.
The bootstrap setting is ignored after the first Release Please release.
Keep the `x-release-please-version` comment on `Settings.app_version` so the API's
reported version follows releases. The lockfile updater targets this application's
entry only; dependency versions are not bumped by the release workflow.

### One-time GitHub setup

Under **Settings → Actions → General → Workflow permissions**, enable
**Allow GitHub Actions to create and approve pull requests**. The workflow uses
the automatic `GITHUB_TOKEN`; no PyPI token or custom secret is required.

GitHub does not automatically trigger other workflows for PRs/tags created with
`GITHUB_TOKEN`. If you later require PR CI or release-triggered publishing, use a
GitHub App token or a suitably scoped token, or run the needed checks/publishing
in this workflow. This repository currently has `tool.uv.package = false`, so
these releases version the application; they do not build or upload a PyPI package.
