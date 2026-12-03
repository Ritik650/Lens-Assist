# Receipt extraction accuracy

`receipt_accuracy.py` sends real receipt photos through the same Claude call the app uses (`scan_mode="receipt"`). It then compares each extracted field with values typed in by hand.

## Add receipts

1. Put 15–20 receipt photos in `receipts/` (JPEG, PNG or WebP; convert HEIC first). Use a mix of shops, restaurants, fuel, taxis, bills and software invoices so every category shows up.
2. **Before you commit the photos**, crop or blur card numbers, phone numbers, names and addresses.
3. Add one row per photo to `ground_truth.csv`, with the values as printed:

| column | example | notes |
|---|---|---|
| `file` | `cafe-01.jpg` | file name inside `receipts/` |
| `store_name` | `Koramangala Coffee House` | matched case- and punctuation-insensitively (≥ 80% similar) |
| `date` | `2026-03-14` | any common format, compared as a date |
| `total` | `1039.50` | must match within 0.01 |
| `tax` | `49.50` | sum of the tax lines; `0` if none, blank to skip |
| `currency` | `INR` | ISO code |
| `category` | `food` | one of food, travel, office supplies, utilities, software, other |
| `item_count` | `3` | number of line items, not counting tax/total lines |

Leave a cell blank to skip that field for that receipt.

## Run

From `backend/`, with `ANTHROPIC_API_KEY` set:

```bash
python -m evals.receipt_accuracy             # calls Claude only for receipts without a cached prediction
python -m evals.receipt_accuracy --refresh   # re-run everything (after a prompt change)
python -m evals.receipt_accuracy --markdown  # table to paste into the main README
```

Claude's raw answers are cached in `predictions/`, so re-scoring after you fix a typo in `ground_truth.csv` costs nothing. Each new receipt is one Claude vision call.

The report also shows how many receipts the app's total check (line items + tax − discount = total) would flag for review.
