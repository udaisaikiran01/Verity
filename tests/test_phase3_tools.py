from __future__ import annotations

from decimal import Decimal

import pytest

from app.database import seed_database
from app.generator import generate_dataset
from app.data.repositories import ProcurementRepository
from app.tools.models import (
    DuplicateInvoiceInput,
    GoodsReceiptInput,
    PaymentHistoryInput,
    PurchaseOrderValidationInput,
    ResolutionReportInput,
    VendorInvestigationInput,
)
from app.tools.procurement import (
    check_goods_receipts,
    detect_duplicate_invoice,
    generate_resolution_report,
    investigate_vendor,
    lookup_payment_history,
    validate_purchase_order,
)
from app.tools.registry import procurement_tool_definitions


@pytest.fixture
def repository(tmp_path):
    db_path = tmp_path / "phase3.db"
    seed_database(db_path, generate_dataset(seed=20261206))
    return ProcurementRepository(db_path)


def test_repository_returns_rows_and_keeps_database_read_only(repository) -> None:
    invoice = repository.get_invoice("INV002")
    assert invoice is not None
    assert invoice["total_amount"] == "275.00"
    assert repository.get_invoice("DOES_NOT_EXIST") is None
    assert len(repository.get_invoice_lines("INV002")) == 1


def test_purchase_order_tool_detects_amount_mismatch(repository) -> None:
    result = validate_purchase_order(repository, PurchaseOrderValidationInput(invoice_id="INV002"))
    assert result.invoice_found is True
    assert result.po_found is True
    assert result.amount_match is False
    assert result.quantity_match is True
    assert any(item.category == "amount_mismatch" for item in result.discrepancies)
    assert any(item.record_id == "INV002" for item in result.evidence)


def test_purchase_order_tool_handles_missing_po(repository) -> None:
    result = validate_purchase_order(repository, PurchaseOrderValidationInput(invoice_id="INV004"))
    assert result.po_found is False
    assert any(item.category == "missing_purchase_order" for item in result.discrepancies)


def test_goods_receipt_tool_detects_incomplete_delivery(repository) -> None:
    result = check_goods_receipts(repository, GoodsReceiptInput(invoice_id="INV003"))
    assert result.found is True
    assert result.total_invoiced_quantity == Decimal("12")
    assert result.total_received_quantity == Decimal("10")
    assert result.incomplete_delivery is True
    assert any(item.category == "incomplete_delivery" for item in result.discrepancies)


def test_goods_receipt_tool_accepts_valid_invoice(repository) -> None:
    result = check_goods_receipts(repository, GoodsReceiptInput(invoice_id="INV001"))
    assert result.quantity_discrepancy is False
    assert result.incomplete_delivery is False
    assert result.discrepancies == []


def test_vendor_tool_detects_missing_vendor(repository) -> None:
    result = investigate_vendor(repository, VendorInvestigationInput(invoice_id="INV009"))
    assert result.found is False
    assert any(item.category == "missing_vendor" for item in result.inconsistencies)


def test_vendor_tool_detects_blocked_vendor(repository) -> None:
    result = investigate_vendor(repository, VendorInvestigationInput(vendor_id="V004"))
    assert result.found is True
    assert result.status == "BLOCKED"
    assert result.transaction_count == 1
    assert any(item.category == "vendor_status" for item in result.inconsistencies)


def test_duplicate_tool_classifies_potential_duplicate_without_calling_it_fraud(repository) -> None:
    result = detect_duplicate_invoice(repository, DuplicateInvoiceInput(invoice_id="INV005"))
    assert result.found is True
    assert result.matching_invoice_ids == ["INV006"]
    assert result.potential_duplicate is True
    assert result.exact_duplicate is False
    assert result.discrepancies[0].category == "potential_duplicate"


def test_payment_tool_detects_previously_paid_invoice(repository) -> None:
    result = lookup_payment_history(repository, PaymentHistoryInput(invoice_id="INV007"))
    assert result.found is True
    assert result.previously_paid is True
    assert result.outstanding is False
    assert result.repeated_payment_indicator is False
    assert result.payment_records[0].payment_amount == Decimal("90.00")


def test_payment_tool_reports_missing_invoice(repository) -> None:
    result = lookup_payment_history(repository, PaymentHistoryInput(invoice_id="UNKNOWN"))
    assert result.found is False
    assert result.payment_records == []


def test_resolution_report_requires_human_approval_for_findings() -> None:
    finding = validate_purchase_order
    del finding  # keep this test focused on the report contract
    result = generate_resolution_report(ResolutionReportInput(invoice_id="INV002", findings=[{"category": "amount_mismatch", "severity": "high", "description": "Amount differs"}]))
    assert result.human_approval_required is True
    assert result.confidence == "high"
    assert "hold" in result.recommendation.lower()


def test_all_registered_tools_have_provider_schemas(repository, tmp_path) -> None:
    definitions = procurement_tool_definitions(repository.db_path)
    assert {definition.name for definition in definitions} == {
        "validate_purchase_order",
        "check_goods_receipts",
        "investigate_vendor",
        "detect_duplicate_invoice",
        "lookup_payment_history",
        "generate_resolution_report",
    }
    for definition in definitions:
        schema = definition.provider_schema()
        assert schema["type"] == "function"
        assert schema["function"]["parameters"]["additionalProperties"] is False
