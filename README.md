# VERITY

**Autonomous AI Agent for Procurement Exception Investigation and Resolution**

VERITY is an AI-powered procurement investigation agent that autonomously investigates invoice exceptions by selecting and executing tools, gathering supporting evidence, and generating resolution recommendations.

It combines LLM-driven reasoning with deterministic Python-based validation, human approval workflows, structured execution planning, and a policy-gated synthetic ERP connector.

VERITY is designed as a local prototype using reproducible synthetic procurement data. It demonstrates an agentic workflow and is not a production SAP integration.

## Key Features

- **Autonomous investigation:** Uses an LLM-powered tool-calling loop to determine which procurement checks are needed.
- **Procurement validation:** Examines purchase orders, goods receipts, vendor records, duplicate invoices, and payment history.
- **Evidence-based reasoning:** Generates findings and recommendations supported by structured evidence references.
- **Human-in-the-loop approval:** Requires reviewer decisions before proposed resolutions proceed.
- **Execution planning:** Creates structured execution plans based on investigation findings and approved resolutions.
- **Execution review queue:** Supports claiming, approving, rejecting, and deferring proposed execution plans.
- **Policy enforcement:** Validates permitted actions, approval linkage, targets, and execution constraints.
- **Synthetic ERP connector:** Demonstrates controlled execution against dedicated synthetic ERP tables.
- **Audit trails:** Records investigation activity, tool calls, approval decisions, and execution-review transitions.
- **Interactive dashboard:** Provides investigation, history, human-review, and execution-queue interfaces.

## Technology Stack

| Component | Technology |
|---|---|
| Programming Language | Python |
| LLM Provider | Groq API |
| LLM Model | GPT-OSS 120B |
| Agent Architecture | Custom tool-calling orchestration |
| Backend | FastAPI |
| Frontend | Streamlit |
| Database | SQLite |
| Data Processing | Pandas |
| Validation | Pydantic |
| Testing | Pytest |
| Version Control | Git and GitHub |

## Architecture

```text
                 ┌─────────────────────────┐
                 │     Streamlit UI        │
                 │ Dashboard and Reviews   │
                 └────────────┬────────────┘
                              │
                 ┌────────────▼────────────┐
                 │      FastAPI Backend    │
                 └────────────┬────────────┘
                              │
                 ┌────────────▼────────────┐
                 │  Procurement Agent      │
                 │  LLM Tool-Calling Loop  │
                 └────────────┬────────────┘
                              │
                 ┌────────────▼────────────┐
                 │  Procurement Toolset    │
                 │  PO / GR / Vendor /     │
                 │  Duplicate / Payments   │
                 └────────────┬────────────┘
                              │
                 ┌────────────▼────────────┐
                 │  SQLite Data Layer      │
                 │  Evidence and Audit     │
                 └─────────────────────────┘

       Investigation → Human Approval → Execution Planning
                    → Execution Review Queue
                    → Policy Validation
                    → Synthetic ERP Connector
```

The LLM dynamically selects tools based on the investigation context. Deterministic Python logic handles database queries, record matching, monetary comparisons, and policy validation.

The agent operates within a bounded tool-calling loop to prevent uncontrolled execution.

## Demo & Execution Walkthrough

The following screenshots demonstrate VERITY's investigation workflow, agent tool execution, evidence generation, API architecture, and controlled synthetic ERP execution.

### 1. Investigation Dashboard

Overview of procurement invoices, detected exceptions, completed investigations, and pending reviews.

![VERITY Dashboard](./screenshots/dashboard.png)

### 2. Autonomous Agent Tool Execution

The agent dynamically selects and executes procurement tools, validating invoice details and gathering supporting evidence.

![Agent Tool Execution Trace](./screenshots/tool-execution.png)

### 3. Investigation Findings & Evidence

Example investigation identifying an incomplete goods receipt discrepancy between invoiced and received quantities.

![Investigation Findings](./screenshots/findings.png)

### 4. Backend API Documentation

FastAPI endpoints supporting investigation creation, retrieval, and human approval workflows.

![Investigation API](./screenshots/api-investigation.png)

Execution planning and human-controlled execution review endpoints.

![Execution API](./screenshots/api-execution.png)

### 5. Synthetic ERP Execution Preview

An approved execution-review request produces a successful dry-run preview through the synthetic ERP connector.

![Execution Preview](./screenshots/execution-preview.png)

## Procurement Investigation Tools

VERITY provides the following tools:

| Tool | Purpose |
|---|---|
| `validate_purchase_order` | Checks invoice details against purchase orders |
| `check_goods_receipts` | Compares invoiced quantities with received quantities |
| `investigate_vendor` | Retrieves and evaluates vendor information |
| `detect_duplicate_invoice` | Identifies potential duplicate invoices |
| `lookup_payment_history` | Checks payment records |
| `generate_resolution_report` | Produces structured findings and recommendations |

Each tool uses validated inputs and structured outputs. Financial calculations and record comparisons are handled in Python using `Decimal`, rather than relying on LLM-generated arithmetic.

## Investigation and Resolution Workflow

1. **Invoice selection:** A user selects an invoice and provides an investigation request.
2. **Autonomous investigation:** The agent evaluates the context and dynamically selects relevant procurement tools.
3. **Evidence collection:** Tool results are recorded with supporting references.
4. **Resolution recommendation:** The agent generates a structured report containing findings, severity, confidence, and recommended action.
5. **Human approval:** A reviewer approves or rejects the proposed resolution.
6. **Execution planning:** The planner creates a structured plan using the approved investigation evidence.
7. **Execution review:** The plan enters a separate review queue, where a reviewer must claim and decide on it.
8. **Policy validation and execution:** Approved plans pass through deterministic policy checks before reaching the synthetic ERP connector.
9. **Verification and audit:** Execution outcomes and workflow transitions are recorded.

## Human-in-the-Loop Controls

VERITY separates investigation approval from execution approval.

- Investigation findings create pending approval requests.
- Reviewers explicitly approve or reject proposed resolutions.
- Execution plans undergo separate review.
- Reviewers must claim execution-review items before making decisions.
- Policy checks are repeated before connector execution.
- Idempotency controls help prevent duplicate synthetic operations.

The agent cannot approve its own recommendations or independently bypass the execution-review workflow.

## Synthetic ERP Execution

The project includes a local `synthetic_erp` connector that demonstrates controlled execution without integrating with an actual ERP system.

It supports four allowlisted actions:

- `PLACE_INVOICE_ON_HOLD`
- `CREATE_EXCEPTION_CASE`
- `ADD_REVIEW_NOTE`
- `REQUEST_VENDOR_REVIEW`

The connector writes only to dedicated synthetic ERP tables. Original procurement records, payment records, and source invoice data are not modified by the connector.

Execution defaults:

```env
VERITY_EXECUTION_MODE=DRY_RUN
VERITY_LIVE_EXECUTION_ENABLED=false
VERITY_EXECUTION_CONNECTOR=synthetic_erp
VERITY_AUTONOMOUS_EXECUTION_ENABLED=false
VERITY_EXECUTION_REVIEW_REQUIRED=true
```

Dry-run mode is the default. It allows the execution workflow to be previewed without making synthetic ERP changes.

The project does not connect to SAP, external financial systems, or real payment infrastructure.

## Project Structure

```text
VERITY/
│
├── app/
│   ├── agent/          # Agent orchestration and tool-calling harness
│   ├── api/            # FastAPI backend and endpoints
│   ├── data/           # Database and repository layer
│   ├── execution/      # Execution planning, policies and connector
│   ├── llm/            # LLM provider abstraction and Groq adapter
│   ├── tools/          # Procurement investigation tools
│   └── web/            # Streamlit frontend
│
├── data/               # Local database and generated datasets
├── scripts/            # Initialization and utility scripts
├── tests/              # Automated test suite
│
├── .env.example        # Environment variable template
├── .gitignore
├── pyproject.toml
├── requirements.txt
└── README.md
```

## Requirements

- Python 3.10 or later
- pip
- Groq API key for live LLM-powered investigations

A Groq API key is not required to run the automated test suite.

## Setup

Clone the repository:

```bash
git clone https://github.com/udaisaikiran01/Verity.git
cd Verity
```

Create a virtual environment:

**Windows PowerShell**

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

**Linux/macOS**

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Create your local environment file:

**Windows PowerShell**

```powershell
Copy-Item .env.example .env
```

**Linux/macOS**

```bash
cp .env.example .env
```

Configure your Groq credentials in `.env`:

```env
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-120b
VERITY_LLM_MAX_ITERATIONS=7
```

Keep your API key private. Never commit `.env` to GitHub.

## Initialize the Database

Generate the synthetic procurement dataset and initialize the SQLite database:

```bash
python scripts/initialize_phase1.py --seed 20261206 --db data/verity.db --csv-dir data/generated
```

This command generates reproducible synthetic data, initializes the database, seeds procurement records, and performs foreign-key integrity validation.

Generated datasets and local database files are excluded from Git.

## Run the Application

Start the FastAPI backend:

```bash
uvicorn app.api.main:app --reload
```

The backend runs at:

`http://127.0.0.1:8000`

Interactive API documentation:

`http://127.0.0.1:8000/docs`

Open a second terminal, activate the virtual environment, and start the Streamlit frontend:

```bash
streamlit run app/web/streamlit_app.py
```

The frontend runs at:

`http://localhost:8501`

The FastAPI backend must remain running while using the Streamlit application.

## Run Tests

Execute the complete automated test suite:

```bash
pytest -q
```

The tests use isolated temporary databases and scripted or fake LLM providers where appropriate. They do not require live Groq API calls.

## API Endpoints

The FastAPI backend exposes endpoints for:

**Investigation**
- `GET /health`
- `GET /dashboard`
- `GET /invoices`
- `POST /investigations`
- `GET /investigations`
- `GET /investigations/{investigation_id}`

**Human Approval**
- `GET /approvals`
- `GET /approvals/{approval_id}`
- `POST /approvals/{approval_id}/decision`

**Execution Planning and Review**
- `POST /investigations/{investigation_id}/execution-plan`
- `GET /execution-plans/{plan_id}`
- `GET /execution-review-queue`
- `GET /execution-review-queue/{review_id}`
- `POST /execution-review-queue/{review_id}/claim`
- `POST /execution-review-queue/{review_id}/approve`
- `POST /execution-review-queue/{review_id}/reject`
- `POST /execution-review-queue/{review_id}/defer`

## Current Limitations

- Procurement records are synthetic and intended for development and demonstration.
- No real SAP or external ERP integration is implemented.
- The synthetic ERP connector does not execute real financial transactions.
- Autonomous consequential execution is disabled by default.
- Reviewer identity is currently self-reported; production-grade authentication and role-based access control are not implemented.
- SQLite is used for local persistence rather than a production database.
- The Streamlit frontend depends on the FastAPI backend being available.

## Project Status

**Phase 7C completed:** Agent orchestration, procurement investigation, human approval, execution planning, policy validation, execution review, and synthetic ERP dry-run workflows have been implemented and locally tested.

VERITY demonstrates how an AI agent can investigate procurement exceptions, gather evidence, recommend resolutions, and prepare controlled actions while retaining human oversight.

---

**Disclaimer:** VERITY is an educational portfolio project and proof of concept. It is not intended for production financial operations or use with real procurement systems.