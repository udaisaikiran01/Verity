from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from app.database import connect


def _dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _dicts(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


class ProcurementRepository:
    """Read-only query boundary for procurement source records."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path

    def get_invoice(self, invoice_id: str) -> dict[str, Any] | None:
        with connect(self.db_path) as connection:
            return _dict(connection.execute("SELECT * FROM invoices WHERE invoice_id = ?", (invoice_id,)).fetchone())

    def get_purchase_order(self, po_id: str) -> dict[str, Any] | None:
        with connect(self.db_path) as connection:
            return _dict(connection.execute("SELECT * FROM purchase_orders WHERE po_id = ?", (po_id,)).fetchone())

    def get_purchase_order_lines(self, po_id: str) -> list[dict[str, Any]]:
        with connect(self.db_path) as connection:
            return _dicts(connection.execute("SELECT * FROM purchase_order_lines WHERE po_id = ? ORDER BY line_number", (po_id,)).fetchall())

    def get_invoice_lines(self, invoice_id: str) -> list[dict[str, Any]]:
        with connect(self.db_path) as connection:
            return _dicts(connection.execute("SELECT * FROM invoice_lines WHERE invoice_id = ? ORDER BY invoice_line_id", (invoice_id,)).fetchall())

    def get_goods_receipts(self, po_line_id: str) -> list[dict[str, Any]]:
        with connect(self.db_path) as connection:
            return _dicts(connection.execute("SELECT * FROM goods_receipts WHERE po_line_id = ? ORDER BY receipt_date, receipt_id", (po_line_id,)).fetchall())

    def get_vendor(self, vendor_id: str) -> dict[str, Any] | None:
        with connect(self.db_path) as connection:
            return _dict(connection.execute("SELECT * FROM vendors WHERE vendor_id = ?", (vendor_id,)).fetchone())

    def get_vendor_invoices(self, vendor_id: str) -> list[dict[str, Any]]:
        with connect(self.db_path) as connection:
            return _dicts(connection.execute("SELECT invoice_id, invoice_number, invoice_date, total_amount, status FROM invoices WHERE vendor_id = ? ORDER BY invoice_date, invoice_id", (vendor_id,)).fetchall())

    def find_invoice_number_matches(self, invoice_number: str, exclude_invoice_id: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM invoices WHERE invoice_number = ?"
        params: list[Any] = [invoice_number]
        if exclude_invoice_id:
            query += " AND invoice_id <> ?"
            params.append(exclude_invoice_id)
        query += " ORDER BY invoice_id"
        with connect(self.db_path) as connection:
            return _dicts(connection.execute(query, params).fetchall())

    def get_payments(self, invoice_id: str) -> list[dict[str, Any]]:
        with connect(self.db_path) as connection:
            return _dicts(connection.execute("SELECT * FROM payments WHERE invoice_id = ? ORDER BY payment_date, payment_id", (invoice_id,)).fetchall())
