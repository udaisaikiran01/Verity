from __future__ import annotations

import csv
import sqlite3
from pathlib import Path
from typing import Iterable

from app.models import DatasetBundle


TABLE_ORDER = (
    "vendors",
    "purchase_orders",
    "purchase_order_lines",
    "invoices",
    "invoice_lines",
    "goods_receipts",
    "payments",
)


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database(db_path: Path, schema_path: Path | None = None) -> None:
    schema_path = schema_path or Path(__file__).with_name("schema.sql")
    with connect(db_path) as connection:
        connection.executescript(schema_path.read_text(encoding="utf-8"))
        # Phase 7A adds execution metadata to an already deployed Phase 6 table.
        # SQLite has no CREATE TABLE IF NOT EXISTS migration semantics, so make
        # this small additive migration safe and repeatable.
        columns = {row[1] for row in connection.execute("PRAGMA table_info(resolution_records)")}
        if "action_type" not in columns:
            connection.execute("ALTER TABLE resolution_records ADD COLUMN action_type TEXT NOT NULL DEFAULT 'CREATE_EXCEPTION_CASE'")
        if "target_record_id" not in columns:
            connection.execute("ALTER TABLE resolution_records ADD COLUMN target_record_id TEXT")


def _rows(bundle: DatasetBundle) -> dict[str, list[dict[str, object]]]:
    return {
        "vendors": [model.model_dump(mode="json") for model in bundle.vendors],
        "purchase_orders": [model.model_dump(mode="json") for model in bundle.purchase_orders],
        "purchase_order_lines": [model.model_dump(mode="json") for model in bundle.purchase_order_lines],
        "invoices": [model.model_dump(mode="json") for model in bundle.invoices],
        "invoice_lines": [model.model_dump(mode="json") for model in bundle.invoice_lines],
        "goods_receipts": [model.model_dump(mode="json") for model in bundle.goods_receipts],
        "payments": [model.model_dump(mode="json") for model in bundle.payments],
    }


def seed_database(db_path: Path, bundle: DatasetBundle) -> None:
    initialize_database(db_path)
    rows = _rows(bundle)
    with connect(db_path) as connection:
        connection.execute("BEGIN")
        for table in reversed(TABLE_ORDER):
            connection.execute(f"DELETE FROM {table}")
        for table in TABLE_ORDER:
            table_rows = rows[table]
            if not table_rows:
                continue
            columns = list(table_rows[0])
            placeholders = ",".join("?" for _ in columns)
            sql = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders})"
            connection.executemany(sql, [tuple(row[column] for column in columns) for row in table_rows])
        connection.commit()


def validate_integrity(db_path: Path) -> list[str]:
    problems: list[str] = []
    with connect(db_path) as connection:
        foreign_key_errors = connection.execute("PRAGMA foreign_key_check").fetchall()
        problems.extend(f"foreign_key_check: {tuple(row)}" for row in foreign_key_errors)
        for table in TABLE_ORDER:
            count = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            if count == 0:
                problems.append(f"table is empty: {table}")
    return problems


def export_table_csv(db_path: Path, table: str, output_path: Path) -> None:
    if table not in TABLE_ORDER:
        raise ValueError(f"Unsupported export table: {table}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as connection, output_path.open("w", newline="", encoding="utf-8") as handle:
        cursor = connection.execute(f"SELECT * FROM {table}")
        writer = csv.writer(handle)
        writer.writerow([description[0] for description in cursor.description])
        writer.writerows(cursor.fetchall())
