# User Guide: Master-Schema-Driven Financial Reconciliation System

Welcome to the **Financial Reconciliation System**! This system is designed specifically for **accounting and audit professionals** to automate the tedious process of "ticking and tying" transaction sheets from multiple institutions against a single Master Ledger—all while maintaining full compliance, mathematical accuracy, and an audit-ready trace.

---

## 🚀 How to Use the System (Step-by-Step)

Using the system is extremely simple and requires no programming or template configuration.

### Step 1: Prepare Your Folders
The system uses a clean, structured directory layout.
1. Put your **Master Ledger** (only **ONE** file) in the directory:
   ```text
   financial_reconciliation/data/master/
   ```
   *Supported formats: Excel (`.xlsx`, `.xls`), CSV (`.csv`), PDF (`.pdf`), Word (`.docx`)*

2. Put all your **Source Sheets & Ledgers** (from private/public companies, educational institutions, advisory/audit firms, payroll logs, billing portals, or standard bank statements) in the directory:
   ```text
   financial_reconciliation/data/raw/
   ```
   *You can drop files directly here or organize them inside subfolders (e.g., `data/raw/audits/`, `data/raw/statements/`, etc.). The system will scan them recursively.*

---

### Step 2: Run the Reconciliation Pipeline
Open your terminal (PowerShell or Command Prompt) and run the following command in the `financial_reconciliation` folder:

```bash
python run.py
```

*   **Non-Interactive Mode:** By default, if you press **Enter** when asked for custom section headers, the system will auto-scan the entire file structure automatically.
*   **Fail-Fast & Auto-Install Startup:** The system immediately validates that your environment has the required third-party packages installed. If any are missing, it will automatically install the Python 3.12 compatible versions from `requirements.txt` using pip before launching the pipeline.
*   **Ledger Singularity Assert:** The pipeline asserts that exactly **one** master ledger exists. If you accidentally put multiple files (or zero) in `data/master/`, it will exit safely to prevent corrupt runs.

---

### Step 3: Review Your Audit-Ready Report
Once the run completes, go to:
```text
financial_reconciliation/data/reports/
```
You will find a beautifully styled, timestamped Excel file (e.g., `reconciliation_2026-05-17_201500.xlsx`).

Open the report to review the following sheets:
1.  **Summary:** CFO-ready Executive Dashboard showing reconciliation progress, match rates by tier, duplicate counts, and outstanding balances.
2.  **Master Ledger:** Your complete master ledger decorated with clear cleared statuses (`Cleared - Exact Match`, `Cleared - Minor Variance`, `Cleared - Timing/Value Variance`, or `Outstanding`), clearing sources, and audit timestamps.
3.  **Source Sheets:** Dedicated sheets for each individual source ledger. The sheet names are derived dynamically from the uploaded filenames (e.g., `Source_Ledger.csv` generates a `Source_Ledger` tab), showing exactly how each row was mapped, cleaned, and reconciled.
4.  **Duplicates:** A dedicated sheet logging both same-file and cross-source duplicates (`Duplicate - Already Cleared`) with clearing details.
5.  **Exceptions:** A list of any rows that failed normalization with exact reasons, ensuring no data is silently dropped.

---

## 🧠 The Human-Centric Naming Map (For Accountants)

To make the system feel natural to accounting professionals, we map complex technical processes to standard accounting terms:

| Technical Process Term | Accountant Friendly Name | Why |
| :--- | :--- | :--- |
| **Master Account Inference** | **Master Schema Learning** | The system automatically learns what your columns mean (Date, Amount, Description) from your master ledger file instead of forcing you to use rigid templates. |
| **Account Mapping** | **Intelligent Column Mapping** | Columns in source ledgers and statements are automatically matched to the master columns using fuzzy name similarity and content data-sniffing. |
| **Reconciliation Flags** | **Cleared Status & Variances** | Instead of simple True/False matches, transactions are matched in Tiers (`Cleared - Exact Match`, `Cleared - Minor Variance`, `Cleared - Timing/Value Variance`) to support professional judgment. |
| **Consolidated Output** | **Consolidated Audit Trail** | Combines raw statements into a single trace file while maintaining a direct link back to their original row numbers, file names, and mapping methods. |
| **Per-Institution Report** | **Source Breakdown Sheets** | Dedicates an individual Excel sheet to each raw file processed so you can inspect their transaction sets separately. |
| **Balance Sheet Check** | **Balance Sheet Integrity Verification** | Audits transaction subtotals and verifies that the clearing entries exactly account for any rolling balance changes. |
| **Missing Values** | **Visually Distinct Markers (`"—"`)** | Rather than displaying empty cells as blanks or misleading `0` values, unpopulated cells are populated with an em-dash (`"—"`) for absolute clarity. |
| **Unmatched Labels** | **Manual Review Queue** | Unreconciled entries (`Outstanding`) and parsing failures (`Exceptions`) are cleanly set aside for human manual review. |

---

## ✅ Requirement Compliance: How the System Aligns

Here is how our transaction-level sequential reconciliation pipeline strictly satisfies and supports critical accounting and compliance requirements:

### 1. Auto-detect Chart of Accounts / Master Schema (No Template)
*   **Implementation:** The system does not use a fixed or hardcoded schema. It dynamically scans the first 20 rows of your master file using [`schema_mapper.py`](file:///c:/Users/PC/Desktop/Financial%20Reconciliation%20System/financial_reconciliation/src/schema_mapper.py), infers which columns represent dates, descriptions, references, and amounts, and establishes the "truth schema" on-the-fly.

### 2. Multi-Format Ingestion (CSV, Excel, PDF, Word)
*   **Implementation:** Our extraction module [`extractor.py`](file:///c:/Users/PC/Desktop/Financial%20Reconciliation%20System/financial_reconciliation/src/extractor.py) parses `.xlsx`, `.xls`, `.csv`, `.docx`, and `.pdf` files. Any narrative preamble paragraphs, decorative lines, or page numbers are skipped, extracting only clean, tabular records.

### 3. Fuzzy Matching (Threshold ≥ 0.75)
*   **Implementation:** We utilize the `rapidfuzz` library's `token_sort_ratio` with an accounting threshold of `80%` (`0.80`) in [`heading_matcher.py`](file:///c:/Users/PC/Desktop/Financial%20Reconciliation%20System/financial_reconciliation/src/heading_matcher.py) and [`reconciler.py`](file:///c:/Users/PC/Desktop/Financial%20Reconciliation%20System/financial_reconciliation/src/reconciler.py) to resolve slight column name and description variances (e.g. "Cash & Equivalents" → "Cash And Cash Equivalents").

### 4. Distinguishable Missing Markers
*   **Implementation:** Rather than using empty blanks or confusing zero (`0`) values—which could indicate a $0 transaction—our report writer [`reporter.py`](file:///c:/Users/PC/Desktop/Financial%20Reconciliation%20System/financial_reconciliation/src/reporter.py) populates unmapped or missing fields with a highly visible em-dash (`"—"`), making audit reviews straightforward.

### 5. Progressive Sequential Reconciliation
*   **Implementation:** Transactions are reconciled sequentially (one statement at a time). As matching items are identified, they are marked as cleared. Subsequent files reconcile only against the remaining outstanding items. This prevents double-clearing and accurately flags cross-source duplicates.

### 6. Duplicates & Outstanding Integrity
*   **Implementation:** 
    *   **Same-File Duplicates** are pre-flagged and excluded from matching.
    *   **Cross-Source Duplicates** (`Duplicate - Already Cleared`) are captured when an unmatched source transaction matches a master item that was *already cleared* by a previous file.
    *   **Summary Sheet:** Duplicates are reported under their own separate dashboard row, leaving the `Outstanding` count limited to truly unmatched transactions.

### 7. Graceful Error Handling
*   **Implementation:** All extraction and normalization procedures are wrapped in robust `try-except` blocks. Any corrupted rows or irregular formats are captured and routed to the `Exceptions` sheet with exact failure reasons, allowing the pipeline to finish cleanly without crashing.

---

## 🏛️ Universal, Source-Agnostic Versatility

A common limitation in automated reconciliation tools is an assumption that the source data only comes from standard bank statements. **This system is completely source-agnostic and institutional-flexible.** 

Because the pipeline is built around a pure **Master-Ledger-First** mathematical architecture, it does not assume bank schemas. Instead, it extracts the core variables of any financial transaction (**Date**, **Description/Reference**, and **Amount**) from *any* uploaded ledger or data export.

This enables you to reconcile datasets across a diverse range of organizations and environments, including:
*   **Advisory & Audit Teams:** Reconcile audited trial balances, general ledger extracts, transaction samplings, or period-end adjustments against client ledgers.
*   **Educational & Government Entities:** Reconcile tuition account ledgers, grant funding disbursements, department-level expense trackers, or fund allocation lists.
*   **Private & Public Corporations:** Reconcile vendor billing statements, ERP extracts, expense logs, or payroll exports.
*   **Payment & Billing Gateways:** Reconcile external billing records or merchant accounts against your internal accounting database.

### 🏷️ Dynamic Tab Naming (No Rigid Scenarios)
The output sheets generated in your Excel report are named **directly after the filenames you upload**. If you place `Audit_Ledger_Export.xlsx` and `Grant_Allocation_Report.pdf` into your `data/raw/` folder, the system will dynamically generate tabs named **`Audit_Ledger_Export`** and **`Grant_Allocation_Report`**, ensuring a clean, customized presentation that is specific to your active audit task.

