from __future__ import annotations

import sqlite3
from decimal import Decimal

import pytest

from app.database import connect, seed_database, validate_integrity
from app.generator import generate_dataset
from app.models import Invoice, ScenarioLabel


def test_dataset_is_reproducible_for_same_seed() -> None:
    first = generate_dataset(seed=77)
    second = generate_dataset(seed=77)
    assert first.model_dump(mode="json") == second.model_dump(mode="json")


def test_dataset_varies_for_different_seed() -> None:
    first = generate_dataset(seed=77)
    second = generate_dataset(seed=78)
    assert first.invoices[0].invoice_lines if False else first.invoice_lines[0].item_code != second.invoice_lines[0].item_code


def test_money_is_decimal_and_not_float() -> None:
    invoice = generate_dataset().invoices[1]
    assert isinstance(invoice.total_amount, Decimal)
    assert invoice.total_amount == Decimal("275.00")


def test_required_scenarios_are_present() -> None:
    labels = {invoice.scenario_label for invoice in generate_dataset().invoices}
    assert labels == set(ScenarioLabel)


def test_invalid_invoice_is_rejected() -> None:
    with pytest.raises(ValueError):
        Invoice(invoice_id="I", invoice_number="N", vendor_id="V1", vendor_reference="V1", po_id="P1", po_reference="P1", invoice_date="2026-01-01", currency="USD", total_amount=1.5, status="UNKNOWN", scenario_label="valid_invoice", expected_outcome="no_exception_identified")


def test_seed_uses_temporary_database_and_enforces_relationships(tmp_path) -> None:
    db_path = tmp_path / "test-verity.db"
    bundle = generate_dataset(seed=123)
    seed_database(db_path, bundle)
    assert validate_integrity(db_path) == []
    with connect(db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM invoices").fetchone()[0] == len(bundle.invoices)
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("DELETE FROM vendors WHERE vendor_id = 'V001'")


def test_expected_outcomes_are_populated() -> None:
    bundle = generate_dataset()
    assert all(invoice.expected_outcome.value for invoice in bundle.invoices)
    assert all(po.expected_outcome.value for po in bundle.purchase_orders)
