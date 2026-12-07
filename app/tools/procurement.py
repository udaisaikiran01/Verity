from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from pathlib import Path
from typing import Any

from app.data.repositories import ProcurementRepository
from app.tools.models import (
    Discrepancy,
    DuplicateComparison,
    DuplicateInvoiceInput,
    DuplicateInvoiceResult,
    EvidenceReference,
    GoodsReceiptInput,
    GoodsReceiptLineResult,
    GoodsReceiptResult,
    PaymentHistoryInput,
    PaymentHistoryResult,
    PaymentRecord,
    PurchaseOrderValidationInput,
    PurchaseOrderValidationResult,
    ResolutionReportInput,
    ResolutionReportResult,
    VendorInvestigationInput,
    VendorInvestigationResult,
)


def _decimal(value: Any) -> Decimal:
    return Decimal(str(value))


def _evidence(record_type: str, record_id: str, field_name: str | None = None, value: Any = None) -> EvidenceReference:
    return EvidenceReference(record_type=record_type, record_id=record_id, field_name=field_name, value=value)


def _invoice_and_po(repository: ProcurementRepository, invoice_id: str | None, po_id: str | None) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    invoice = repository.get_invoice(invoice_id) if invoice_id else None
    resolved_po_id = po_id or (invoice.get("po_id") if invoice else None)
    purchase_order = repository.get_purchase_order(resolved_po_id) if resolved_po_id else None
    return invoice, purchase_order


def validate_purchase_order(repository: ProcurementRepository, request: PurchaseOrderValidationInput) -> PurchaseOrderValidationResult:
    invoice, purchase_order = _invoice_and_po(repository, request.invoice_id, request.po_id)
    invoice_id = invoice["invoice_id"] if invoice else request.invoice_id
    po_id = purchase_order["po_id"] if purchase_order else (request.po_id or (invoice.get("po_id") if invoice else None))
    discrepancies: list[Discrepancy] = []
    evidence: list[EvidenceReference] = []

    if request.invoice_id and not invoice:
        discrepancies.append(Discrepancy(category="missing_invoice", severity="high", description=f"Invoice {request.invoice_id} was not found."))
    if not po_id:
        discrepancies.append(Discrepancy(category="missing_purchase_order", severity="high", description="No purchase order is linked to the invoice.", evidence=[_evidence("invoice", invoice_id or "unknown", "po_reference", invoice.get("po_reference") if invoice else None)]))
    elif not purchase_order:
        discrepancies.append(Discrepancy(category="missing_purchase_order", severity="high", description=f"Purchase order {po_id} was not found.", evidence=[_evidence("invoice", invoice_id or "unknown", "po_id", po_id)]))

    vendor_match: bool | None = None
    amount_match: bool | None = None
    quantity_match: bool | None = None
    if invoice and purchase_order:
        vendor_match = invoice["vendor_id"] is not None and invoice["vendor_id"] == purchase_order["vendor_id"]
        amount_match = _decimal(invoice["total_amount"]) == _decimal(purchase_order["total_amount"])
        po_lines = repository.get_purchase_order_lines(purchase_order["po_id"])
        invoice_lines = repository.get_invoice_lines(invoice["invoice_id"])
        ordered_by_line = {line["po_line_id"]: _decimal(line["ordered_quantity"]) for line in po_lines}
        invoiced_total = sum((_decimal(line["invoiced_quantity"]) for line in invoice_lines), Decimal("0"))
        ordered_total = sum(ordered_by_line.values(), Decimal("0"))
        quantity_match = ordered_total == invoiced_total if ordered_by_line else False
        evidence.extend([
            _evidence("invoice", invoice["invoice_id"], "total_amount", invoice["total_amount"]),
            _evidence("purchase_order", purchase_order["po_id"], "total_amount", purchase_order["total_amount"]),
        ])
        if not vendor_match:
            discrepancies.append(Discrepancy(category="vendor_mismatch", severity="high", description="Invoice vendor does not match the purchase-order vendor.", evidence=[_evidence("invoice", invoice["invoice_id"], "vendor_id", invoice["vendor_id"]), _evidence("purchase_order", purchase_order["po_id"], "vendor_id", purchase_order["vendor_id"])]))
        if not amount_match:
            discrepancies.append(Discrepancy(category="amount_mismatch", severity="high", description=f"Invoice amount {invoice['total_amount']} differs from PO amount {purchase_order['total_amount']}.", evidence=evidence[-2:]))
        if not quantity_match:
            discrepancies.append(Discrepancy(category="quantity_mismatch", severity="medium", description=f"Invoiced quantity {invoiced_total} differs from ordered quantity {ordered_total}.", evidence=[_evidence("invoice", invoice["invoice_id"], "invoiced_quantity", invoiced_total), _evidence("purchase_order", purchase_order["po_id"], "ordered_quantity", ordered_total)]))

    return PurchaseOrderValidationResult(invoice_id=invoice_id, po_id=po_id, invoice_found=invoice is not None if request.invoice_id else True, po_found=purchase_order is not None, vendor_match=vendor_match, amount_match=amount_match, quantity_match=quantity_match, discrepancies=discrepancies, evidence=evidence)


def check_goods_receipts(repository: ProcurementRepository, request: GoodsReceiptInput) -> GoodsReceiptResult:
    invoice, purchase_order = _invoice_and_po(repository, request.invoice_id, request.po_id)
    po_id = purchase_order["po_id"] if purchase_order else (request.po_id or (invoice.get("po_id") if invoice else None))
    if not invoice and request.invoice_id:
        return GoodsReceiptResult(invoice_id=request.invoice_id, po_id=po_id, found=False, discrepancies=[Discrepancy(category="missing_invoice", severity="high", description=f"Invoice {request.invoice_id} was not found.")])
    if not po_id or not purchase_order:
        return GoodsReceiptResult(invoice_id=invoice["invoice_id"] if invoice else request.invoice_id, po_id=po_id, found=False, discrepancies=[Discrepancy(category="missing_purchase_order", severity="high", description="Goods receipts cannot be checked without a valid purchase order.")])

    invoice_lines = repository.get_invoice_lines(invoice["invoice_id"]) if invoice else []
    invoiced_by_line = defaultdict(lambda: Decimal("0"))
    for line in invoice_lines:
        if line["po_line_id"]:
            invoiced_by_line[line["po_line_id"]] += _decimal(line["invoiced_quantity"])
    lines: list[GoodsReceiptLineResult] = []
    discrepancies: list[Discrepancy] = []
    evidence: list[EvidenceReference] = []
    total_invoiced = Decimal("0")
    total_received = Decimal("0")
    for po_line in repository.get_purchase_order_lines(purchase_order["po_id"]):
        receipts = repository.get_goods_receipts(po_line["po_line_id"])
        received = sum((_decimal(row["received_quantity"]) for row in receipts if row["status"] != "CANCELLED"), Decimal("0"))
        invoiced = invoiced_by_line.get(po_line["po_line_id"], Decimal("0"))
        total_invoiced += invoiced
        total_received += received
        mismatch = received != invoiced
        line_evidence = [_evidence("purchase_order_line", po_line["po_line_id"], "ordered_quantity", po_line["ordered_quantity"])]
        line_evidence.extend(_evidence("goods_receipt", row["receipt_id"], "received_quantity", row["received_quantity"]) for row in receipts)
        if invoice:
            line_evidence.append(_evidence("invoice_line", next((row["invoice_line_id"] for row in invoice_lines if row["po_line_id"] == po_line["po_line_id"]), po_line["po_line_id"]), "invoiced_quantity", invoiced))
        evidence.extend(line_evidence)
        lines.append(GoodsReceiptLineResult(po_line_id=po_line["po_line_id"], invoiced_quantity=invoiced, received_quantity=received, discrepancy=mismatch, evidence=line_evidence))
        if mismatch:
            category = "incomplete_delivery" if received < invoiced else "received_quantity_exceeds_invoice"
            discrepancies.append(Discrepancy(category=category, severity="high" if received < invoiced else "medium", description=f"Received quantity {received} differs from invoiced quantity {invoiced} for PO line {po_line['po_line_id']}.", evidence=line_evidence))

    return GoodsReceiptResult(invoice_id=invoice["invoice_id"] if invoice else None, po_id=purchase_order["po_id"], found=True, total_invoiced_quantity=total_invoiced, total_received_quantity=total_received, incomplete_delivery=total_received < total_invoiced, quantity_discrepancy=total_received != total_invoiced, lines=lines, discrepancies=discrepancies, evidence=evidence)


def investigate_vendor(repository: ProcurementRepository, request: VendorInvestigationInput) -> VendorInvestigationResult:
    vendor_id = request.vendor_id
    invoice = repository.get_invoice(request.invoice_id) if request.invoice_id else None
    if not vendor_id and invoice:
        vendor_id = invoice["vendor_id"]
    if not vendor_id:
        return VendorInvestigationResult(found=False, inconsistencies=[Discrepancy(category="missing_vendor", severity="high", description="No vendor identifier is available for this investigation.")])
    vendor = repository.get_vendor(vendor_id)
    if not vendor:
        return VendorInvestigationResult(vendor_id=vendor_id, found=False, inconsistencies=[Discrepancy(category="missing_vendor", severity="high", description=f"Vendor {vendor_id} was not found.", evidence=[_evidence("vendor", vendor_id)])])
    transactions = repository.get_vendor_invoices(vendor_id)
    evidence = [_evidence("vendor", vendor_id, "status", vendor["status"])]
    inconsistencies: list[Discrepancy] = []
    if vendor["status"] in {"BLOCKED", "INACTIVE"}:
        inconsistencies.append(Discrepancy(category="vendor_status", severity="high", description=f"Vendor {vendor_id} has status {vendor['status']}.", evidence=evidence))
    return VendorInvestigationResult(vendor_id=vendor_id, found=True, vendor_name=vendor["vendor_name"], status=vendor["status"], transaction_count=len(transactions), transaction_ids=[row["invoice_id"] for row in transactions], inconsistencies=inconsistencies, evidence=evidence)


def detect_duplicate_invoice(repository: ProcurementRepository, request: DuplicateInvoiceInput) -> DuplicateInvoiceResult:
    invoice = repository.get_invoice(request.invoice_id)
    if not invoice:
        return DuplicateInvoiceResult(invoice_id=request.invoice_id, found=False, discrepancies=[Discrepancy(category="missing_invoice", severity="high", description=f"Invoice {request.invoice_id} was not found.")])
    matches = repository.find_invoice_number_matches(invoice["invoice_number"], exclude_invoice_id=invoice["invoice_id"])
    comparisons: list[DuplicateComparison] = []
    evidence: list[EvidenceReference] = []
    for match in matches:
        vendor_match = invoice["vendor_id"] is not None and invoice["vendor_id"] == match["vendor_id"]
        date_match = invoice["invoice_date"] == match["invoice_date"]
        amount_match = _decimal(invoice["total_amount"]) == _decimal(match["total_amount"])
        exact = vendor_match and date_match and amount_match
        comparison_evidence = [_evidence("invoice", invoice["invoice_id"], "invoice_number", invoice["invoice_number"]), _evidence("invoice", match["invoice_id"], "invoice_number", match["invoice_number"])]
        evidence.extend(comparison_evidence)
        comparisons.append(DuplicateComparison(invoice_id=match["invoice_id"], invoice_number_match=True, vendor_match=vendor_match, date_match=date_match, amount_match=amount_match, exact_match=exact, evidence=comparison_evidence))
    potential = bool(matches)
    exact = any(item.exact_match for item in comparisons)
    discrepancies: list[Discrepancy] = []
    if exact:
        discrepancies.append(Discrepancy(category="exact_duplicate", severity="high", description="A matching invoice number has the same vendor, date, and amount.", evidence=evidence))
    elif potential:
        discrepancies.append(Discrepancy(category="potential_duplicate", severity="medium", description="A matching invoice number exists, but one or more comparison fields differ; human review is required.", evidence=evidence))
    return DuplicateInvoiceResult(invoice_id=invoice["invoice_id"], found=True, matching_invoice_ids=[row["invoice_id"] for row in matches], exact_duplicate=exact, potential_duplicate=potential, comparisons=comparisons, discrepancies=discrepancies, evidence=evidence)


def lookup_payment_history(repository: ProcurementRepository, request: PaymentHistoryInput) -> PaymentHistoryResult:
    invoice = repository.get_invoice(request.invoice_id)
    if not invoice:
        return PaymentHistoryResult(invoice_id=request.invoice_id, found=False, discrepancies=[Discrepancy(category="missing_invoice", severity="high", description=f"Invoice {request.invoice_id} was not found.")])
    rows = repository.get_payments(request.invoice_id)
    records = [PaymentRecord(payment_id=row["payment_id"], payment_date=row["payment_date"], payment_amount=_decimal(row["payment_amount"]), payment_status=row["payment_status"], payment_reference=row["payment_reference"]) for row in rows]
    paid = [row for row in rows if row["payment_status"] == "PAID"]
    pending = [row for row in rows if row["payment_status"] == "PENDING"]
    outstanding = not paid and (invoice["status"] not in {"PAID", "APPROVED"} or bool(pending))
    repeated = len(paid) > 1
    evidence = [_evidence("invoice", invoice["invoice_id"], "status", invoice["status"])] + [_evidence("payment", row["payment_id"], "payment_status", row["payment_status"]) for row in rows]
    discrepancies: list[Discrepancy] = []
    if repeated:
        discrepancies.append(Discrepancy(category="repeated_payment", severity="high", description="More than one paid payment record exists for this invoice.", evidence=evidence))
    if paid:
        discrepancies.append(Discrepancy(category="previously_paid", severity="medium", description="The invoice has a paid payment record.", evidence=evidence))
    return PaymentHistoryResult(invoice_id=request.invoice_id, found=True, payment_records=records, previously_paid=bool(paid), outstanding=outstanding, repeated_payment_indicator=repeated, discrepancies=discrepancies, evidence=evidence)


def generate_resolution_report(request: ResolutionReportInput) -> ResolutionReportResult:
    findings = request.findings
    high = [finding for finding in findings if finding.severity == "high"]
    if not findings:
        recommendation = "No exception was identified from the supplied verified findings."
        confidence = "low" if request.missing_evidence else "high"
    elif high:
        recommendation = "Place the transaction on hold and obtain human review before any financial action."
        confidence = "medium" if request.missing_evidence else "high"
    else:
        recommendation = "Route the transaction for targeted procurement review; do not treat the finding as confirmed fraud."
        confidence = "low" if request.missing_evidence else "medium"
    summary = f"{len(findings)} verified or potential finding(s) were supplied for invoice {request.invoice_id}."
    return ResolutionReportResult(invoice_id=request.invoice_id, summary=summary, recommendation=recommendation, confidence=confidence, human_approval_required=bool(findings), discrepancies=findings, missing_evidence=request.missing_evidence)
