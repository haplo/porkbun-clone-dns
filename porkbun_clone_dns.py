"""Copy DNS records from a source domain to a Porkbun target domain.

Usage:
    uv run porkbun_clone_dns.py <target-domain> [source-domain] [options]

Source records are read via (in priority order):
    1. BIND zone file (--source-file)
    2. AXFR zone transfer against authoritative nameservers
    3. DNS queries against authoritative nameservers (apex + --subdomains)
"""

import argparse
import os
import sys

import dns.exception
import dns.name
import dns.query
import dns.rdatatype
import dns.resolver
import dns.zone

import porkbun_api
from porkbun_api import PorkbunError
import requests
from requests.exceptions import HTTPError

API_BASE = "https://api.porkbun.com/api/json/v3"

GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
RESET = "\033[0m"


def print_green(msg):
    print(f"{GREEN}{msg}{RESET}")


def print_yellow(msg):
    print(f"{YELLOW}{msg}{RESET}")


def print_red(msg):
    print(f"{RED}{msg}{RESET}")


def log(msg):
    print(msg)


# ---------------------------------------------------------------------------
# Record conversion
# ---------------------------------------------------------------------------

def rdata_to_porkbun(rdata, rdtype):
    """Convert a dnspython rdata object to (content, prio) for the Porkbun API."""
    prio = None
    if rdtype == dns.rdatatype.MX:
        prio = rdata.preference
        content = str(rdata.exchange).rstrip(".")
    elif rdtype == dns.rdatatype.SRV:
        prio = rdata.priority
        content = f"{rdata.weight} {rdata.port} {str(rdata.target).rstrip('.')}"
    elif rdtype == dns.rdatatype.TXT:
        parts = []
        for s in rdata.strings:
            if isinstance(s, bytes):
                parts.append(s.decode("utf-8", errors="replace"))
            else:
                parts.append(str(s))
        content = "".join(parts)
    elif rdtype in (dns.rdatatype.CNAME, dns.rdatatype.NS, dns.rdatatype.PTR):
        content = str(rdata.target).rstrip(".")
    else:
        content = rdata.to_text()
    return content, prio


def extract_records_from_zone(zone):
    """Extract all records (except SOA) from a dns.zone.Zone as normalized dicts."""
    records = []
    for name, node in zone.nodes.items():
        name_str = name.to_text()
        for rdataset in node.rdatasets:
            rdtype = rdataset.rdtype
            if rdtype == dns.rdatatype.SOA:
                continue
            ttl = int(rdataset.ttl)
            type_str = dns.rdatatype.to_text(rdtype)
            for rdata in rdataset:
                content, prio = rdata_to_porkbun(rdata, rdtype)
                records.append({
                    "name": name_str,
                    "type": type_str,
                    "content": content,
                    "ttl": ttl,
                    "prio": prio,
                })
    return records


# ---------------------------------------------------------------------------
# Source record reading
# ---------------------------------------------------------------------------

def get_nameserver_ips(domain):
    """Resolve authoritative nameserver IPs for a domain."""
    try:
        ns_answer = dns.resolver.resolve(domain, "NS")
    except Exception:
        return []

    ns_names = [str(r.target) for r in ns_answer]
    ips = []
    for ns_name in ns_names:
        for rdtype in ("A", "AAAA"):
            try:
                answer = dns.resolver.resolve(ns_name, rdtype)
                for r in answer:
                    ips.append(str(r))
            except Exception:
                pass
    return ips


def try_axfr(domain, ns_ips):
    """Attempt AXFR against each nameserver IP. Returns (zone, ip) or (None, None)."""
    for ip in ns_ips:
        log(f"  Trying {ip}...")
        try:
            xfr = dns.query.xfr(ip, domain, timeout=30)
            zone = dns.zone.from_xfr(xfr, relativize=False)
            return zone, ip
        except Exception as e:
            log(f"  AXFR failed: {e}")
            continue
    return None, None


def query_records_fallback(domain, subdomains, ns_ips):
    """Query authoritative nameservers directly for standard record types."""
    records = []
    query_types = ["A", "AAAA", "CNAME", "MX", "TXT", "NS", "SRV", "CAA"]
    names = [domain] + [f"{sub}.{domain}" for sub in subdomains]

    for ns_ip in ns_ips:
        log(f"  Querying {ns_ip}...")
        resolver = dns.resolver.Resolver()
        resolver.nameservers = [ns_ip]
        resolver.timeout = 10
        resolver.lifetime = 15

        ns_records = []
        for name in names:
            for qtype in query_types:
                try:
                    answer = resolver.resolve(name, qtype)
                    for rdata in answer:
                        rdtype = dns.rdatatype.from_text(qtype)
                        content, prio = rdata_to_porkbun(rdata, rdtype)
                        ns_records.append({
                            "name": name,
                            "type": qtype,
                            "content": content,
                            "ttl": int(answer.rrset.ttl),
                            "prio": prio,
                        })
                except Exception:
                    continue

        if ns_records:
            records = ns_records
            log(f"  Retrieved {len(records)} records from {ns_ip}")
            break

    return records


def read_source_records(source_domain, source_file, subdomains):
    """Read DNS records from the source.

    Returns (records, effective_domain) where effective_domain is the zone's
    origin (for zone file / AXFR) or the source domain (for query fallback).
    """
    if source_file:
        log(f"Parsing zone file: {source_file}")
        try:
            try:
                zone = dns.zone.from_file(source_file, relativize=False, check_origin=False)
            except Exception:
                zone = dns.zone.from_file(
                    source_file,
                    dns.name.from_text(source_domain + "."),
                    relativize=False,
                    check_origin=False,
                )
        except FileNotFoundError:
            print_red(f"Error: Zone file not found: {source_file}")
            sys.exit(1)
        except Exception as e:
            print_red(f"Error parsing zone file: {e}")
            sys.exit(1)
        effective_domain = zone.origin.to_text().rstrip(".")
        return extract_records_from_zone(zone), effective_domain

    # Try AXFR
    log(f"Resolving nameservers for {source_domain}...")
    ns_ips = get_nameserver_ips(source_domain)
    if not ns_ips:
        print_red(f"Error: Could not resolve nameservers for {source_domain}")
        sys.exit(1)

    log(f"Found nameservers: {', '.join(ns_ips)}")
    log("Attempting zone transfer (AXFR)...")
    zone, successful_ip = try_axfr(source_domain, ns_ips)
    if zone:
        log(f"Zone transfer successful from {successful_ip}")
        effective_domain = zone.origin.to_text().rstrip(".")
        return extract_records_from_zone(zone), effective_domain

    # Fallback to direct queries
    log("AXFR refused by all nameservers. Falling back to DNS queries.")
    if subdomains:
        log(f"Querying apex + subdomains: {', '.join(subdomains)}")
    else:
        log("Querying apex only (use --subdomains to check subdomains)")
    return query_records_fallback(source_domain, subdomains, ns_ips), source_domain


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def derive_subdomain(full_name, domain):
    """Derive the subdomain part from a full FQDN, or '@' for the apex."""
    full_name = full_name.rstrip(".")
    domain = domain.rstrip(".")
    if full_name == domain:
        return "@"
    if full_name.endswith("." + domain):
        return full_name[:-(len(domain) + 1)]
    return full_name


def comparison_key(rtype, content, prio):
    """Build a comparison key for matching records (includes prio for MX/SRV)."""
    c = content.strip()
    if rtype in ("MX", "SRV") and prio is not None:
        return (c, int(prio))
    return (c,)


def _to_int_prio(val):
    """Safely convert a prio value (str/int/None) to int or None."""
    if val is None:
        return None
    try:
        return int(val)
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# Porkbun helpers
# ---------------------------------------------------------------------------

def subdomain_for_api(subdomain):
    """Convert the internal '@' apex convention to porkbun-api's empty string."""
    return "" if subdomain == "@" else subdomain


def _api_keys():
    """Read Porkbun keys from env (set in main from CLI args)."""
    return (
        os.environ.get("PORKBUN_APIKEY", ""),
        os.environ.get("PORKBUN_SECRETAPIKEY", ""),
    )


def _surface_error(resp):
    """Raise a PorkbunError carrying the real API message/code from any status."""
    try:
        body = resp.json()
    except ValueError:
        resp.raise_for_status()
        raise PorkbunError(f"Non-JSON response ({resp.status_code}): {resp.text[:200]}")
    if body.get("status") == "ERROR" or not resp.ok:
        msg = body.get("message") or resp.reason
        code = body.get("code", "")
        na = body.get("next_action") or {}
        hint = f" ({na['hint']})" if na.get("hint") else ""
        suffix = f" [{code}]" if code else ""
        raise PorkbunError(f"{msg}{suffix}{hint}")


def retrieve_all_records(domain):
    """Fetch all editable DNS records for a domain via POST /dns/retrieve/{domain}.

    Uses body auth (apikey/secretapikey in JSON), matching how porkbun-api
    authenticates. The porkbun-api library has no wrapper for this endpoint.
    """
    apikey, secretapikey = _api_keys()
    url = f"{API_BASE}/dns/retrieve/{domain}"
    resp = requests.post(
        url,
        json={"apikey": apikey, "secretapikey": secretapikey},
        timeout=30,
    )
    _surface_error(resp)
    return resp.json().get("records", [])


def _extract_api_error(exc):
    """Pull the real Porkbun message/code from a library-raised HTTPError."""
    try:
        body = exc.response.json()
    except (ValueError, AttributeError):
        return str(exc)
    msg = body.get("message") or str(exc)
    code = body.get("code", "")
    na = body.get("next_action") or {}
    hint = f" ({na['hint']})" if na.get("hint") else ""
    suffix = f" [{code}]" if code else ""
    return f"{msg}{suffix}{hint}"


def read_target_records(domain):
    """Read all existing target records from Porkbun in one bulk call."""
    try:
        return retrieve_all_records(domain)
    except PorkbunError as e:
        print_red(f"Error reading target records for {domain}: {e}")
        sys.exit(1)


def verify_record(domain, rtype, subdomain, content, prio):
    """Read back a record after create/update to confirm it landed."""
    sub_api = subdomain_for_api(subdomain)
    try:
        records = porkbun_api.read(domain, rtype, subdomain=sub_api)
    except HTTPError as e:
        print_red(f"Error verifying {rtype} {subdomain}: {_extract_api_error(e)}")
        return False
    except PorkbunError:
        return False
    except Exception:
        return False
    src_key = comparison_key(rtype, content, prio)
    for r in records:
        tgt_key = comparison_key(
            rtype, r["content"], _to_int_prio(r.get("prio"))
        )
        if tgt_key == src_key:
            return True
    return False


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def parse_args():
    parser = argparse.ArgumentParser(
        description="Copy DNS records from a source domain to a Porkbun target domain.",
    )
    parser.add_argument(
        "target_domain",
        help="Target domain on Porkbun (records written here)",
    )
    parser.add_argument(
        "source_domain",
        nargs="?",
        default=None,
        help="Source domain at old DNS provider (defaults to same as target)",
    )
    parser.add_argument(
        "-k", "--key",
        default=None,
        help="Porkbun API key (overrides PORKBUN_APIKEY env var)",
    )
    parser.add_argument(
        "-s", "--secret-key",
        default=None,
        help="Porkbun secret API key (overrides PORKBUN_SECRETAPIKEY env var)",
    )
    parser.add_argument(
        "-f", "--source-file",
        default=None,
        help="Path to BIND-style zone file exported from old provider",
    )
    parser.add_argument(
        "--subdomains",
        default=None,
        help="Comma-separated subdomains to query (for DNS query fallback when AXFR fails)",
    )
    parser.add_argument(
        "-o", "--overwrite",
        action="store_true",
        help="Overwrite differing records on target instead of skipping",
    )
    parser.add_argument(
        "-n", "--dry-run",
        action="store_true",
        help="Show what would be done without making changes. If no API key is "
             "set, only the source is parsed and all records are shown as "
             "'would create'",
    )
    return parser.parse_args()


def main():
    args = parse_args()

    # Resolve credentials: CLI args take precedence over env vars
    apikey = args.key or os.environ.get("PORKBUN_APIKEY")
    secretapikey = args.secret_key or os.environ.get("PORKBUN_SECRETAPIKEY")
    has_credentials = bool(apikey and secretapikey)
    if not has_credentials and not args.dry_run:
        if not apikey:
            print_red(
                "Error: Porkbun API key not provided. "
                "Set PORKBUN_APIKEY env var or use -k/--key."
            )
        else:
            print_red(
                "Error: Porkbun secret API key not provided. "
                "Set PORKBUN_SECRETAPIKEY env var or use -s/--secret-key."
            )
        sys.exit(1)

    if has_credentials:
        os.environ["PORKBUN_APIKEY"] = apikey
        os.environ["PORKBUN_SECRETAPIKEY"] = secretapikey

    target_domain = args.target_domain.rstrip(".")
    source_domain = (args.source_domain or target_domain).rstrip(".")
    subdomains = (
        [s.strip() for s in args.subdomains.split(",") if s.strip()]
        if args.subdomains
        else []
    )

    # --- Read source records ---
    source_records, effective_source_domain = read_source_records(
        source_domain, args.source_file, subdomains,
    )

    if not source_records:
        log("No source records found.")
        sys.exit(0)

    log(f"Found {len(source_records)} source records")

    # --- Filter to record types supported by Porkbun ---
    allowed = set(porkbun_api.ALLOWEDTYPES)
    filtered = []
    for rec in source_records:
        if rec["type"] not in allowed:
            print_yellow(f"Skipping unsupported record type: {rec['type']} {rec['name']}")
            continue
        filtered.append(rec)
    source_records = filtered
    if not source_records:
        log("No supported source records remaining after filtering.")
        sys.exit(0)

    # --- Read existing target records ---
    target_records = []

    if has_credentials:
        target_records = read_target_records(target_domain)
        log(f"Found {len(target_records)} existing records on target ({target_domain})")
    elif args.dry_run:
        log("Dry run: no API key provided, cannot check target state "
            "— all records will be shown as 'would create'")

    # Build target index by (subdomain, type)
    target_index = {}
    for r in target_records:
        sub = derive_subdomain(r["name"], target_domain)
        key = (sub, r["type"])
        if key not in target_index:
            target_index[key] = []
        target_index[key].append(r)

    # --- Process each source record ---
    created = 0
    already_set = 0
    differ = 0
    overwritten = 0
    errors = 0

    for rec in source_records:
        subdomain = derive_subdomain(rec["name"], effective_source_domain)
        rtype = rec["type"]
        content = rec["content"]
        ttl = int(rec.get("ttl") or 600)
        prio = rec.get("prio")

        key = (subdomain, rtype)
        matching = target_index.get(key, [])

        if not matching:
            # No matching (name, type) on target -> create
            if args.dry_run:
                print_green(f"Would create: {rtype} {subdomain} = {content}")
                created += 1
            else:
                sub_api = subdomain_for_api(subdomain)
                try:
                    porkbun_api.create(
                        target_domain, rtype, content,
                        subdomain=sub_api, ttl=ttl, priority=prio,
                    )
                    if verify_record(target_domain, rtype, subdomain, content, prio):
                        print_green(f"Created: {rtype} {subdomain} = {content}")
                        created += 1
                    else:
                        print_red(
                            f"Error creating {rtype} {subdomain}: "
                            "verification failed — record not found after create"
                        )
                        errors += 1
                except HTTPError as e:
                    print_red(f"Error creating {rtype} {subdomain}: {_extract_api_error(e)}")
                    errors += 1
                except PorkbunError as e:
                    print_red(f"Error creating {rtype} {subdomain}: {e}")
                    errors += 1
                except Exception as e:
                    print_red(f"Error creating {rtype} {subdomain}: {e}")
                    errors += 1
        else:
            # Check if any matching target record has identical content
            src_key = comparison_key(rtype, content, prio)
            found_match = False
            for trec in matching:
                tgt_key = comparison_key(
                    rtype, trec["content"], _to_int_prio(trec.get("prio"))
                )
                if tgt_key == src_key:
                    found_match = True
                    break

            if found_match:
                print_green(f"Already set: {rtype} {subdomain} = {content}")
                already_set += 1
            else:
                target_content = matching[0]["content"]
                if args.overwrite:
                    trec = matching[0]
                    old_content = trec["content"]
                    if args.dry_run:
                        print_yellow(
                            f"Would overwrite: {rtype} {subdomain} "
                            f"was {old_content}, would become {content}"
                        )
                        overwritten += 1
                    else:
                        sub_api = subdomain_for_api(subdomain)
                        try:
                            porkbun_api.update(
                                target_domain, rtype, content,
                                subdomain=sub_api, ttl=ttl, priority=prio,
                            )
                            if verify_record(target_domain, rtype, subdomain, content, prio):
                                print_yellow(
                                    f"Overwrote: {rtype} {subdomain} "
                                    f"was {old_content}, now {content}"
                                )
                                overwritten += 1
                            else:
                                print_red(
                                    f"Error overwriting {rtype} {subdomain}: "
                                    "verification failed — record content mismatch after update"
                                )
                                errors += 1
                        except HTTPError as e:
                            print_red(f"Error overwriting {rtype} {subdomain}: {_extract_api_error(e)}")
                            errors += 1
                        except PorkbunError as e:
                            print_red(f"Error overwriting {rtype} {subdomain}: {e}")
                            errors += 1
                        except Exception as e:
                            print_red(f"Error overwriting {rtype} {subdomain}: {e}")
                            errors += 1
                else:
                    print_yellow(
                        f"Differs: {rtype} {subdomain} "
                        f"source={content} target={target_content} "
                        f"(skipped, use --overwrite to replace)"
                    )
                    differ += 1

    # --- Final summary ---
    prefix = "Dry run: " if args.dry_run else ""
    summary = (
        f"{prefix}Done: {created} created, {already_set} already set, "
        f"{differ} differ, {overwritten} overwritten, {errors} errors"
    )
    if errors > 0:
        print_red(summary)
    elif differ > 0 or overwritten > 0:
        print_yellow(summary)
    else:
        print_green(summary)

    sys.exit(1 if errors > 0 else 0)


if __name__ == "__main__":
    main()
