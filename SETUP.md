# Financial Reconciliation System - Setup Guide

## Quick Start

### Prerequisites
- Python 3.8 or higher
- pip package manager

### Installation

1. **Clone the repository**
   ```bash
   git clone https://github.com/cliffordaddison/FRS.git
   cd FRS
   ```

2. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure the system**
   - Place your configuration files in `configs/`
   - Update `configs/settings.yaml` with your preferences
   - Add statement heading mappings in `configs/headings.yaml`

4. **Prepare your data**
   - Place source files (Excel, CSV, PDF, Word) in `data/raw/`
   - Place master file in `data/master/`

5. **Run the reconciliation**
   ```bash
   python run.py
   ```

### Output
Reconciliation reports will be generated in `data/reports/`

### File Structure
```
FRS/
├── src/                    # Core engine modules
│   ├── extractor.py       # Multi-format file extraction
│   ├── cleaner.py         # Data cleaning
│   ├── normalizer.py      # Schema normalization
│   ├── reconciler.py      # Reconciliation logic
│   ├── reporter.py        # Report generation
│   ├── models.py          # Data models
│   ├── heading_matcher.py # Fuzzy heading matching
│   ├── schema_mapper.py   # Schema mapping
│   └── amount_parser.py   # Financial value parsing
├── configs/               # Configuration files
│   ├── settings.yaml      # System settings
│   ├── headings.yaml      # Statement heading mappings
│   └── statements/        # Statement templates
├── data/
│   ├── raw/               # Input files
│   ├── master/            # Master data
│   ├── processed/         # Processed data
│   └── reports/           # Output reports
├── requirements.txt       # Python dependencies
├── run.py                 # Main entry point
├── SETUP.md              # This file
└── USER_GUIDE.md         # User documentation
```

### Supported Formats
- Excel (.xlsx, .xls)
- CSV (.csv)
- PDF (.pdf)
- Word (.docx, .doc)

### Configuration Examples

**configs/settings.yaml**
```yaml
fuzzy_threshold: 85
statement_mode: 
  enabled: true
  sections:
    - Financial Position
    - Operations
    - Changes in Net Assets
    - Cash Flows
```

**configs/headings.yaml**
```yaml
statement_aliases:
  Financial Position:
    - Balance Sheet
    - Statement of Financial Position
  Operations:
    - Income Statement
    - Statement of Comprehensive Income
```

### Troubleshooting

- **Missing dependencies**: Run `pip install -r requirements.txt`
- **File encoding issues**: Ensure source files are UTF-8 encoded
- **PDF extraction failures**: Check that PDFs are not scanned images
- **Column mismatch errors**: Verify heading mappings in `configs/headings.yaml`

### Support
For issues or questions, refer to the configuration files and logs in the respective directories.
