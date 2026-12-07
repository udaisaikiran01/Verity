from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.database import seed_database, validate_integrity
from app.generator import generate_dataset, write_csvs


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate and seed VERITY Phase 1 data")
    parser.add_argument("--seed", type=int, default=20261206)
    parser.add_argument("--db", type=Path, default=Path("data/verity.db"))
    parser.add_argument("--csv-dir", type=Path, default=Path("data/generated"))
    args = parser.parse_args()

    bundle = generate_dataset(seed=args.seed)
    write_csvs(bundle, args.csv_dir)
    seed_database(args.db, bundle)
    problems = validate_integrity(args.db)
    print(f"seed={args.seed}")
    print(f"database={args.db}")
    print(f"csv_dir={args.csv_dir}")
    print("record_counts=" + str({
        "vendors": len(bundle.vendors),
        "purchase_orders": len(bundle.purchase_orders),
        "purchase_order_lines": len(bundle.purchase_order_lines),
        "invoices": len(bundle.invoices),
        "invoice_lines": len(bundle.invoice_lines),
        "goods_receipts": len(bundle.goods_receipts),
        "payments": len(bundle.payments),
    }))
    print("scenario_distribution=" + str(dict(Counter(invoice.scenario_label.value for invoice in bundle.invoices))))
    print("integrity=" + ("PASS" if not problems else f"FAIL: {problems}"))
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
