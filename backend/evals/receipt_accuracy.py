"""Field-by-field accuracy of receipt extraction against hand-typed ground truth.

Run from backend/ (needs ANTHROPIC_API_KEY for receipts that have no cached prediction):

    python -m evals.receipt_accuracy             # reuse cached predictions, call Claude for new receipts
    python -m evals.receipt_accuracy --refresh   # send every receipt to Claude again
    python -m evals.receipt_accuracy --markdown  # print the table as Markdown for the README

Each receipt image lives in evals/receipts/, its correct values in evals/ground_truth.csv,
and Claude's raw answer is cached in evals/predictions/<file>.json so re-runs are free.
"""

import argparse
import asyncio
import base64
import csv
import io
import json
import re
import sys
from difflib import SequenceMatcher
from pathlib import Path
from typing import Optional

from app.services.bookkeeping import check_total, normalize_category, parse_date, to_amount

HERE = Path(__file__).parent
FIELDS = ["store_name", "date", "total", "tax", "currency", "category", "item_count"]
AMOUNT_TOLERANCE = 0.01
STORE_SIMILARITY = 0.8  # OCR'd names differ in punctuation/abbreviation ("Pvt Ltd" vs "Private Limited")
MAX_EDGE = 1568  # longest side Claude uses without downscaling


def _clean(text: Optional[str]) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", (text or "").lower()).split())


def score_receipt(truth: dict, predicted: Optional[dict]) -> dict:
    """True/False per field, or None when the ground truth leaves that field blank."""
    pred = predicted or {}
    scores = {}
    for field in FIELDS:
        expected = str(truth.get(field) or "").strip()
        if not expected:
            scores[field] = None
        elif field == "store_name":
            got = _clean(pred.get("store_name"))
            scores[field] = bool(got) and SequenceMatcher(None, got, _clean(expected)).ratio() >= STORE_SIMILARITY
        elif field == "date":
            want = parse_date(expected)
            scores[field] = want is not None and parse_date(pred.get("date")) == want
        elif field in ("total", "tax"):
            got, want = to_amount(pred.get(field)), to_amount(expected)
            scores[field] = got is not None and want is not None and abs(got - want) <= AMOUNT_TOLERANCE
        elif field == "currency":
            scores[field] = str(pred.get("currency") or "").strip().upper() == expected.upper()
        elif field == "category":
            scores[field] = normalize_category(pred.get("category")) == expected.lower()
        elif field == "item_count":
            items = pred.get("items") if isinstance(pred.get("items"), list) else []
            scores[field] = len(items) == int(expected)
    return scores


def summarize(all_scores: list) -> dict:
    """{field: (correct, scored)} across receipts, ignoring fields left blank in ground truth."""
    summary = {}
    for field in FIELDS:
        values = [s[field] for s in all_scores if s.get(field) is not None]
        summary[field] = (sum(values), len(values))
    return summary


def load_ground_truth(path: Path) -> list:
    with path.open(newline="", encoding="utf-8") as f:
        return [row for row in csv.DictReader(f) if (row.get("file") or "").strip()]


def encode_image(path: Path) -> tuple:
    """Rotate per EXIF, shrink to MAX_EDGE and re-encode as JPEG (phone photos are often >5 MB)."""
    from PIL import Image, ImageOps

    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((MAX_EDGE, MAX_EDGE))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=85)
    return base64.b64encode(out.getvalue()).decode(), "image/jpeg"


async def extract(path: Path) -> dict:
    from app.services import ai_engine

    image_b64, media_type = encode_image(path)
    return await ai_engine.analyze_image(
        image_base64=image_b64, media_type=media_type, user_profile={}, scan_mode="receipt"
    )


def _receipt_info(prediction: dict) -> Optional[dict]:
    if prediction.get("detected_type") != "receipt":
        return None
    info = prediction.get("receipt_info")
    return info if isinstance(info, dict) else None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ground-truth", type=Path, default=HERE / "ground_truth.csv")
    parser.add_argument("--receipts", type=Path, default=HERE / "receipts")
    parser.add_argument("--predictions", type=Path, default=HERE / "predictions")
    parser.add_argument("--refresh", action="store_true", help="ignore cached predictions")
    parser.add_argument("--markdown", action="store_true", help="print a Markdown table")
    args = parser.parse_args(argv)

    rows = load_ground_truth(args.ground_truth)
    if not rows:
        print(f"No receipts listed in {args.ground_truth}. See evals/README.md for how to add them.")
        return 1

    args.predictions.mkdir(parents=True, exist_ok=True)
    all_scores, misses, flagged = [], [], 0
    for row in rows:
        name = row["file"].strip()
        image = args.receipts / name
        cache = args.predictions / f"{name}.json"
        if cache.exists() and not args.refresh:
            prediction = json.loads(cache.read_text(encoding="utf-8"))
        else:
            from app.config import settings

            if not settings.anthropic_api_key:
                print("ANTHROPIC_API_KEY is not set and there is no cached prediction for " + name)
                return 1
            if not image.exists():
                print(f"Missing image: {image}")
                return 1
            print(f"extracting {name} ...", file=sys.stderr)
            prediction = asyncio.run(extract(image))
            cache.write_text(json.dumps(prediction, indent=2, ensure_ascii=False), encoding="utf-8")

        receipt = _receipt_info(prediction)
        scores = score_receipt(row, receipt)
        all_scores.append(scores)
        if receipt and check_total(
            [i.get("price") for i in receipt.get("items") or [] if isinstance(i, dict)],
            receipt.get("total"), receipt.get("tax"), receipt.get("discount"),
        ):
            flagged += 1
        for field, ok in scores.items():
            if ok is False:
                got = len(receipt.get("items") or []) if (receipt and field == "item_count") else (receipt or {}).get(field)
                misses.append((name, field, row.get(field), got))

    summary = summarize(all_scores)
    correct = sum(c for c, _ in summary.values())
    scored = sum(n for _, n in summary.values())

    if args.markdown:
        print("| Field | Correct | Accuracy |")
        print("|---|---|---|")
        for field, (c, n) in summary.items():
            print(f"| {field} | {c}/{n} | {c / n:.0%} |" if n else f"| {field} | - | - |")
        print(f"| **all fields** | **{correct}/{scored}** | **{correct / scored:.0%}** |")
    else:
        print(f"\n{len(rows)} receipts\n")
        print(f"{'field':<12} {'correct':>9} {'accuracy':>9}")
        for field, (c, n) in summary.items():
            print(f"{field:<12} {f'{c}/{n}':>9} {(f'{c / n:.0%}' if n else '-'):>9}")
        print(f"{'all fields':<12} {f'{correct}/{scored}':>9} {correct / scored:>9.0%}")
        print(f"\nreceipts the total check would flag for review: {flagged}/{len(rows)}")
        if misses:
            print("\nmisses (file, field, expected, extracted):")
            for miss in misses:
                print("  ", *miss)
    return 0


if __name__ == "__main__":
    sys.exit(main())
