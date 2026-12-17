from __future__ import annotations

import argparse
import json
import pathlib
import subprocess
import sys
import time

APIFY_ACTOR_URL = "https://apify.com/zhengheee/us-eu-product-recall-warning-unified"
PASTLIGHT_URL = "https://pastlight.dev/"
FETCHER_PATH = pathlib.Path(__file__).resolve().parent / "fetch_recalls.py"


def escape_cell(value: object, max_len: int = 80) -> str:
    text = str(value or "").replace("|", "\\|").replace("\r", " ").replace("\n", " ").strip()
    text = " ".join(text.split())
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text or "-"


def severity_rank(severity: object) -> int:
    val = str(severity or "").strip().lower()
    if val in {"class i", "serious risk", "warning letter"}:
        return 0
    if val in {"class ii", "high risk"}:
        return 1
    return 2


def fetch_records(days: int, limit: int, timeout: float, retries: int = 3, retry_delay: float = 3.0) -> list[dict]:
    cmd = [
        sys.executable,
        "-B",
        str(FETCHER_PATH),
        "--days",
        str(days),
        "--limit",
        str(limit),
        "--timeout",
        str(timeout),
        "--json",
    ]
    last_err = ""
    for attempt in range(retries):
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode == 0 and proc.stdout.strip():
            data = json.loads(proc.stdout)
            records = data if isinstance(data, list) else data.get("records") if isinstance(data, dict) else None
            if isinstance(records, list) and len(records) > 0:
                return [row for row in records if isinstance(row, dict)]
            last_err = "empty records payload from fetch_recalls.py"
        else:
            last_err = (proc.stderr or proc.stdout).strip()[:300]
        if attempt + 1 < retries:
            time.sleep(retry_delay)
    raise RuntimeError(f"failed to fetch US FDA & EU Safety Gate recalls: {last_err}")


def select_top_records(records: list[dict], top_n: int) -> list[dict]:
    deduped: list[dict] = []
    seen: set[str] = set()
    for row in records:
        key = f"{row.get('source_system', '')}:{row.get('alert_id', '')}"
        if not row.get("alert_id") or key in seen:
            continue
        seen.add(key)
        deduped.append(row)

    eu_rows = [r for r in deduped if str(r.get("source_system") or "").upper() == "EU_SAFETY_GATE"]
    us_rows = [r for r in deduped if str(r.get("source_system") or "").upper() != "EU_SAFETY_GATE"]

    for bucket in (eu_rows, us_rows):
        bucket.sort(key=lambda r: str(r.get("alert_id") or ""))
        bucket.sort(key=lambda r: str(r.get("issue_date_utc") or ""), reverse=True)
        bucket.sort(key=lambda r: severity_rank(r.get("severity_class")))

    selected: list[dict] = []
    i_us = 0
    i_eu = 0
    while len(selected) < top_n and (i_us < len(us_rows) or i_eu < len(eu_rows)):
        if i_us < len(us_rows):
            selected.append(us_rows[i_us])
            i_us += 1
        if len(selected) < top_n and i_us < len(us_rows):
            selected.append(us_rows[i_us])
            i_us += 1
        if len(selected) < top_n and i_eu < len(eu_rows):
            selected.append(eu_rows[i_eu])
            i_eu += 1
    return selected[:top_n]


def render_markdown(records: list[dict]) -> str:
    latest_issue = max((str(r.get("issue_date_utc") or "") for r in records), default="n/a")
    eu_count = sum(1 for r in records if str(r.get("source_system") or "").upper() == "EU_SAFETY_GATE")
    us_count = len(records) - eu_count
    critical_count = sum(1 for r in records if severity_rank(r.get("severity_class")) == 0)

    lines = [
        "# Live US FDA & EU Safety Gate Product Recall Index",
        "",
        "Auto-updated daily snapshot of official U.S. **openFDA** (Food, Drug & Medical Device Enforcement Reports) and European Commission **Safety Gate** product safety recalls.",
        "",
        f"- **Featured Recalls:** `{len(records)}` (`US openFDA`: `{us_count}`, `EU Safety Gate`: `{eu_count}`, `Class I / Serious Risk`: `{critical_count}`)",
        f"- **Latest Official Issue Date (UTC):** `{latest_issue}`",
        f"- **Hosted 5-Source Apify Actor (Adds FDA Warning Letters, Zero Proxy Cost):** [apify.com/zhengheee/us-eu-product-recall-warning-unified]({APIFY_ACTOR_URL})",
        f"- **Private Custom SKU, Ingredient & Supplier Compliance Watchlists:** [pastlight.dev]({PASTLIGHT_URL})",
        "",
        "## Latest 15 US FDA & EU Safety Gate Product Recalls",
        "",
        "| Severity | Source | Brand / Company | Category | Product / Hazard | Issued | SHA-256 | Alert |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]

    for r in records:
        sev_raw = escape_cell(r.get("severity_class") or "Alert", 18)
        sev = f"**{sev_raw}**" if severity_rank(r.get("severity_class")) == 0 else sev_raw
        src = escape_cell(r.get("source_system") or "-", 18)
        brand = escape_cell(r.get("company_or_brand") or "-", 34)
        cat = escape_cell(r.get("product_category") or "-", 18)
        prod_raw = " ".join(str(r.get("product_description") or "").split())[:40].rstrip()
        reason_raw = " ".join(str(r.get("reason_or_violation") or "").split())[:42].rstrip()
        summary = escape_cell(f"{prod_raw} — {reason_raw}" if reason_raw else prod_raw, 68)
        issued = escape_cell(str(r.get("issue_date_utc") or "")[:10], 12)
        sha = str(r.get("snapshot_sha256") or "")[:12] or "-"
        alert_id = escape_cell(r.get("alert_id") or "view", 22)
        url = str(r.get("source_url") or "").strip()
        link = f"[{alert_id}]({url})" if url else alert_id
        lines.append(
            f"| {sev} | `{src}` | {brand} | {cat} | {summary} | `{issued}` | `{sha}` | {link} |"
        )

    lines.extend(
        [
            "",
            "---",
            "",
            f"Run automated 5-source recall & FDA Warning Letter monitoring across your brands, suppliers, or ingredients via the hosted Apify Actor at [{APIFY_ACTOR_URL}]({APIFY_ACTOR_URL}), or request managed compliance briefings at [{PASTLIGHT_URL}]({PASTLIGHT_URL}).",
            "",
        ]
    )
    return "\n".join(lines)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="update_index.py")
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--fetch-limit", type=int, default=30)
    parser.add_argument("--top", type=int, default=15)
    parser.add_argument("--timeout", type=float, default=25.0)
    parser.add_argument("--output", default="LIVE-RECALLS.md")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv if argv is not None else sys.argv[1:])
    try:
        records = fetch_records(args.days, args.fetch_limit, args.timeout)
    except (RuntimeError, ValueError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    selected = select_top_records(records, args.top)
    if not selected:
        print("error: zero recall records selected", file=sys.stderr)
        return 1

    rendered = render_markdown(selected)
    output_path = pathlib.Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    previous = output_path.read_text(encoding="utf-8") if output_path.exists() else ""
    if rendered != previous:
        output_path.write_text(rendered, encoding="utf-8", newline="\n")
        print(f"updated {output_path} ({len(selected)} recalls)")
    else:
        print(f"unchanged {output_path} ({len(selected)} recalls)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
