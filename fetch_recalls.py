import argparse
import concurrent.futures
import datetime
import hashlib
import html
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

APIFY_ACTOR_URL = "https://apify.com/zhengheee/us-eu-product-recall-warning-unified"
PASTLIGHT_URL = "https://pastlight.dev/"
USER_AGENT = "us-eu-recall-n8n-starter/1.0 (+https://pastlight.dev/)"

OPENFDA_ENDPOINTS = {
    "OPENFDA_FOOD": ("https://api.fda.gov/food/enforcement.json", "Food"),
    "OPENFDA_DRUG": ("https://api.fda.gov/drug/enforcement.json", "Drugs"),
    "OPENFDA_DEVICE": ("https://api.fda.gov/device/enforcement.json", "Devices"),
}

EU_SAFETY_GATE_INDEX_URL = (
    "https://ec.europa.eu/safety-gate-alerts/api/download/weeklyReport/list/xml/en"
)

SOURCE_GROUPS = {
    "all": ("OPENFDA_FOOD", "OPENFDA_DRUG", "OPENFDA_DEVICE", "EU_SAFETY_GATE"),
    "food": ("OPENFDA_FOOD",),
    "drug": ("OPENFDA_DRUG",),
    "device": ("OPENFDA_DEVICE",),
    "eu": ("EU_SAFETY_GATE",),
}


def clean_text(val) -> str:
    if val is None:
        return ""
    return re.sub(r"\s+", " ", html.unescape(str(val))).strip()


def normalize_utc_date(raw) -> str | None:
    text = clean_text(raw)
    if not text:
        return None
    m_compact = re.match(r"^(\d{4})(\d{2})(\d{2})$", text)
    if m_compact:
        return f"{m_compact.group(1)}-{m_compact.group(2)}-{m_compact.group(3)}T00:00:00Z"
    m_dmy = re.match(r"^(\d{2})[-/](\d{2})[-/](\d{4})$", text)
    if m_dmy:
        return f"{m_dmy.group(3)}-{m_dmy.group(2)}-{m_dmy.group(1)}T00:00:00Z"
    m_ymd = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", text)
    if m_ymd:
        return f"{m_ymd.group(1)}-{m_ymd.group(2)}-{m_ymd.group(3)}T00:00:00Z"
    iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


def compute_snapshot_sha256(record: dict) -> str:
    canonical = {
        "alert_id": record["alert_id"],
        "source_system": record["source_system"],
        "issue_date_utc": record["issue_date_utc"],
        "company_or_brand": record["company_or_brand"],
        "product_category": record["product_category"],
        "product_description": record["product_description"],
        "severity_class": record["severity_class"],
        "reason_or_violation": record["reason_or_violation"],
        "country": record["country"],
        "source_url": record["source_url"],
    }
    raw = json.dumps(canonical, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def canonicalize_classification(raw: str) -> str:
    s = clean_text(raw)
    if not s or re.match(r"^all$", s, re.IGNORECASE):
        return ""
    if re.match(r"^class\s*(i|1)$", s, re.IGNORECASE):
        return "Class I"
    if re.match(r"^class\s*(ii|2)$", s, re.IGNORECASE):
        return "Class II"
    if re.match(r"^class\s*(iii|3)$", s, re.IGNORECASE):
        return "Class III"
    if re.match(r"^serious(\s*risk)?$", s, re.IGNORECASE):
        return "Serious risk"
    if re.match(r"^other(\s*risk(\s*levels?)?)?$", s, re.IGNORECASE):
        return "Other risk levels"
    return s


def request_text(
    url: str,
    timeout: float,
    accept: str,
    allow_not_found: bool = False,
    max_attempts: int = 3,
) -> tuple[int, str]:
    headers = {
        "Accept": accept,
        "User-Agent": USER_AGENT,
    }
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and allow_not_found:
                return 404, ""
            err_body = ""
            try:
                err_body = exc.read().decode("utf-8", errors="replace")[:260]
            except OSError:
                pass
            if (exc.code == 429 or exc.code >= 500) and attempt < max_attempts:
                time.sleep(0.9 * attempt)
                last_exc = RuntimeError(f"HTTP {exc.code}: {err_body}")
                continue
            raise RuntimeError(f"HTTP {exc.code}: {err_body}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt < max_attempts:
                time.sleep(0.9 * attempt)
                continue
            raise RuntimeError(str(exc)) from exc
    raise RuntimeError(str(last_exc or "upstream request failed"))


def sanitize_openfda_term(raw: str) -> str:
    return clean_text(re.sub(r'["\\(){}\[\]^~*?:!+]', " ", raw))


def build_openfda_search(days: int, keyword: str, classification: str) -> str:
    now_utc = datetime.datetime.now(datetime.timezone.utc)
    start_utc = now_utc - datetime.timedelta(days=days)
    clauses = [f"report_date:[{start_utc.strftime('%Y%m%d')}+TO+{now_utc.strftime('%Y%m%d')}]"]
    if classification:
        safe_cls = sanitize_openfda_term(classification)
        if safe_cls:
            encoded_cls = urllib.parse.quote(safe_cls, safe="").replace("%20", "+")
            clauses.append(f'classification:"{encoded_cls}"')
    if keyword:
        safe_kw = sanitize_openfda_term(keyword)
        if safe_kw:
            encoded_kw = urllib.parse.quote(safe_kw, safe="").replace("%20", "+")
            clauses.append(f'"{encoded_kw}"')
    return "+AND+".join(clauses)


def normalize_openfda_record(raw: dict, source_key: str, default_category: str) -> dict | None:
    if not isinstance(raw, dict):
        return None
    recall_number = clean_text(raw.get("recall_number"))
    event_id = clean_text(raw.get("event_id"))
    if recall_number and not re.match(
        r"^(not yet assigned|n/a|na|none|null|unknown|-+)$", recall_number, re.IGNORECASE
    ):
        alert_id = recall_number
    elif event_id:
        alert_id = f"{source_key}-EVENT-{event_id}"
    else:
        return None

    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    issue_date = (
        normalize_utc_date(raw.get("report_date"))
        or normalize_utc_date(raw.get("center_classification_date"))
        or normalize_utc_date(raw.get("recall_initiation_date"))
        or now_iso
    )

    openfda = raw.get("openfda") if isinstance(raw.get("openfda"), dict) else {}
    mfr = openfda.get("manufacturer_name")
    brand = openfda.get("brand_name")
    company = (
        clean_text(raw.get("recalling_firm"))
        or (clean_text(mfr[0]) if isinstance(mfr, list) and mfr else "")
        or (clean_text(brand[0]) if isinstance(brand, list) and brand else "")
        or "Unknown"
    )

    product_category = clean_text(raw.get("product_type")) or default_category
    product_description = clean_text(raw.get("product_description"))
    severity_class = clean_text(raw.get("classification")) or "Unclassified"
    reason_or_violation = clean_text(raw.get("reason_for_recall"))
    country = clean_text(raw.get("country")) or "United States"
    source_url = (
        f"https://www.accessdata.fda.gov/scripts/ires/?Event={urllib.parse.quote(event_id, safe='')}"
        if event_id
        else "https://www.fda.gov/safety/recalls-market-withdrawals-safety-alerts"
    )

    record = {
        "alert_id": alert_id,
        "source_system": source_key,
        "issue_date_utc": issue_date,
        "company_or_brand": company,
        "product_category": product_category,
        "product_description": product_description,
        "severity_class": severity_class,
        "reason_or_violation": reason_or_violation,
        "country": country,
        "source_url": source_url,
    }
    record["snapshot_sha256"] = compute_snapshot_sha256(record)
    return record


def fetch_openfda_source(
    source_key: str,
    days: int,
    keyword: str,
    classification: str,
    target_count: int,
    timeout: float,
) -> list[dict]:
    cls_lower = classification.lower()
    if cls_lower in ("serious risk", "other risk levels", "warning letter"):
        return []
    endpoint, default_category = OPENFDA_ENDPOINTS[source_key]
    search_expr = build_openfda_search(days, keyword, classification)
    limit = min(100, max(10, target_count))
    url = f"{endpoint}?search={search_expr}&sort=report_date:desc&limit={limit}"
    status, body = request_text(url, timeout=timeout, accept="application/json", allow_not_found=True)
    if status == 404 or not body:
        return []
    payload = json.loads(body)
    rows = payload.get("results") if isinstance(payload.get("results"), list) else []
    results: list[dict] = []
    seen: set[str] = set()
    for row in rows:
        rec = normalize_openfda_record(row, source_key, default_category)
        if not rec or rec["alert_id"] in seen:
            continue
        if cls_lower and rec["severity_class"].lower() != cls_lower:
            continue
        seen.add(rec["alert_id"])
        results.append(rec)
        if len(results) >= target_count:
            break
    return results


def xml_child_text(elem: ET.Element, tag: str) -> str:
    child = elem.find(tag)
    if child is None:
        return ""
    for k, v in child.attrib.items():
        if k.endswith("nil") and v.lower() == "true":
            return ""
    return clean_text(child.text)


def normalize_eu_notification(
    notif: ET.Element, fallback_date_iso: str
) -> tuple[dict, str] | None:
    case_number = xml_child_text(notif, "caseNumber")
    reference = xml_child_text(notif, "reference")
    m_ref = re.search(r"alertDetail/(\d+)", reference, re.IGNORECASE)
    alert_id = case_number or (f"EU-SG-{m_ref.group(1)}" if m_ref else "")
    if not alert_id:
        return None

    now_iso = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    issue_date = normalize_utc_date(xml_child_text(notif, "publicationDate")) or fallback_date_iso or now_iso
    brand = xml_child_text(notif, "brand")
    category = xml_child_text(notif, "category") or "Non-food consumer product"
    product = xml_child_text(notif, "product")
    name = xml_child_text(notif, "name")
    model = xml_child_text(notif, "type_numberOfModel")
    barcode = xml_child_text(notif, "barcode")
    description = xml_child_text(notif, "description")
    risk_type = xml_child_text(notif, "riskType")
    danger = xml_child_text(notif, "danger")
    level = xml_child_text(notif, "level") or "Serious risk"
    notifying_country = xml_child_text(notif, "notifyingCountry") or "European Union"
    origin_country = xml_child_text(notif, "countryOfOrigin")
    measures = xml_child_text(notif, "measures")

    desc_parts: list[str] = []
    if product:
        desc_parts.append(product)
    if name and name.lower() != product.lower():
        desc_parts.append(name)
    if model:
        desc_parts.append(f"Model: {model}")
    if barcode:
        desc_parts.append(f"Barcode: {barcode}")
    if description and description.lower() != f"{product.lower()}.":
        desc_parts.append(description)
    product_description = " | ".join(desc_parts) or category

    reason_parts: list[str] = []
    if risk_type:
        reason_parts.append(f"[{risk_type}]")
    if danger:
        reason_parts.append(danger)
    reason_or_violation = " ".join(reason_parts) or "Product safety hazard"

    source_url = (
        reference
        if reference.startswith("http")
        else "https://ec.europa.eu/safety-gate-alerts/screen/webReport"
    )

    record = {
        "alert_id": alert_id,
        "source_system": "EU_SAFETY_GATE",
        "issue_date_utc": issue_date,
        "company_or_brand": brand or "Unknown",
        "product_category": category,
        "product_description": product_description,
        "severity_class": level,
        "reason_or_violation": reason_or_violation,
        "country": notifying_country,
        "source_url": source_url,
    }
    record["snapshot_sha256"] = compute_snapshot_sha256(record)
    haystack = " ".join(
        [
            alert_id,
            record["company_or_brand"],
            category,
            product_description,
            level,
            reason_or_violation,
            notifying_country,
            origin_country,
            measures,
        ]
    ).lower()
    return record, haystack


def fetch_eu_safety_gate(
    days: int,
    keyword: str,
    classification: str,
    target_count: int,
    timeout: float,
) -> list[dict]:
    cls_lower = classification.lower()
    if cls_lower.startswith("class ") or cls_lower == "warning letter":
        return []

    _, index_xml = request_text(
        EU_SAFETY_GATE_INDEX_URL, timeout=timeout, accept="application/xml, text/xml"
    )
    root = ET.fromstring(index_xml)
    cutoff_iso = (
        datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=days)
    ).strftime("%Y-%m-%dT00:00:00Z")

    reports: list[tuple[str, str]] = []
    max_weeks = max(1, min(4, (days + 6) // 7))
    for wr in root.findall("weeklyReport"):
        url = xml_child_text(wr, "URL")
        if not url.startswith("http"):
            continue
        pub_iso = normalize_utc_date(xml_child_text(wr, "publicationDate")) or ""
        if pub_iso and pub_iso < cutoff_iso and reports:
            break
        reports.append((url, pub_iso))
        if len(reports) >= max_weeks:
            break

    if not reports:
        return []

    selected_reports = reports[: (3 if (keyword or classification) else min(2, len(reports)))]
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(selected_reports)) as pool:
        futs = [
            (
                pub_iso,
                pool.submit(
                    request_text, url, timeout=timeout, accept="application/xml, text/xml"
                ),
            )
            for url, pub_iso in selected_reports
        ]
        downloaded = [(pub_iso, fut.result()[1]) for pub_iso, fut in futs]

    kw_lower = keyword.lower()
    results: list[dict] = []
    seen: set[str] = set()
    for pub_iso, report_xml in downloaded:
        if len(results) >= target_count:
            break
        rep_root = ET.fromstring(report_xml)
        for notif in rep_root.findall("notifications"):
            parsed = normalize_eu_notification(notif, pub_iso)
            if not parsed:
                continue
            record, haystack = parsed
            if record["alert_id"] in seen:
                continue
            if record["issue_date_utc"] < cutoff_iso:
                continue
            if cls_lower and record["severity_class"].lower() != cls_lower:
                continue
            if kw_lower and kw_lower not in haystack:
                continue
            seen.add(record["alert_id"])
            results.append(record)
            if len(results) >= target_count:
                break
    return results


def merge_buckets(buckets: list[list[dict]], limit: int) -> list[dict]:
    non_empty = [b for b in buckets if b]
    if not non_empty:
        return []
    cursors = [0] * len(non_empty)
    selected: list[dict] = []
    seen: set[str] = set()
    while len(selected) < limit:
        progressed = False
        for idx, bucket in enumerate(non_empty):
            if len(selected) >= limit:
                break
            while cursors[idx] < len(bucket):
                cand = bucket[cursors[idx]]
                cursors[idx] += 1
                key = f"{cand['source_system']}:{cand['alert_id']}"
                if key in seen:
                    continue
                seen.add(key)
                selected.append(cand)
                progressed = True
                break
        if not progressed:
            break
    selected.sort(
        key=lambda r: (r["issue_date_utc"], r["source_system"], r["alert_id"]), reverse=True
    )
    return selected


def escape_cell(text: str, max_len: int = 85) -> str:
    cleaned = clean_text(text).replace("|", "\\|")
    if len(cleaned) > max_len:
        return cleaned[: max_len - 3] + "..."
    return cleaned or "-"


def render_markdown(
    records: list[dict],
    days: int,
    keyword: str,
    classification: str,
    source: str,
    errors: dict[str, str],
) -> str:
    now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    counts = {
        "OPENFDA_FOOD": sum(1 for r in records if r["source_system"] == "OPENFDA_FOOD"),
        "OPENFDA_DRUG": sum(1 for r in records if r["source_system"] == "OPENFDA_DRUG"),
        "OPENFDA_DEVICE": sum(1 for r in records if r["source_system"] == "OPENFDA_DEVICE"),
        "EU_SAFETY_GATE": sum(1 for r in records if r["source_system"] == "EU_SAFETY_GATE"),
    }
    kw_label = keyword if keyword else "none"
    cls_label = classification if classification else "all"

    lines = [
        "# US FDA & EU Safety Gate Product Recall Brief",
        "",
        f"- **Generated (UTC):** `{now_utc}`",
        f"- **Source Scope:** `{source}` (openFDA Food/Drug/Device + EU Safety Gate weekly XML)",
        f"- **Lookback Window:** `{days}` day(s)",
        f"- **Keyword Filter:** `{kw_label}`",
        f"- **Severity Filter:** `{cls_label}`",
        f"- **Matched Alerts:** `{len(records)}` (`OPENFDA_FOOD`: `{counts['OPENFDA_FOOD']}`, `OPENFDA_DRUG`: `{counts['OPENFDA_DRUG']}`, `OPENFDA_DEVICE`: `{counts['OPENFDA_DEVICE']}`, `EU_SAFETY_GATE`: `{counts['EU_SAFETY_GATE']}`)",
        "",
    ]

    if errors:
        lines.append("## Upstream Warnings")
        lines.append("")
        for src_name, msg in errors.items():
            lines.append(f"- `{src_name}`: {clean_text(msg)}")
        lines.append("")

    lines.append("## Latest Safety Alerts")
    lines.append("")

    if not records:
        lines.append("No matching product recalls or safety alerts were found for the current filters.")
        lines.append("")
    else:
        lines.append(
            "| Source | Issued (UTC) | Alert ID | Severity | Company / Brand | Category | Product | Reason / Hazard | Country | Link |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for r in records:
            link_cell = f"[view]({r['source_url']})" if r["source_url"] else "-"
            lines.append(
                f"| `{r['source_system']}` "
                f"| `{r['issue_date_utc'][:10]}` "
                f"| `{escape_cell(r['alert_id'], 32)}` "
                f"| **{escape_cell(r['severity_class'], 22)}** "
                f"| {escape_cell(r['company_or_brand'], 36)} "
                f"| {escape_cell(r['product_category'], 28)} "
                f"| {escape_cell(r['product_description'], 64)} "
                f"| {escape_cell(r['reason_or_violation'], 64)} "
                f"| {escape_cell(r['country'], 20)} "
                f"| {link_cell} |"
            )
        lines.append("")

    lines.extend(
        [
            "## Production Feed, FDA Warning Letters & Automated n8n Alerts",
            "",
            f"This local CLI previews openFDA recalls and EU Safety Gate weekly XML. For production pipelines adding **US FDA Warning Letters** (absent from openFDA), unified 5-source JSON with deterministic `snapshot_sha256` change hashes, zero proxy overhead, and instant n8n/Make/Zapier API webhooks, run the hosted Apify Actor: [{APIFY_ACTOR_URL}]({APIFY_ACTOR_URL})",
            "",
            f"Need managed **$299/mo Custom Ingredient, SKU & Category Compliance Red-Alert Monitoring** (dedicated FDA + EU Safety Gate watchlists with daily/hourly Slack, email, and webhook alerts)? Visit [{PASTLIGHT_URL}]({PASTLIGHT_URL}).",
            "",
        ]
    )
    return "\n".join(lines)


def execute_fetch(
    days: int = 30,
    keyword: str = "",
    classification: str = "",
    limit: int = 20,
    source: str = "all",
    timeout: float = 20.0,
) -> tuple[list[dict], dict[str, str]]:
    clamped_days = max(1, min(365, int(days)))
    clamped_limit = max(1, min(100, int(limit)))
    clean_kw = clean_text(keyword)
    clean_cls = canonicalize_classification(classification)
    selected_sources = SOURCE_GROUPS.get(source, SOURCE_GROUPS["all"])

    buckets: list[list[dict]] = []
    errors: dict[str, str] = {}

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(selected_sources)) as pool:
        future_map = {}
        for src in selected_sources:
            if src in OPENFDA_ENDPOINTS:
                fut = pool.submit(
                    fetch_openfda_source,
                    src,
                    clamped_days,
                    clean_kw,
                    clean_cls,
                    clamped_limit,
                    timeout,
                )
            else:
                fut = pool.submit(
                    fetch_eu_safety_gate,
                    clamped_days,
                    clean_kw,
                    clean_cls,
                    clamped_limit,
                    timeout,
                )
            future_map[src] = fut

        for src in selected_sources:
            try:
                buckets.append(future_map[src].result())
            except Exception as exc:
                errors[src] = str(exc)

    if not buckets and errors:
        raise RuntimeError(f"All recall sources failed: {json.dumps(errors)}")

    records = merge_buckets(buckets, clamped_limit)
    return records, errors


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="fetch_recalls.py")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--keyword", default="")
    parser.add_argument("--classification", default="")
    parser.add_argument("--limit", type=int, default=20)
    parser.add_argument(
        "--source", choices=("all", "food", "drug", "device", "eu"), default="all"
    )
    parser.add_argument("--output", default="")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--timeout", type=float, default=20.0)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        records, errors = execute_fetch(
            days=args.days,
            keyword=args.keyword,
            classification=args.classification,
            limit=args.limit,
            source=args.source,
            timeout=args.timeout,
        )
    except Exception as exc:
        sys.stderr.write(f"error: {exc}\n")
        return 1

    if args.json:
        rendered = json.dumps(records, indent=2, ensure_ascii=False) + "\n"
    else:
        rendered = render_markdown(
            records=records,
            days=max(1, min(365, int(args.days))),
            keyword=clean_text(args.keyword),
            classification=canonicalize_classification(args.classification),
            source=args.source,
            errors=errors,
        )

    if args.output:
        pathlib.Path(args.output).write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
