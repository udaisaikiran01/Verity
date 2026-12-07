from __future__ import annotations

import random
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from app.models import (
    DatasetBundle,
    ExpectedOutcome,
    GoodsReceipt,
    Invoice,
    InvoiceLine,
    Payment,
    PurchaseOrder,
    PurchaseOrderLine,
    ScenarioLabel,
    Vendor,
)


SCENARIO_OUTCOMES = {
    ScenarioLabel.VALID: ExpectedOutcome.NO_EXCEPTION,
    ScenarioLabel.AMOUNT_MISMATCH: ExpectedOutcome.REVIEW_AMOUNT,
    ScenarioLabel.GOODS_RECEIPT_MISMATCH: ExpectedOutcome.REVIEW_RECEIPT,
    ScenarioLabel.MISSING_PO: ExpectedOutcome.REJECT_MISSING_PO,
    ScenarioLabel.DUPLICATE_INVOICE: ExpectedOutcome.REVIEW_DUPLICATE,
    ScenarioLabel.PREVIOUSLY_PAID: ExpectedOutcome.NO_DUPLICATE_PAYMENT,
    ScenarioLabel.INCOMPLETE_RECEIPT: ExpectedOutcome.HOLD_INCOMPLETE_RECEIPT,
    ScenarioLabel.MISSING_VENDOR: ExpectedOutcome.VERIFY_VENDOR,
    ScenarioLabel.COMPLEX_EXCEPTION: ExpectedOutcome.CONSOLIDATED_REVIEW,
}


def _money(value: str | Decimal) -> Decimal:
    return Decimal(value).quantize(Decimal("0.01"))


def generate_dataset(seed: int = 20261206) -> DatasetBundle:
    rng = random.Random(seed)
    base_date = date(2026, 1, 5)
    vendors = [
        Vendor(vendor_id=f"V{index:03d}", vendor_name=name, status=status, tax_identifier=f"TAX-{index:06d}", created_at=base_date - timedelta(days=index * 17))
        for index, (name, status) in enumerate(
            [("Northstar Industrial Supplies", "ACTIVE"), ("BluePeak Logistics", "ACTIVE"), ("Cedar Office Systems", "ACTIVE"), ("Delta Components", "BLOCKED"), ("Evergreen Facilities", "INACTIVE")],
            start=1,
        )
    ]
    purchase_orders: list[PurchaseOrder] = []
    po_lines: list[PurchaseOrderLine] = []
    invoices: list[Invoice] = []
    invoice_lines: list[InvoiceLine] = []
    receipts: list[GoodsReceipt] = []
    payments: list[Payment] = []

    scenario_specs = [
        ("valid_invoice", "V001", "PO001", "INV001", "INV-1001", "valid_invoice", "APPROVED", "100.00", "100.00", "10", "10"),
        ("amount_mismatch", "V002", "PO002", "INV002", "INV-1002", "amount_mismatch", "ON_HOLD", "250.00", "275.00", "5", "5"),
        ("goods_receipt_mismatch", "V003", "PO003", "INV003", "INV-1003", "goods_receipt_mismatch", "ON_HOLD", "300.00", "300.00", "12", "12"),
        ("missing_purchase_order", "V001", None, "INV004", "INV-1004", "missing_purchase_order", "ON_HOLD", "175.00", "175.00", "7", "7"),
        ("duplicate_invoice", "V002", "PO005", "INV005", "INV-1005", "duplicate_invoice", "ON_HOLD", "420.00", "420.00", "14", "14"),
        ("duplicate_invoice", "V002", "PO005", "INV006", "INV-1005", "duplicate_invoice", "ON_HOLD", "420.00", "420.00", "14", "14"),
        ("previously_paid_invoice", "V003", "PO007", "INV007", "INV-1007", "previously_paid_invoice", "PAID", "90.00", "90.00", "3", "3"),
        ("incomplete_goods_receipt", "V001", "PO008", "INV008", "INV-1008", "incomplete_goods_receipt", "ON_HOLD", "160.00", "160.00", "8", "8"),
        ("missing_vendor", None, "PO009", "INV009", "INV-1009", "missing_vendor", "ON_HOLD", "80.00", "80.00", "4", "4"),
        ("complex_exception", "V004", "PO010", "INV010", "INV-1010", "complex_exception", "ON_HOLD", "500.00", "575.00", "20", "20"),
        ("valid_invoice", "V005", "PO011", "INV011", "INV-1011", "valid_invoice", "APPROVED", "125.00", "125.00", "5", "5"),
        ("amount_mismatch", "V003", "PO012", "INV012", "INV-1012", "amount_mismatch", "ON_HOLD", "600.00", "630.00", "15", "15"),
        ("previously_paid_invoice", "V001", "PO013", "INV013", "INV-1013", "previously_paid_invoice", "PAID", "210.00", "210.00", "7", "7"),
        ("incomplete_goods_receipt", "V002", "PO014", "INV014", "INV-1014", "incomplete_goods_receipt", "ON_HOLD", "330.00", "330.00", "11", "11"),
    ]

    for index, (_, vendor_id, po_id, invoice_id, invoice_number, scenario_value, status, po_amount, invoice_amount, ordered_qty, invoiced_qty) in enumerate(scenario_specs, start=1):
        scenario = ScenarioLabel(scenario_value)
        outcome = SCENARIO_OUTCOMES[scenario]
        po_line_id = f"POL{index:03d}"
        item_code = f"ITEM-{rng.randint(100, 999)}"
        unit_price = _money(_money(po_amount) / Decimal(ordered_qty))
        is_new_po = po_id and not any(existing.po_id == po_id for existing in purchase_orders)
        if is_new_po:
            purchase_orders.append(PurchaseOrder(po_id=po_id, vendor_id=vendor_id or "V001", po_date=base_date + timedelta(days=index), currency="USD", total_amount=_money(po_amount), status="OPEN", scenario_label=scenario, expected_outcome=outcome))
            po_lines.append(PurchaseOrderLine(po_line_id=po_line_id, po_id=po_id, line_number=1, item_code=item_code, description=f"Synthetic {item_code}", ordered_quantity=Decimal(ordered_qty), unit_price=unit_price, line_amount=_money(po_amount)))
        if po_id:
            po_line_id = next(line.po_line_id for line in po_lines if line.po_id == po_id)
        invoices.append(Invoice(invoice_id=invoice_id, invoice_number=invoice_number, vendor_id=vendor_id, vendor_reference=vendor_id or "V999", po_id=po_id, po_reference=po_id or "PO-MISSING", invoice_date=base_date + timedelta(days=index + 3), currency="USD", total_amount=_money(invoice_amount), status=status, scenario_label=scenario, expected_outcome=outcome))
        invoice_lines.append(InvoiceLine(invoice_line_id=f"INVL{index:03d}", invoice_id=invoice_id, po_line_id=po_line_id if po_id else None, item_code=item_code, invoiced_quantity=Decimal(invoiced_qty), unit_price=_money(_money(invoice_amount) / Decimal(invoiced_qty)), line_amount=_money(invoice_amount)))
        if po_id and is_new_po:
            received = Decimal(invoiced_qty)
            if scenario in {ScenarioLabel.GOODS_RECEIPT_MISMATCH, ScenarioLabel.INCOMPLETE_RECEIPT, ScenarioLabel.COMPLEX_EXCEPTION}:
                received = Decimal(ordered_qty) - Decimal("2")
            receipts.append(GoodsReceipt(receipt_id=f"GR{index:03d}", po_id=po_id, po_line_id=po_line_id, receipt_date=base_date + timedelta(days=index + 2), received_quantity=received, status="PARTIAL" if received < Decimal(invoiced_qty) else "RECEIVED"))
        if scenario == ScenarioLabel.PREVIOUSLY_PAID:
            payments.append(Payment(payment_id=f"PAY{index:03d}", invoice_id=invoice_id, payment_date=base_date + timedelta(days=index + 10), payment_amount=_money(invoice_amount), payment_status="PAID", payment_reference=f"PAY-REF-{index:04d}"))

    return DatasetBundle(vendors=vendors, purchase_orders=purchase_orders, purchase_order_lines=po_lines, invoices=invoices, invoice_lines=invoice_lines, goods_receipts=receipts, payments=payments)


def write_csvs(bundle: DatasetBundle, output_dir: Path) -> None:
    import csv

    output_dir.mkdir(parents=True, exist_ok=True)
    tables = {
        "vendors": bundle.vendors,
        "purchase_orders": bundle.purchase_orders,
        "purchase_order_lines": bundle.purchase_order_lines,
        "invoices": bundle.invoices,
        "invoice_lines": bundle.invoice_lines,
        "goods_receipts": bundle.goods_receipts,
        "payments": bundle.payments,
    }
    for name, records in tables.items():
        rows = [record.model_dump(mode="json") for record in records]
        with (output_dir / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
            if not rows:
                continue
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
