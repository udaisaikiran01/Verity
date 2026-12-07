from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

Money = Annotated[Decimal, Field(max_digits=14, decimal_places=2, ge=Decimal("0"))]
Quantity = Annotated[Decimal, Field(max_digits=14, decimal_places=3, gt=Decimal("0"))]


class ScenarioLabel(StrEnum):
    VALID = "valid_invoice"
    AMOUNT_MISMATCH = "amount_mismatch"
    GOODS_RECEIPT_MISMATCH = "goods_receipt_mismatch"
    MISSING_PO = "missing_purchase_order"
    DUPLICATE_INVOICE = "duplicate_invoice"
    PREVIOUSLY_PAID = "previously_paid_invoice"
    INCOMPLETE_RECEIPT = "incomplete_goods_receipt"
    MISSING_VENDOR = "missing_vendor"
    COMPLEX_EXCEPTION = "complex_exception"


class ExpectedOutcome(StrEnum):
    NO_EXCEPTION = "no_exception_identified"
    REVIEW_AMOUNT = "review_amount_mismatch"
    REVIEW_RECEIPT = "review_goods_receipt_quantity"
    REJECT_MISSING_PO = "hold_missing_purchase_order"
    REVIEW_DUPLICATE = "review_potential_duplicate"
    NO_DUPLICATE_PAYMENT = "verify_payment_status"
    HOLD_INCOMPLETE_RECEIPT = "hold_until_receipt_complete"
    VERIFY_VENDOR = "verify_vendor_record"
    CONSOLIDATED_REVIEW = "consolidated_exception_review"


class ProcurementModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Vendor(ProcurementModel):
    vendor_id: str = Field(min_length=1, max_length=32)
    vendor_name: str = Field(min_length=1, max_length=120)
    status: str = Field(pattern=r"^(ACTIVE|INACTIVE|BLOCKED)$")
    tax_identifier: str = Field(min_length=5, max_length=32)
    created_at: date


class PurchaseOrder(ProcurementModel):
    po_id: str = Field(min_length=1, max_length=32)
    vendor_id: str = Field(min_length=1, max_length=32)
    po_date: date
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    total_amount: Money
    status: str = Field(pattern=r"^(OPEN|CLOSED|CANCELLED)$")
    scenario_label: ScenarioLabel | None = None
    expected_outcome: ExpectedOutcome | None = None


class PurchaseOrderLine(ProcurementModel):
    po_line_id: str = Field(min_length=1, max_length=40)
    po_id: str
    line_number: int = Field(ge=1)
    item_code: str = Field(min_length=1, max_length=32)
    description: str = Field(min_length=1, max_length=200)
    ordered_quantity: Quantity
    unit_price: Money
    line_amount: Money


class Invoice(ProcurementModel):
    invoice_id: str = Field(min_length=1, max_length=32)
    invoice_number: str = Field(min_length=1, max_length=64)
    vendor_id: str | None = None
    vendor_reference: str = Field(min_length=1, max_length=32)
    po_id: str | None = None
    po_reference: str = Field(min_length=1, max_length=32)
    invoice_date: date
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    total_amount: Money
    status: str = Field(pattern=r"^(SUBMITTED|APPROVED|PAID|ON_HOLD)$")
    scenario_label: ScenarioLabel
    expected_outcome: ExpectedOutcome

    @field_validator("vendor_id", "po_id", mode="before")
    @classmethod
    def empty_ids_to_none(cls, value: str | None) -> str | None:
        return value or None


class InvoiceLine(ProcurementModel):
    invoice_line_id: str = Field(min_length=1, max_length=40)
    invoice_id: str
    po_line_id: str | None = None
    item_code: str = Field(min_length=1, max_length=32)
    invoiced_quantity: Quantity
    unit_price: Money
    line_amount: Money


class GoodsReceipt(ProcurementModel):
    receipt_id: str = Field(min_length=1, max_length=40)
    po_id: str
    po_line_id: str
    receipt_date: date
    received_quantity: Quantity
    status: str = Field(pattern=r"^(RECEIVED|PARTIAL|CANCELLED)$")


class Payment(ProcurementModel):
    payment_id: str = Field(min_length=1, max_length=40)
    invoice_id: str
    payment_date: date
    payment_amount: Money
    payment_status: str = Field(pattern=r"^(PAID|PENDING|REVERSED)$")
    payment_reference: str = Field(min_length=1, max_length=64)


class DatasetBundle(ProcurementModel):
    vendors: list[Vendor]
    purchase_orders: list[PurchaseOrder]
    purchase_order_lines: list[PurchaseOrderLine]
    invoices: list[Invoice]
    invoice_lines: list[InvoiceLine]
    goods_receipts: list[GoodsReceipt]
    payments: list[Payment]
