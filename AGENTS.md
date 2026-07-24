# AGENTS.md

## Project overview

`porkbun-clone-dns` is a CLI tool that copies DNS records from a source domain (at any DNS provider) to a target domain on Porkbun. It reads source records via BIND zone files, AXFR zone transfers, or direct DNS queries, then creates/updates them on Porkbun using the `porkbun-api` library.

## Development setup

```sh
uv sync
```

This creates a `.venv` and installs all dependencies from `uv.lock`.

## Running the script

```sh
uv run porkbun_clone_dns.py <target-domain> [source-domain] [options]
```

Dry-run without Porkbun credentials (parses source only):

```sh
uv run porkbun_clone_dns.py target.com source.com -f zone.txt --dry-run
```

## Testing approach

There is no automated test suite. Test manually:

- `--dry-run` without credentials: parses source records and shows the plan without touching Porkbun
- `--dry-run` with fake credentials (`-k pk1_fake -s sk1_fake`): verifies the Porkbun API connection path (will fail with a PorkbunError — expected)
- Zone file parsing: create a BIND zone file with `$ORIGIN`, NS, SOA, A, MX, TXT, CNAME records and pass via `-f`

## Key files

| File | Role |
|---|---|
| `porkbun_clone_dns.py` | The entire application — CLI, source record reading, Porkbun API interaction, railguard logic |
| `pyproject.toml` | Project metadata and dependencies (managed by `uv add`) |
| `uv.lock` | Pinned dependency versions for reproducibility |

## Code conventions

- No comments in the script unless explicitly requested
- ANSI escape codes for colored output (green/yellow/red), no external color library
- `argparse` for all CLI arguments
- Credentials resolution: CLI args (`-k`, `-s`) take precedence over environment variables (`PORKBUN_APIKEY`, `PORKBUN_SECRETAPIKEY`); when CLI args are provided, they are written to those env vars so the `porkbun-api` library picks them up
- Uses `porkbun-api` library's public functions (`create`, `read`, `update`) for Porkbun API calls; uses `read` after every `create`/`update` to verify the write landed
- The initial read of all target records uses a direct `requests.post` to `POST /dns/retrieve/{domain}` with body auth (`apikey`/`secretapikey` in JSON), because `porkbun-api` v2.0.1 has no wrapper for this endpoint and its `read` (`retrieveByNameType`) returns 400 for records that don't exist yet, causing the script to abort before creating them
- All other Porkbun calls (`create`, `update`, per-record `read` in `verify_record`) still go through `porkbun-api`
- `requests` is an explicit dependency, used for the bulk read call and for catching `HTTPError` from library calls to surface the real Porkbun `message`/`code` instead of the bare HTTP status string
- Uses `dnspython` for all DNS operations (zone file parsing, AXFR, queries)

## Porkbun API notes

- The Porkbun API requires two credentials: an API key (`pk1_...`) and a secret API key (`sk1_...`)
- API access must be enabled on the target domain in the Porkbun dashboard
- The create endpoint (`POST /dns/create/{domain}`) expects `name` as the subdomain only (e.g. `www`, empty string for root), not the full FQDN; the script uses `@` internally and converts to empty string for the API
- SOA records are skipped (Porkbun manages these automatically)
- Record types not in `porkbun_api.ALLOWEDTYPES` are filtered out before processing
- The `update` function edits by name+type, replacing all matching records — it does not target individual records by ID
