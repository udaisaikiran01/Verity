from __future__ import annotations

from pathlib import Path

from app.llm.base import ToolDefinition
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
from app.data.repositories import ProcurementRepository


def procurement_tool_definitions(db_path: Path) -> list[ToolDefinition]:
    repository = ProcurementRepository(db_path)
    return [
        ToolDefinition("validate_purchase_order", "Validate the invoice against its purchase order, vendor, amount, and quantity.", PurchaseOrderValidationInput, lambda request: validate_purchase_order(repository, request)),
        ToolDefinition("check_goods_receipts", "Compare invoiced quantities with non-cancelled goods receipt quantities.", GoodsReceiptInput, lambda request: check_goods_receipts(repository, request)),
        ToolDefinition("investigate_vendor", "Retrieve vendor status and a compact transaction-history summary.", VendorInvestigationInput, lambda request: investigate_vendor(repository, request)),
        ToolDefinition("detect_duplicate_invoice", "Find invoice-number matches and compare vendor, date, and amount without automatically alleging fraud.", DuplicateInvoiceInput, lambda request: detect_duplicate_invoice(repository, request)),
        ToolDefinition("lookup_payment_history", "Retrieve payment records and identify paid, outstanding, or repeated payment indicators.", PaymentHistoryInput, lambda request: lookup_payment_history(repository, request)),
        ToolDefinition("generate_resolution_report", "Build a structured, evidence-aware recommendation from supplied findings and missing evidence.", ResolutionReportInput, generate_resolution_report),
    ]
