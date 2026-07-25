# porkbun-clone-dns

A CLI tool that copies DNS records from a source domain (at any DNS provider) to a target domain on [Porkbun](https://porkbun.com). It reads source records via BIND zone files, AXFR zone transfers, or direct DNS queries, then creates or updates them on Porkbun.

## Disclaimer

This package is not related to or developed by Porkbun. No relationship between the developer of this package and Porkbun exists.

All trademarks, logos and brand names are the property of their respective owners. All company, product and service names used in this package are for identification purposes only. Use of these names, trademarks and brands does not imply endorsement.

## AI disclaimer

This project was AI-generated using GLM 5.2. I have used it successfully to copy all DNS records for a domain I was transferring to Porkbun, but **use at your own risk**.

## Features

- **Three source reading modes** (tried in priority order):
  1. **Zone file** — parse a BIND-style zone file exported from your old provider
  2. **AXFR** — zone transfer against the source domain's authoritative nameservers
  3. **DNS query fallback** — queries standard record types at the apex and specified subdomains when AXFR is refused
- **Railguards** — checks existing target records before writing:
  - Identical records already on target → skipped (green)
  - Differing records → skipped with a warning (yellow), or overwritten with `--overwrite`
  - Missing records → created (green)
- **Dry-run mode** — see the plan without making changes (works with or without API credentials)
- **All record types** — A, AAAA, CNAME, MX, TXT, NS, SRV, CAA, and more

## Requirements

- [uv](https://docs.astral.sh/uv/getting-started/installation/) (for running the script and managing dependencies)

## Installation

```sh
git clone https://github.com/haplo/porkbun-clone-dns.git
cd porkbun-clone-dns
uv sync
```

If you don't have uv installed, see the [installation instructions](https://docs.astral.sh/uv/getting-started/installation/).

## Porkbun API setup

1. Create API keys at [porkbun.com/account/api](https://porkbun.com/account/api)
2. Enable API access on the target domain in the Porkbun dashboard, or opt-in to API access for all domains in the API settings
3. Set credentials via environment variables:

```sh
export PORKBUN_APIKEY="pk1_your_api_key"
export PORKBUN_SECRETAPIKEY="sk1_your_secret_key"
```

Alternatively, pass credentials via CLI flags (`-k` and `-s`).

## Usage

```
uv run porkbun_clone_dns.py <target-domain> [source-domain] [options]
```

- `target-domain` (required) — the Porkbun domain where records will be created
- `source-domain` (optional) — the domain to read records from; defaults to the same name as the target

### Examples

Copy records using [AXFR](https://en.wikipedia.org/wiki/DNS_zone_transfer) (default):

```sh
uv run porkbun_clone_dns.py newdomain.com olddomain.com
```

Copy records when AXFR is unavailable (query fallback with subdomains):

```sh
uv run porkbun_clone_dns.py newdomain.com olddomain.com --subdomains www,mail,api
```

Copy records from a zone file:

```sh
uv run porkbun_clone_dns.py newdomain.com olddomain.com -f zonefile.txt
```

Dry run (see what would be done without making changes):

```sh
# Without credentials: parses source only, shows all records as "would create"
uv run porkbun_clone_dns.py newdomain.com olddomain.com -f zonefile.txt --dry-run

# With credentials: checks target state, shows full plan
uv run porkbun_clone_dns.py newdomain.com olddomain.com -f zonefile.txt --dry-run
```

Overwrite differing records:

```sh
uv run porkbun_clone_dns.py newdomain.com olddomain.com -f zonefile.txt --overwrite
```

Pass credentials via CLI flags:

```sh
uv run porkbun_clone_dns.py newdomain.com olddomain.com -k pk1_your_key -s sk1_your_secret
```

Same domain name at both providers, e.g. when [preparing a transfer to Porkbun](https://kb.porkbun.com/article/89-how-to-transfer-a-domain-to-porkbun-with-no-downtime):

```sh
uv run porkbun_clone_dns.py mydomain.com -f zonefile.txt
```

## Options

| Option | Description |
|---|---|
| `target-domain` | Target domain on Porkbun (required) |
| `source-domain` | Source domain at old DNS provider; defaults to same as target (optional) |
| `-k, --key` | Porkbun API key (overrides `PORKBUN_APIKEY` env var) |
| `-s, --secret-key` | Porkbun secret API key (overrides `PORKBUN_SECRETAPIKEY` env var) |
| `-f, --source-file` | Path to a BIND-style zone file exported from old provider |
| `--subdomains` | Comma-separated subdomains to query (for DNS query fallback when AXFR fails) |
| `-o, --overwrite` | Overwrite differing records on target instead of skipping |
| `-n, --dry-run` | Show what would be done without making changes; without API credentials, only parses the source |

## Environment variables

| Variable | Description |
|---|---|
| `PORKBUN_APIKEY` | Porkbun API key (`pk1_...`) |
| `PORKBUN_SECRETAPIKEY` | Porkbun secret API key (`sk1_...`) |

CLI flags `-k` and `-s` take precedence over environment variables.

## Contributions

Open an [issue](https://github.com/haplo/porkbun-clone-dns/issues) if you find bugs. [PRs](https://github.com/haplo/porkbun-clone-dns/pulls) are welcome!

## License

GPLv3, see [LICENSE](LICENSE).