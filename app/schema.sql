PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS vendors (
    vendor_id TEXT PRIMARY KEY,
    vendor_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('ACTIVE', 'INACTIVE', 'BLOCKED')),
    tax_identifier TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS purchase_orders (
    po_id TEXT PRIMARY KEY,
    vendor_id TEXT NOT NULL REFERENCES vendors(vendor_id),
    po_date TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    total_amount TEXT NOT NULL CHECK (CAST(total_amount AS REAL) >= 0),
    status TEXT NOT NULL CHECK (status IN ('OPEN', 'CLOSED', 'CANCELLED')),
    scenario_label TEXT,
    expected_outcome TEXT
);

CREATE TABLE IF NOT EXISTS purchase_order_lines (
    po_line_id TEXT PRIMARY KEY,
    po_id TEXT NOT NULL REFERENCES purchase_orders(po_id) ON DELETE CASCADE,
    line_number INTEGER NOT NULL CHECK (line_number > 0),
    item_code TEXT NOT NULL,
    description TEXT NOT NULL,
    ordered_quantity TEXT NOT NULL CHECK (CAST(ordered_quantity AS REAL) > 0),
    unit_price TEXT NOT NULL CHECK (CAST(unit_price AS REAL) >= 0),
    line_amount TEXT NOT NULL CHECK (CAST(line_amount AS REAL) >= 0),
    UNIQUE(po_id, line_number)
);

CREATE TABLE IF NOT EXISTS invoices (
    invoice_id TEXT PRIMARY KEY,
    invoice_number TEXT NOT NULL,
    vendor_id TEXT REFERENCES vendors(vendor_id),
    vendor_reference TEXT NOT NULL,
    po_id TEXT REFERENCES purchase_orders(po_id),
    po_reference TEXT NOT NULL,
    invoice_date TEXT NOT NULL,
    currency TEXT NOT NULL CHECK (length(currency) = 3),
    total_amount TEXT NOT NULL CHECK (CAST(total_amount AS REAL) >= 0),
    status TEXT NOT NULL CHECK (status IN ('SUBMITTED', 'APPROVED', 'PAID', 'ON_HOLD')),
    scenario_label TEXT NOT NULL,
    expected_outcome TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS invoice_lines (
    invoice_line_id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL REFERENCES invoices(invoice_id) ON DELETE CASCADE,
    po_line_id TEXT REFERENCES purchase_order_lines(po_line_id),
    item_code TEXT NOT NULL,
    invoiced_quantity TEXT NOT NULL CHECK (CAST(invoiced_quantity AS REAL) > 0),
    unit_price TEXT NOT NULL CHECK (CAST(unit_price AS REAL) >= 0),
    line_amount TEXT NOT NULL CHECK (CAST(line_amount AS REAL) >= 0)
);

CREATE TABLE IF NOT EXISTS goods_receipts (
    receipt_id TEXT PRIMARY KEY,
    po_id TEXT NOT NULL REFERENCES purchase_orders(po_id) ON DELETE CASCADE,
    po_line_id TEXT NOT NULL REFERENCES purchase_order_lines(po_line_id) ON DELETE CASCADE,
    receipt_date TEXT NOT NULL,
    received_quantity TEXT NOT NULL CHECK (CAST(received_quantity AS REAL) > 0),
    status TEXT NOT NULL CHECK (status IN ('RECEIVED', 'PARTIAL', 'CANCELLED'))
);

CREATE TABLE IF NOT EXISTS payments (
    payment_id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL REFERENCES invoices(invoice_id) ON DELETE CASCADE,
    payment_date TEXT NOT NULL,
    payment_amount TEXT NOT NULL CHECK (CAST(payment_amount AS REAL) >= 0),
    payment_status TEXT NOT NULL CHECK (payment_status IN ('PAID', 'PENDING', 'REVERSED')),
    payment_reference TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS investigations (
    investigation_id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL REFERENCES invoices(invoice_id),
    request_text TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT,
    recommendation TEXT,
    confidence TEXT,
    llm_call_count INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER,
    output_tokens INTEGER,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS investigation_findings (
    finding_id TEXT PRIMARY KEY,
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    category TEXT NOT NULL,
    severity TEXT NOT NULL,
    description TEXT NOT NULL,
    certainty TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS evidence_references (
    evidence_id TEXT PRIMARY KEY,
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    record_type TEXT NOT NULL,
    record_id TEXT NOT NULL,
    field_name TEXT,
    evidence_summary TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    event_id TEXT PRIMARY KEY,
    investigation_id TEXT REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    tool_name TEXT,
    input_summary TEXT,
    output_summary TEXT,
    success INTEGER NOT NULL CHECK (success IN (0, 1)),
    error_message TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approval_requests (
    approval_id TEXT PRIMARY KEY,
    investigation_id TEXT NOT NULL UNIQUE REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED')),
    requested_action TEXT NOT NULL,
    rationale TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    decided_at TEXT,
    decided_by TEXT,
    decision_note TEXT
);

CREATE TABLE IF NOT EXISTS resolution_records (
    resolution_id TEXT PRIMARY KEY,
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id) ON DELETE CASCADE,
    approval_id TEXT NOT NULL UNIQUE REFERENCES approval_requests(approval_id) ON DELETE CASCADE,
    resolution_type TEXT NOT NULL,
    action_type TEXT NOT NULL DEFAULT 'CREATE_EXCEPTION_CASE',
    target_record_id TEXT,
    status TEXT NOT NULL CHECK (status IN ('PROPOSED', 'APPROVED', 'REJECTED')),
    action_description TEXT NOT NULL,
    created_at TEXT NOT NULL,
    decided_at TEXT
);

CREATE TABLE IF NOT EXISTS execution_requests (
    execution_id TEXT PRIMARY KEY,
    resolution_id TEXT NOT NULL REFERENCES resolution_records(resolution_id),
    approval_id TEXT NOT NULL REFERENCES approval_requests(approval_id),
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id),
    action_type TEXT NOT NULL CHECK (action_type IN ('PLACE_INVOICE_ON_HOLD', 'CREATE_EXCEPTION_CASE', 'ADD_REVIEW_NOTE', 'REQUEST_VENDOR_REVIEW')),
    target_record_id TEXT NOT NULL,
    connector_name TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('DRY_RUN', 'LIVE')),
    status TEXT NOT NULL CHECK (status IN ('PREVIEWED', 'READY', 'EXECUTING', 'SUCCEEDED', 'FAILED_RETRYABLE', 'FAILED_FINAL', 'VERIFYING', 'COMPLETED', 'VERIFICATION_FAILED', 'BLOCKED')),
    idempotency_key TEXT NOT NULL UNIQUE,
    requested_by TEXT NOT NULL,
    request_payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    error_code TEXT,
    error_message TEXT
);

CREATE TABLE IF NOT EXISTS execution_attempts (
    attempt_id TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL REFERENCES execution_requests(execution_id) ON DELETE CASCADE,
    attempt_number INTEGER NOT NULL CHECK (attempt_number > 0),
    connector_name TEXT NOT NULL,
    operation TEXT NOT NULL,
    request_payload TEXT NOT NULL,
    response_payload TEXT,
    external_reference TEXT,
    success INTEGER NOT NULL CHECK (success IN (0, 1)),
    retryable INTEGER NOT NULL CHECK (retryable IN (0, 1)),
    error_code TEXT,
    error_message TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    UNIQUE(execution_id, attempt_number)
);

CREATE TABLE IF NOT EXISTS execution_verifications (
    verification_id TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL REFERENCES execution_requests(execution_id) ON DELETE CASCADE,
    record_type TEXT NOT NULL,
    record_id TEXT NOT NULL,
    expected_state TEXT NOT NULL,
    observed_state TEXT NOT NULL,
    verified INTEGER NOT NULL CHECK (verified IN (0, 1)),
    verification_message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS synthetic_erp_operations (
    operation_id TEXT PRIMARY KEY,
    execution_id TEXT NOT NULL REFERENCES execution_requests(execution_id),
    idempotency_key TEXT NOT NULL UNIQUE,
    action_type TEXT NOT NULL CHECK (action_type IN ('PLACE_INVOICE_ON_HOLD', 'CREATE_EXCEPTION_CASE', 'ADD_REVIEW_NOTE', 'REQUEST_VENDOR_REVIEW')),
    target_record_id TEXT NOT NULL,
    external_reference TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('SUCCEEDED', 'FAILED')),
    request_payload TEXT NOT NULL,
    response_payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS synthetic_erp_invoice_controls (
    invoice_id TEXT PRIMARY KEY,
    hold_status TEXT NOT NULL CHECK (hold_status IN ('ON_HOLD', 'RELEASED')),
    hold_reason TEXT,
    source_operation_id TEXT NOT NULL REFERENCES synthetic_erp_operations(operation_id),
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS synthetic_erp_exception_cases (
    case_id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('OPEN', 'CLOSED')),
    description TEXT NOT NULL,
    source_operation_id TEXT NOT NULL REFERENCES synthetic_erp_operations(operation_id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS synthetic_erp_review_notes (
    note_id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL,
    note_text TEXT NOT NULL,
    created_by TEXT NOT NULL,
    source_operation_id TEXT NOT NULL REFERENCES synthetic_erp_operations(operation_id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS synthetic_erp_vendor_reviews (
    review_id TEXT PRIMARY KEY,
    invoice_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('REQUESTED', 'COMPLETED', 'CANCELLED')),
    requested_by TEXT NOT NULL,
    source_operation_id TEXT NOT NULL REFERENCES synthetic_erp_operations(operation_id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS execution_plans (
    plan_id TEXT PRIMARY KEY,
    investigation_id TEXT NOT NULL REFERENCES investigations(investigation_id),
    approval_id TEXT NOT NULL REFERENCES approval_requests(approval_id),
    resolution_id TEXT NOT NULL REFERENCES resolution_records(resolution_id),
    action_type TEXT NOT NULL CHECK (action_type IN ('PLACE_INVOICE_ON_HOLD', 'CREATE_EXCEPTION_CASE', 'ADD_REVIEW_NOTE', 'REQUEST_VENDOR_REVIEW')),
    target_record_id TEXT NOT NULL,
    connector_name TEXT NOT NULL,
    payload TEXT NOT NULL,
    rationale TEXT NOT NULL,
    evidence_references TEXT NOT NULL,
    confidence TEXT NOT NULL CHECK (confidence IN ('low', 'medium', 'high')),
    risk_level TEXT NOT NULL CHECK (risk_level IN ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')),
    requires_human_review INTEGER NOT NULL CHECK (requires_human_review IN (0, 1)),
    missing_information TEXT NOT NULL,
    planner_model TEXT NOT NULL,
    planner_call_id TEXT,
    plan_version INTEGER NOT NULL,
    validation_status TEXT NOT NULL CHECK (validation_status IN ('PENDING', 'VALID', 'INVALID', 'BLOCKED')),
    validation_code TEXT,
    validation_message TEXT,
    created_at TEXT NOT NULL,
    superseded_at TEXT
);

CREATE TABLE IF NOT EXISTS execution_review_requests (
    review_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL UNIQUE REFERENCES execution_plans(plan_id),
    execution_id TEXT REFERENCES execution_requests(execution_id),
    status TEXT NOT NULL CHECK (status IN ('QUEUED', 'CLAIMED', 'DEFERRED', 'APPROVED', 'REJECTED', 'EXPIRED', 'CANCELLED')),
    priority TEXT NOT NULL CHECK (priority IN ('LOW', 'NORMAL', 'HIGH', 'URGENT')),
    queue_name TEXT NOT NULL,
    assigned_to TEXT,
    reviewer_note TEXT,
    requested_at TEXT NOT NULL,
    claimed_at TEXT,
    decided_at TEXT,
    decided_by TEXT,
    due_at TEXT
);

CREATE TABLE IF NOT EXISTS execution_review_events (
    event_id TEXT PRIMARY KEY,
    review_id TEXT NOT NULL REFERENCES execution_review_requests(review_id) ON DELETE CASCADE,
    event_type TEXT NOT NULL,
    actor_id TEXT,
    note TEXT,
    previous_status TEXT,
    new_status TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_invoices_number ON invoices(invoice_number);
CREATE INDEX IF NOT EXISTS idx_invoices_vendor ON invoices(vendor_id);
CREATE INDEX IF NOT EXISTS idx_invoices_po ON invoices(po_id);
CREATE INDEX IF NOT EXISTS idx_goods_receipts_po_line ON goods_receipts(po_line_id);
CREATE INDEX IF NOT EXISTS idx_payments_invoice ON payments(invoice_id);
CREATE INDEX IF NOT EXISTS idx_approval_status ON approval_requests(status);
CREATE INDEX IF NOT EXISTS idx_resolution_investigation ON resolution_records(investigation_id);
CREATE INDEX IF NOT EXISTS idx_execution_status ON execution_requests(status);
CREATE INDEX IF NOT EXISTS idx_execution_investigation ON execution_requests(investigation_id);
CREATE INDEX IF NOT EXISTS idx_execution_attempts_execution ON execution_attempts(execution_id);
CREATE INDEX IF NOT EXISTS idx_synthetic_operations_execution ON synthetic_erp_operations(execution_id);
CREATE INDEX IF NOT EXISTS idx_synthetic_operations_target ON synthetic_erp_operations(target_record_id);
CREATE INDEX IF NOT EXISTS idx_execution_plans_investigation ON execution_plans(investigation_id);
CREATE INDEX IF NOT EXISTS idx_execution_plans_validation ON execution_plans(validation_status);
CREATE INDEX IF NOT EXISTS idx_execution_review_status ON execution_review_requests(status);
CREATE INDEX IF NOT EXISTS idx_execution_review_queue ON execution_review_requests(queue_name, status);
