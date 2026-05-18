# Universal Financial Reconciliation System

A source-agnostic, master-schema-driven financial reconciliation tool designed for matching financial statements and transaction lists from **any institution** (including private firms, public enterprises, professional services and advisory exports, billing portals, or standard institutional statements). 

The system dynamically auto-learns the required schema from your master ledger and sequentially maps your source files to it, generating a fully traceable, audit-ready consolidated Excel report.

## Requirements

**CRITICAL:** This system requires Python 3.7+ and has a strict dependency on several third-party packages for robust data processing, fuzzy matching, and file extraction. **It cannot run using only the Python Standard Library.**

Required external dependencies:

```text
pandas          - Data manipulation and analysis
openpyxl        - Excel file reading and writing
pdfplumber      - PDF table extraction
rapidfuzz       - String fuzzy matching for column mapping
pyyaml          - YAML configuration file parsing
xlrd            - Legacy Excel file support
python-docx     - Word document (.docx) support
```

### 1. Install Dependencies

The system will automatically verify, check, and install any missing required dependencies from `requirements.txt` at startup when you run `python run.py`. 

If you prefer to install them manually, run:

```bash
pip install -r requirements.txt
```

### 2. Add Your Master Ledger

Place **ONE** master/reference statement in:
```text
data/master/
```

The system will use this file to learn your required column structure (e.g., Date, Description, Amount, etc.).

### 3. Add Your Source Files

Place your source statement files in:
```text
data/raw/
```

Supported formats: `.xlsx`, `.xls`, `.csv`, `.pdf`, `.docx`

### 4. Run the System

```bash
python run.py
```

The system will:
- Load the master ledger and learn its structure.
- Extract data from all source files in `data/raw/`.
- Intelligently map source columns to the master schema.
- Reconcile source transactions against outstanding master items.
- Generate an Excel report in `data/reports/`.

## Master-Driven Workflow

Unlike older heading-driven approaches where you had to manually type headers, this system uses your Master Ledger as the template. It automatically understands what a Date looks like, what an Amount looks like, and what a Description looks like.

Source files are reformatted to match the master template, and a full audit trail is recorded for every value mapped.

## Three-Tier Matching Strategy

Transactions are matched against the Master Ledger using the following tiers:

### Tier 1: Exact Match
- Date, Amount, Reference all match exactly.
- Match Status: `Cleared - Exact Match`

### Tier 2: Minor Variance
- Amount exact, Date ±2 days, Description very similar.
- Match Status: `Cleared - Minor Variance`

### Tier 3: Timing/Value Variance
- Amount within value tolerance, Date ±2 days.
- Match Status: `Cleared - Timing/Value Variance`

If an item in the master ledger is not found in any source statement, it remains `Outstanding`.

## Configuration Files

### `configs/settings.yaml`

Global reconciliation tolerances:

```yaml
tolerances:
  date_tolerance_days: 2          # Allow 2-day variance
  amount_tolerance_pct: 0.01      # Allow 1% variance
  description_threshold: 80        # Descriptions must be 80% similar
```

## Core Module Architecture

The system consists of specialized modules in the `src/` directory:

### **src/extractor.py**
Multi-format file extraction engine. Supports:
- Excel files (.xlsx, .xls) with auto-header detection
- CSV files with delimiter auto-detection
- PDF files with grid table and borderless text parsing
- Word documents (.docx) with table extraction

Intelligently classifies extracted pages by statement type (Financial Position, Operations, Changes in Net Assets, Cash Flows) and applies fuzzy matching to map source columns to master schema.

### **src/cleaner.py**
Data cleaning and standardization module. Handles:
- Whitespace trimming and normalization
- Empty row/column removal
- Data type conversion
- Duplicate detection and removal
- Invalid data handling

### **src/normalizer.py**
Schema normalization and transformation. Converts:
- Raw extracted data to canonical transaction format
- Multi-row statement headers to flat schema
- Various date and amount formats to standardized forms
- Statement summaries to transaction lists

Implements `CanonicalTransaction` and `CanonicalSummary` models for consistent data representation.

### **src/reconciler.py**
Master-driven sequential reconciliation engine. Features:
- Three-tier matching strategy (Exact, Minor Variance, Timing/Value Variance)
- Period-based transaction grouping
- Scale normalization for cross-unit matching
- Outstanding item tracking
- Cleared/unmatched status assignment

### **src/reporter.py**
Excel report generation with full audit trail. Produces:
- Reconciliation summary with cleared/outstanding counts
- Detailed transaction-level report with match status
- Raw value audit columns for compliance
- Color-coded status indicators

### **src/models.py**
Data model definitions. Provides:
- `CanonicalTransaction` - Standard transaction representation
- `CanonicalSummary` - Statement summary representation
- Type hints and validation for all data structures

### **src/heading_matcher.py**
Fuzzy column heading matching. Implements:
- Configurable similarity thresholds (default 85%)
- Multi-language support
- Custom alias mapping via YAML configuration
- Bidirectional matching (source ↔ master)

### **src/schema_mapper.py**
Schema mapping and transformation. Handles:
- Dynamic schema inference from master ledger
- Column mapping between source and master
- Type coercion and validation
- Multi-column aggregation

### **src/amount_parser.py**
Financial value parsing and normalization. Extracts:
- Various currency and decimal formats
- Parenthesized negative values
- Multiple currency symbols
- Scientific notation and large numbers
- Comma and period variants across locales


These settings control what gets marked as "Cleared" vs "Outstanding".

## Output Report

The generated Excel file contains multiple sheets:

### Sheet 1: Summary
High-level reconciliation metrics:
- Total master items and total source items
- Breakdown of match types (Exact Match / Minor Variance / Timing/Value Variance)
- Count of duplicate items (both same-file and cross-source duplicates)
- Count of outstanding items (truly unmatched source items only)

### Sheet 2: Master Ledger
- All master transactions with their cleared status
- Which institution cleared them and when
- Audit trail (source row, extraction timestamp, mapping trace)

### Sheet 3+: Per-Institution Sheets
- One sheet per source file processed
- Shows how each transaction was mapped and its match status
- Full audit trace mapping back to the raw source rows

### Sheet N: Duplicates
- Items that appear to be duplicates within or across sources

## Data Types

All monetary values are stored as `Decimal` (not float) for financial accuracy.
Dates are stored as ISO format (`YYYY-MM-DD`).

## Supported File Formats

- **Excel**: `.xlsx`, `.xls` (via openpyxl and pandas)
- **CSV**: Auto-detects encoding (UTF-8, Latin-1, cp1252)
- **PDF**: Text-based tables (extracts tables using pdfplumber)
- **Word**: `.docx` files with embedded tables

## Folder Structure

```text
financial_reconciliation/
├── configs/
│   ├── headings.yaml          # Fallback heading mappings
│   └── settings.yaml          # Global tolerances
├── src/
│   ├── models.py              # Data classes
│   ├── schema_mapper.py       # Master-schema mapping
│   ├── heading_matcher.py     # Fuzzy column mapping
│   ├── extractor.py           # Read files
│   ├── amount_parser.py       # Financial amount parsing
│   ├── cleaner.py             # Parse & clean
│   ├── normalizer.py          # Convert to canonical
│   ├── reconciler.py          # Match logic
│   └── reporter.py            # Generate report
├── data/
│   ├── raw/                   # Drop source files here
│   ├── master/                # Drop master file here
│   ├── processed/             # System writes cleaned files
│   └── reports/               # System writes reports here
├── logs/
│   └── run.log                # Execution log
├── run.py                     # Main entry point
└── README.md                  # This file
```
