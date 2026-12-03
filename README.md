# LensAssist

**Snap a receipt or vendor invoice, get a categorised, arithmetic-checked ledger entry, and export it straight to QuickBooks.**

LensAssist is a React Native app with a FastAPI backend. It sends photos to Claude Vision and turns the reply into structured records. It started as a general "point your camera at anything" assistant at a hackathon. Since then I've rebuilt the receipt path into a small bookkeeping tool with tests and CI.

[![CI](https://github.com/Ritik650/Lens-Assist/actions/workflows/ci.yml/badge.svg)](https://github.com/Ritik650/Lens-Assist/actions/workflows/ci.yml)
![Python 3.11](https://img.shields.io/badge/python-3.11-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

<!-- Demo GIF: record a receipt scan in the app (Expo Go screen recording), save it as docs/receipt-scan.gif and add:
![Scanning a receipt](docs/receipt-scan.gif) -->

## How it works

```mermaid
flowchart LR
    A["Phone app<br/>Expo / React Native"] -- "photo (base64) + JWT" --> B["FastAPI<br/>POST /api/scan"]
    B -- "image + extraction schema" --> C["Claude Vision<br/>claude-sonnet-4-5"]
    C -- "structured JSON" --> B
    B -- "category · total check ·<br/>duplicate check" --> D[("SQLite<br/>expenses · payables")]
    D -- "GET /api/expenses/export?format=qbo" --> E["QuickBooks Online<br/>bank import CSV"]
```

1. The app compresses the photo and posts it with the scan mode (`receipt`, `invoice` or `auto`).
2. The backend sends it to Claude with a mode-specific JSON schema. Receipts get a fixed category list; invoices get vendor, invoice number, due date, a GST/tax breakdown and line items.
3. Deterministic Python checks the result before saving. Do the line items plus tax add up to the total? Is the same store, date and total already saved? Anything suspicious is saved with `needs_review = true` and a reason.
4. Expenses can be filtered, summarised and exported as a CSV that QuickBooks Online imports.

## Features

**Bookkeeping**
- **Receipt capture.** Extracts store, date, currency, line items, tax, discount and total.
- **Fixed categories.** Claude must pick one of `food`, `travel`, `office supplies`, `utilities`, `software` or `other`. Anything else is stored as `other`.
- **Total check.** Line items + tax − discount must equal the printed total, with a ±0.50 allowance for round-off. If not, the expense gets `needs_review` and a reason such as `off by +100.00`.
- **Duplicate check.** If the same store (ignoring case and spacing), date and total are already saved, the new expense is kept but flagged as a possible duplicate of the earlier one.
- **Invoice mode.** A second extraction schema for vendor bills (vendor, GSTIN, invoice number, invoice and due dates, CGST/SGST/IGST breakdown, line items), stored as payables. Payables are listed by due date with an overdue flag, an outstanding/overdue summary and a mark-paid endpoint.
- **QuickBooks-ready export.** `GET /api/expenses/export?format=qbo` returns the 3-column `Date, Description, Amount` CSV that QuickBooks Online accepts under *Banking → Upload transactions*. Money out is negative, and flagged duplicates are left out.
- **Accuracy script.** [`backend/evals/`](backend/evals/) scores extraction field by field against hand-typed values for real receipts.

**General scanning (from the hackathon)**
- 26 scan modes: medicine, food labels, chemicals, plants, parking signs, documents and more. Each is personalised with the user's allergies, medications and diet.
- Scan memory: the last 15 scans go into the prompt so Claude can warn about cross-item interactions.
- A streamed plain-language summary (SSE), family-member safety checks, voice read-out and 9 Indian languages.

## Bookkeeping API

All endpoints are under `/api` and need `Authorization: Bearer <token>` from `/api/auth/login`.

| Method | Path | What it does |
|---|---|---|
| `POST` | `/scan` | Scan an image (`scan_mode`: `receipt`, `invoice`, `auto`, ...). The response includes a `bookkeeping` block with the saved record and any review flags. |
| `GET` | `/expenses?month=2026-03&category=travel` | List expenses, newest first |
| `GET` | `/expenses/summary` | Totals by category, plus how many need review |
| `GET` | `/expenses/export?format=qbo` | QuickBooks CSV. Options: `month`, `category`, `date_format=mdy\|dmy`, `include_duplicates` |
| `GET` | `/payables?status=unpaid` | Vendor invoices, soonest due first, with `is_overdue` |
| `GET` | `/payables/summary` | Outstanding and overdue totals |
| `POST` | `/payables/{id}/mark-paid` | Mark an invoice as paid |

Interactive docs are at `http://localhost:8000/docs` when the backend is running.

## Run it locally

**Backend** (Python 3.11)

```bash
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # then set ANTHROPIC_API_KEY and SECRET_KEY
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

**Mobile app** (Node 20+, Expo Go on your phone)

```bash
cd mobile
npm install
# point the app at your machine: edit API_BASE_URL in constants/api.ts, e.g. http://192.168.1.20:8000/api
npx expo start                     # scan the QR code with Expo Go
```

**Tests and lint**

```bash
cd backend
pip install -r requirements-dev.txt
pytest          # Claude is mocked with saved sample responses; no API key needed
ruff check .
```

GitHub Actions runs both on every push ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)).

## Measuring extraction accuracy

`python -m evals.receipt_accuracy` sends each receipt in `backend/evals/receipts/` through the same Claude call the app makes. It reports per-field accuracy for store, date, total, tax, currency, category and item count, and how many receipts the total check would flag. Claude's answers are cached, so re-scoring is free. See [`backend/evals/README.md`](backend/evals/README.md).

The labelled set of real receipts is still being collected; the results table will go here.

## Project structure

```
backend/
  app/
    routers/       auth, scan, expenses (incl. export), payables, profile
    services/      ai_engine.py (Claude prompts + calls), bookkeeping.py (checks, export)
    models/        SQLAlchemy models (Expense, Payable, Scan, ...)
  tests/           pytest suite + saved Claude responses in tests/fixtures/
  evals/           receipt accuracy script and ground truth
mobile/
  app/             Expo Router screens: (tabs)/scan, scan/result, dashboard, history, ...
  services/        API client, SSE streaming, offline fallback
```

## Known limitations

- **JSON comes from prompting.** The pinned Anthropic SDK (0.28) predates structured outputs, so the schema is enforced by instructions. A malformed reply makes `/scan` return 500 and nothing is saved.
- **No migrations.** Tables come from `create_all`. After pulling these changes, delete an old `lensassist.db` so the new columns (`needs_review`, `tax`, `payables`, ...) get created.
- **One currency at a time.** The summary and the QuickBooks export add amounts without converting currencies. QuickBooks assumes the bank account's currency.
- **Flags can't be resolved in the app yet.** There's no endpoint to edit, dismiss or delete a flagged expense. The mobile app shows flags on the scan result, but there are no expense or payables list screens yet.
- **Ambiguous dates are read day-first.** For example, 03/04/2026 becomes 3 April, which suits Indian receipts.
- **Dev setup only.** It uses SQLite and open CORS, and `SECRET_KEY` falls back to a placeholder if unset. The health-related scan modes are informational, not medical advice.

## Background

LensAssist started as a **Team InnovAIT** hackathon project. During the hackathon I built the FastAPI backend, the Claude Vision pipeline (prompts, the JSON extraction schema, scan memory and family analysis) and the React Native app.

After the hackathon I turned the receipt scanner into a bookkeeping tool. I added the fixed category list (receipts used to be saved as `food` regardless), the total and duplicate checks, invoice mode with payables, the QuickBooks export, the accuracy script, the pytest suite and CI. I also fixed a dependency pin that broke registration on fresh installs.

## License

[MIT](LICENSE)
