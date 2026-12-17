# us-eu-recall-n8n-starter

[![CI](https://github.com/PastLiiight/us-eu-recall-n8n-starter/actions/workflows/ci.yml/badge.svg)](https://github.com/PastLiiight/us-eu-recall-n8n-starter/actions/workflows/ci.yml)
[![Daily Recall Snapshot](https://github.com/PastLiiight/us-eu-recall-n8n-starter/actions/workflows/daily-snapshot.yml/badge.svg)](https://github.com/PastLiiight/us-eu-recall-n8n-starter/actions/workflows/daily-snapshot.yml)

Zero-dependency **US openFDA Recall CLI (Food, Drug & Medical Device)** + **EU Safety Gate Weekly XML Monitor** plus a drop-in **n8n product safety & FDA Warning Letters alert workflow** for QA managers, supply-chain teams, e-commerce sellers, and regulatory compliance engineers.

Query official US FDA (`api.fda.gov`) and European Commission Safety Gate (`ec.europa.eu/safety-gate-alerts`) public feeds directly with no API keys, no proxies, and no `pip` installs.

- **Browse today's live 15-alert US FDA & EU Safety Gate recall index:** [LIVE-RECALLS.md](./LIVE-RECALLS.md) *(auto-refreshed daily via GitHub Actions)*
- **Run the production 5-source Actor (adds US FDA Warning Letters) on Apify Store:** [US FDA & EU Safety Gate Recall & Warning Letters Monitor](https://apify.com/zhengheee/us-eu-product-recall-warning-unified)
- **Need managed $299/mo custom ingredient, SKU & category compliance red-alert monitoring?** [Request a dedicated watchlist at pastlight.dev](https://pastlight.dev/)

## What Is Included

1. `fetch_recalls.py` — Pure Python 3 standard-library CLI (zero third-party dependencies) querying **openFDA Food, Drug, and Device Enforcement Reports** plus **EU Safety Gate official weekly XML alerts**, normalizing dates, severity classes, hazards, official URLs, and deterministic `snapshot_sha256` hashes into Markdown or JSON.
2. `n8n-recall-alert.json` — Ready-to-import 5-node n8n workflow template that calls [`zhengheee/us-eu-product-recall-warning-unified`](https://apify.com/zhengheee/us-eu-product-recall-warning-unified) daily via `POST https://api.apify.com/v2/acts/zhengheee~us-eu-product-recall-warning-unified/run-sync-get-dataset-items`, filters critical **`Class I`**, **`Serious risk`**, and **`Warning Letter`** items, formats a clean alert payload, and pushes directly to Slack or any JSON webhook.

## Quickstart: Python CLI (`fetch_recalls.py`)

Requires Python 3.10+ with zero external packages.

```bash
python fetch_recalls.py --days 30 --limit 10
```

### Common Examples

```bash
# Monitor recent food, drug, device, and EU non-food recalls as a Markdown brief
python fetch_recalls.py --days 30 --limit 20

# Search by ingredient, allergen, hazard, or company name
python fetch_recalls.py --days 60 --keyword "Listeria" --limit 10

# Filter by openFDA Class I or EU Serious risk and emit standardized JSON
python fetch_recalls.py --days 30 --classification "Class I" --limit 10 --json

# Query EU Safety Gate weekly XML only and save Markdown brief to disk
python fetch_recalls.py --source eu --days 14 --limit 15 --output RECALLS_BRIEF.md
```

### CLI Flags

| Flag | Default | Description |
| --- | --- | --- |
| `--days` | `30` | Lookback window in days (`1` to `365`) applied to openFDA `report_date` and EU Safety Gate `publicationDate` |
| `--keyword` | *(none)* | Case-insensitive filter applied server-side to openFDA and locally across EU Safety Gate product & hazard fields |
| `--classification` | *(all)* | Optional severity filter (`Class I`, `Class II`, `Class III`, `Serious risk`, `Other risk levels`) |
| `--limit` | `20` | Maximum total standardized alerts returned (`1` to `100`), balanced across selected sources |
| `--source` | `all` | Feed scope: `all`, `food`, `drug`, `device`, or `eu` |
| `--output` | *(stdout)* | Optional path to write the Markdown or JSON output |
| `--json` | `false` | Emit standardized JSON array instead of a Markdown brief |
| `--timeout` | `20.0` | Per-request HTTP timeout in seconds |

### Real Standardized JSON Output Examples

```json
[
  {
    "alert_id": "H-0247-2027",
    "source_system": "OPENFDA_FOOD",
    "issue_date_utc": "2026-12-09T00:00:00Z",
    "company_or_brand": "SK Food Group",
    "product_category": "Food",
    "product_description": "Aroma Joe's Sausage Cheddar - Sausage Egg and Cheddar Cheese on Buttermilk Biscuit, 24 count case of 6.25 oz. individually wrapped sandwiches, Net Wt. 9.38 LB, Item #: 7093747, UPC: 1024683900379, Keep Frozen / Perishable, MFG By: SK Food Group Groveport, OH 43125, distributed for institutional/foodservice use only",
    "severity_class": "Class I",
    "reason_or_violation": "Product contains biscuits that were recalled by the supplier due to potential Listeria monocytogenes contamination",
    "country": "United States",
    "source_url": "https://www.accessdata.fda.gov/scripts/ires/?Event=100349",
    "snapshot_sha256": "50379d0b1871f54177ea17878c583573969ca86fd80360a278f8c7135720e48d"
  },
  {
    "alert_id": "SR/03572/26",
    "source_system": "EU_SAFETY_GATE",
    "issue_date_utc": "2026-12-09T00:00:00Z",
    "company_or_brand": "JATRHG",
    "product_category": "Electrical appliances and equipment",
    "product_description": "Charging station | S1 Borne de Recharge 7kW pour Véhicule Électrique 32A Monophasé | Model: S1_72_8M | Barcode: 7079317191322 | Charging station 7kW for electric vehicle (EV), 32A single-phase.",
    "severity_class": "Serious risk",
    "reason_or_violation": "[Electric shock] The manual's information is incomplete and therefore does not describe the type and the ratings of the product. Moreover, the coupler socket of the vehicle is not equipped with safety shutters. The user could therefore have access to live parts and receive an electric shock. The product does not comply with the requirements of the Low Voltage Directive nor with the European standards EN 61851-1 and EN 62196-1.",
    "country": "France",
    "source_url": "https://ec.europa.eu/safety-gate-alerts/screen/webReport/alertDetail/10119421",
    "snapshot_sha256": "3e4418c003690f0cfd738de8d5e91b20d3e0b73f69806e5f27c0dc1efec6ffb5"
  }
]
```

## Quickstart: n8n Daily Recall & FDA Warning Letter Alert Workflow

1. Open n8n and import `n8n-recall-alert.json` (**Workflows -> Import from File**).
2. Set two environment variables in your n8n instance:
   - `APIFY_API_TOKEN` — your Apify API token for [`zhengheee/us-eu-product-recall-warning-unified`](https://apify.com/zhengheee/us-eu-product-recall-warning-unified)
   - `ALERT_WEBHOOK_URL` — your Slack Incoming Webhook, Teams/Discord bridge, or internal compliance webhook URL
3. Optional: edit the JSON body in **Run Apify US FDA & EU Recall Monitor** to target specific `keywords` (e.g. an ingredient, supplier, or brand) or restrict `sources`.
4. Activate the workflow to receive daily alerts for every **`Class I`** recall, **`Serious risk`** EU Safety Gate notice, and **`Warning Letter`**.

## Local CLI vs. Hosted Apify Actor vs. Managed Watchlist ($299/mo)

| Tier | Coverage & Automation | Link |
| --- | --- | --- |
| **This Starter CLI (`fetch_recalls.py`)** | Local exploration of openFDA Food/Drug/Device Enforcement Recalls + EU Safety Gate weekly XML with zero dependencies | [fetch_recalls.py](./fetch_recalls.py) |
| **Hosted Apify Actor (Pay-Per-Result)** | Adds **US FDA Warning Letters** (missing from openFDA), unified 5-source schema, deterministic `snapshot_sha256` change tracking, zero proxy cost (`128 MB` RAM), and instant n8n/Make/Zapier API calls | [apify.com/zhengheee/us-eu-product-recall-warning-unified](https://apify.com/zhengheee/us-eu-product-recall-warning-unified) |
| **Managed Compliance Red-Alert Monitoring ($299/mo)** | Dedicated ingredient, SKU, barcode, supplier & category watchlists across US FDA + EU Safety Gate with curated Slack, email, and webhook red-alert digests | [pastlight.dev](https://pastlight.dev/) |

## Official Data Sources

- **US openFDA Enforcement Reports (Food, Drug, Device):** `https://api.fda.gov/{food|drug|device}/enforcement.json`
- **EU Safety Gate Official Weekly XML (CC0 Public Open Data):** `https://ec.europa.eu/safety-gate-alerts/api/download/weeklyReport/list/xml/en`
- **US FDA Warning Letters (included in the hosted Apify Actor & n8n template):** `https://www.fda.gov/inspections-compliance-enforcement-and-criminal-investigations/compliance-actions-and-activities/warning-letters`

## License

MIT — see [LICENSE](./LICENSE).
