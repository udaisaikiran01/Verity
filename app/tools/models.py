from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ToolModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class EvidenceReference(ToolModel):
    record_type: str
    record_id: str
    field_name: str | None = None
    value: Any | None = None


class Discrepancy(ToolModel):
    category: str
    severity: Literal["info", "low", "medium", "high"]
    description: str
    evidence: list[EvidenceReference] = Field(default_factory=list)


class PurchaseOrderValidationInput(ToolModel):
    invoice_id: str | None = Field(default=None, min_length=1)
    po_id: str | None = Field(default=None, min_length=1)


class PurchaseOrderValidationResult(ToolModel):
    invoice_id: str | None = None
    po_id: str | None = None
    invoice_found: bool
    po_found: bool
    vendor_match: bool | None = None
    amount_match: bool | None = None
    quantity_match: bool | None = None
    discrepancies: list[Discrepancy] = Field(default_factory=list)
    evidence: list[EvidenceReference] = Field(default_factory=list)


class GoodsReceiptInput(ToolModel):
    invoice_id: str | None = Field(default=None, min_length=1)
    po_id: str | None = Field(default=None, min_length=1)


class GoodsReceiptLineResult(ToolModel):
    po_line_id: str
    invoiced_quantity: Decimal | None = None
    received_quantity: Decimal
    discrepancy: bool
    evidence: list[EvidenceReference] = Field(default_factory=list)


class GoodsReceiptResult(ToolModel):
    invoice_id: str | None = None
    po_id: str | None = None
    found: bool
    total_invoiced_quantity: Decimal | None = None
    total_received_quantity: Decimal | None = None
    incomplete_delivery: bool | None = None
    quantity_discrepancy: bool | None = None
    lines: list[GoodsReceiptLineResult] = Field(default_factory=list)
    discrepancies: list[Discrepancy] = Field(default_factory=list)
    evidence: list[EvidenceReference] = Field(default_factory=list)


class VendorInvestigationInput(ToolModel):
    vendor_id: str | None = Field(default=None, min_length=1)
    invoice_id: str | None = Field(default=None, min_length=1)


class VendorInvestigationResult(ToolModel):
    vendor_id: str | None = None
    found: bool
    vendor_name: str | None = None
    status: str | None = None
    transaction_count: int = Field(default=0, ge=0)
    transaction_ids: list[str] = Field(default_factory=list)
    inconsistencies: list[Discrepancy] = Field(default_factory=list)
    evidence: list[EvidenceReference] = Field(default_factory=list)


class DuplicateInvoiceInput(ToolModel):
    invoice_id: str = Field(min_length=1)


class DuplicateComparison(ToolModel):
    invoice_id: str
    invoice_number_match: bool
    vendor_match: bool
    date_match: bool
    amount_match: bool
    exact_match: bool
    evidence: list[EvidenceReference] = Field(default_factory=list)


class DuplicateInvoiceResult(ToolModel):
    invoice_id: str
    found: bool
    matching_invoice_ids: list[str] = Field(default_factory=list)
    exact_duplicate: bool = False
    potential_duplicate: bool = False
    comparisons: list[DuplicateComparison] = Field(default_factory=list)
    discrepancies: list[Discrepancy] = Field(default_factory=list)
    evidence: list[EvidenceReference] = Field(default_factory=list)


class PaymentHistoryInput(ToolModel):
    invoice_id: str = Field(min_length=1)


class PaymentRecord(ToolModel):
    payment_id: str
    payment_date: str
    payment_amount: Decimal
    payment_status: str
    payment_reference: str


class PaymentHistoryResult(ToolModel):
    invoice_id: str
    found: bool
    payment_records: list[PaymentRecord] = Field(default_factory=list)
    previously_paid: bool = False
    outstanding: bool = False
    repeated_payment_indicator: bool = False
    discrepancies: list[Discrepancy] = Field(default_factory=list)
    evidence: list[EvidenceReference] = Field(default_factory=list)


class ResolutionReportInput(ToolModel):
    invoice_id: str
    findings: list[Discrepancy] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)


class ResolutionReportResult(ToolModel):
    invoice_id: str
    summary: str
    recommendation: str
    confidence: Literal["high", "medium", "low"]
    human_approval_required: bool
    discrepancies: list[Discrepancy] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
