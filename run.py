"""
Financial Reconciliation System - Main Entry Point

Run this script to reconcile financial statements:
    python run.py

Workflow (Master-Driven Sequential Reconciliation):
1. Prompts for table section headings to target (optional).
2. Reads the MASTER file first to establish the template.
3. Scans data/raw/ (including subfolders) for all source files.
4. For each source file:
   - Extracts, cleans, and normalizes (using data-sniffing fallback).
   - Reconciles against UNCLEARED rows in the Master.
   - Marks matched Master rows as 'Cleared' by this institution.
5. Writes traced Excel report to data/reports/.
"""

import sys
import os
import logging
from pathlib import Path
from datetime import datetime
from typing import Tuple, List

def validate_dependencies():
    """Ensure all required third-party dependencies are installed before starting."""
    missing = []
    
    try:
        import yaml
    except ImportError:
        missing.append('pyyaml')
        
    try:
        import pandas
    except ImportError:
        missing.append('pandas')
        
    try:
        import openpyxl
    except ImportError:
        missing.append('openpyxl')
        
    try:
        import pdfplumber
    except ImportError:
        missing.append('pdfplumber')
        
    try:
        import docx
    except ImportError:
        missing.append('python-docx')
        
    try:
        from rapidfuzz import fuzz
    except ImportError:
        missing.append('rapidfuzz')
        
    if missing:
        print("\n" + "="*60)
        print("ATTENTION: MISSING REQUIRED DEPENDENCIES")
        print("="*60)
        print("The system detected that the following required packages are missing:")
        for pkg in missing:
            print(f"  - {pkg}")
        print("\nAttempting to install them automatically using pip...")
        print("Running: pip install -r requirements.txt")
        print("="*60 + "\n")
        
        import subprocess
        try:
            # Determine path to requirements.txt relative to run.py
            req_path = os.path.join(os.path.dirname(__file__), 'requirements.txt')
            subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", req_path])
            print("\n" + "="*60)
            print("SUCCESS: ALL DEPENDENCIES INSTALLED SUCCESSFULLY")
            print("="*60)
            print("Continuing program execution...\n")
        except Exception as e:
            print("\n" + "="*60)
            print("FATAL ERROR: AUTOMATIC DEPENDENCY INSTALLATION FAILED")
            print("="*60)
            print(f"Error during installation: {e}")
            print("\nPlease install them manually by running:")
            print("  pip install -r requirements.txt")
            print("="*60 + "\n")
            sys.exit(1)

# Validate before we attempt to import yaml or anything from src
validate_dependencies()

import yaml
import pandas as pd

# Add src directory to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'src'))

from heading_matcher import HeadingMatcher
from extractor import Extractor
from cleaner import Cleaner
from normalizer import Normalizer
from reconciler import Reconciler
from reporter import Reporter
from schema_mapper import SchemaMapper


def setup_logging(log_file: str = 'logs/run.log') -> logging.Logger:
    """Set up logging to console and file."""
    
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)
    
    # Console handler
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_format = logging.Formatter('%(asctime)s - %(levelname)s - %(message)s')
    console_handler.setFormatter(console_format)
    logger.addHandler(console_handler)
    
    # File handler
    Path(log_file).parent.mkdir(parents=True, exist_ok=True)
    file_handler = logging.FileHandler(log_file)
    file_handler.setLevel(logging.INFO)
    file_format = logging.Formatter('%(asctime)s - %(name)s - %(levelname)s - %(message)s')
    file_handler.setFormatter(file_format)
    logger.addHandler(file_handler)
    
    return logger


def load_config(config_path) -> dict:
    """Load configuration from YAML."""
    
    try:
        with open(config_path, 'r') as f:
            return yaml.safe_load(f) or {}
    except FileNotFoundError:
        logging.warning(f"Config file not found: {config_path}")
        return {}
    except Exception as e:
        logging.error(f"Error loading config: {e}")
        return {}


def get_table_headings() -> list:
    """
    Prompt user for table section headings to target.
    These are the TITLES above tables in documents, not column names.
    """
    
    print("\n" + "="*60)
    print("Financial Reconciliation System")
    print("="*60)
    
    print("\nTABLE TARGETING (Optional)")
    print("-"*40)
    print("Enter table section headings to target (comma-separated):")
    print("(e.g., Balance Sheet, Income Statement, Cash Flow)")
    print("(Press Enter to extract ALL tables from each file)\n> ", end="", flush=True)
    
    user_input = input().strip()
    
    if user_input:
        headings = [h.strip() for h in user_input.split(',')]
        return [h for h in headings if h]
    else:
        return []


def scan_files(directory: Path, extensions: list) -> list:
    """
    Scan a directory (including deep subfolders) for files with given extensions.
    """
    files = []
    for ext in extensions:
        files.extend(directory.rglob(f'*{ext}'))
        
    # Log discovered files
    for file in files:
        logging.getLogger().info(f"Discovered file: {file}")
        
    return sorted(set(files))


def get_display_name(file_path: Path, base_dir: Path) -> str:
    """Get a display name for a file that includes subfolder if present."""
    try:
        rel = file_path.relative_to(base_dir)
        return str(rel).replace('\\', '/')
    except ValueError:
        return file_path.name


def main():
    """Main sequential reconciliation workflow."""
    
    logger = setup_logging()
    logger.info("="*60)
    logger.info("Starting Master-Driven Reconciliation")
    logger.info("="*60)
    
    # Setup paths
    base_dir = Path(__file__).parent
    config_dir = base_dir / 'configs'
    data_dir = base_dir / 'data'
    raw_dir = data_dir / 'raw'
    master_dir = data_dir / 'master'
    processed_dir = data_dir / 'processed'
    reports_dir = data_dir / 'reports'
    
    for d in [raw_dir, master_dir, processed_dir, reports_dir]:
        d.mkdir(parents=True, exist_ok=True)
    
    # Load configurations
    settings_config = load_config(config_dir / 'settings.yaml')
    headings_config = load_config(config_dir / 'headings.yaml')
    
    settings = settings_config.get('tolerances', {})
    date_tolerance = settings.get('date_tolerance_days', 2)
    amount_tolerance = settings.get('amount_tolerance_pct', 0.01)
    description_threshold = settings.get('description_threshold', 80)
    fuzzy_threshold = headings_config.get('fuzzy_threshold', 85)
    default_headings = headings_config.get('default_headings',
        ['Date', 'Description', 'Debit', 'Credit', 'Balance'])
    
    supported_extensions = ['.xlsx', '.xls', '.csv', '.pdf', '.docx', '.doc']
    
    table_headings = get_table_headings()
    
    matcher = HeadingMatcher(threshold=fuzzy_threshold)
    extractor = Extractor(matcher)
    schema_mapper = SchemaMapper(threshold=fuzzy_threshold, headings_config=headings_config)
    
    # -------------------------------------------------------
    # STEP 1: LOAD MASTER FILE
    # -------------------------------------------------------
    
    master_files = scan_files(master_dir, supported_extensions)
    if len(master_files) != 1:
        logger.error(f"Expected exactly ONE master file in data/master/, found {len(master_files)}")
        print(f"\nERROR: Expected exactly ONE master file in {master_dir}, but found {len(master_files)}.")
        print("Please ensure there is exactly one master ledger/statement file to proceed.")
        return
        
    master_file = master_files[0]
    logger.info(f"Loading master ledger from {master_file.name}...")
    
    # Check if this master file is an annual statement
    is_statement_mode = False
    stmt_sections_raw = headings_config.get('statement_mode', {}).get('sections', {})
    stmt_sections = []
    if isinstance(stmt_sections_raw, dict):
        for k, aliases in stmt_sections_raw.items():
            if isinstance(aliases, list):
                stmt_sections.extend(aliases)
            else:
                stmt_sections.append(aliases)
    elif isinstance(stmt_sections_raw, list):
        stmt_sections = stmt_sections_raw
        
    targets_to_use = table_headings if table_headings else stmt_sections
    
    if targets_to_use:
        logger.info(f"Targeting table sections: {targets_to_use}")
    else:
        logger.info("Extracting ALL tables")
        
    df_master_raw, error = extractor.extract_file(
        str(master_file),
        default_headings,
        threshold=fuzzy_threshold,
        table_headings=targets_to_use,
        headings_config=headings_config
    )
    
    if error or df_master_raw.empty:
        logger.info("Extracting master without table headings targets as fallback...")
        df_master_raw, error = extractor.extract_file(
            str(master_file),
            default_headings,
            threshold=fuzzy_threshold,
            table_headings=None,
            headings_config=headings_config
        )
        
    if error or df_master_raw.empty:
        logger.error(f"Could not load master: {error}")
        print(f"\nERROR: Could not load master file: {error}")
        return
        
    # Auto-detect Statement Mode based on columns mapping
    mapped_canonical_cols = [schema_mapper.canonicalize_column(c) for c in df_master_raw.columns]
    if 'line_item' in mapped_canonical_cols:
        is_statement_mode = True
        logger.info(">>> AUTO-DETECTED STATEMENT MODE: Running annual statement line item reconciliation path")
    else:
        logger.info(">>> RUNNING STANDARD TRANSACTION RECONCILIATION PATH")
        
    # Learn Schema
    master_schema = schema_mapper.learn_schema(df_master_raw)
    df_master_clean = Cleaner.apply_all(df_master_raw)
    
    # Helper function for context-sensitive family validation
    def validate_statement_families(df: pd.DataFrame, file_name: str, is_master: bool = False, 
                                     headings_config: dict = None) -> Tuple[List[str], List[str]]:
        """
        Validate extracted statement families in a context-sensitive way.
        
        Args:
            df: The normalized statement DataFrame
            file_name: Name of the file being validated
            is_master: True for master file, False for sources
            headings_config: Configuration with statement aliases
            
        Returns:
            (list of missing families, list of extracted families)
        """
        expected_families = {
            'financial_position': 'Statement of Financial Position',
            'operations': 'Statement of Operations',
            'changes_net_assets': 'Statement of Changes in Net Assets',
            'cash_flows': 'Statement of Cash Flows'
        }
        
        extracted_types = {str(val).strip().upper() for val in df['statement_type'].unique() if pd.notna(val)}
        missing_families = []
        found_families = []
        
        for fam_key, fam_name in expected_families.items():
            aliases = headings_config.get('statement_mode', {}).get('sections', {}).get(fam_key, [])
            if isinstance(aliases, str):
                aliases = [aliases]
            aliases_upper = {str(a).strip().upper() for a in aliases}
            
            has_match = False
            for t in extracted_types:
                if t in aliases_upper or any(alias in t for alias in aliases_upper):
                    has_match = True
                    found_families.append(fam_name)
                    break
            if not has_match:
                missing_families.append(fam_name)
        
        return missing_families, found_families
    
    # Normalize Master
    from decimal import Decimal
    if is_statement_mode:
        master_lines, master_exceptions = Normalizer.normalize_statement_dataframe(
            df_master_clean,
            source_file=master_file.name,
            headings_config=headings_config
        )
        master_df = Normalizer.statement_lines_to_dataframe(master_lines)
        
        # Check expected statement families
        missing_families, found_families = validate_statement_families(
            master_df, master_file.name, is_master=True, headings_config=headings_config
        )
        
        if found_families:
            logger.info(f"Master extracted statement families: {found_families}")
        
        if missing_families:
            logger.warning(f"Master file is missing expected primary statement families: {missing_families}. Forcing extraction fallback...")
            print(f"\n[WARN] Master file is missing expected statement families: {missing_families}.")
            print("Forcing full-page fallback extraction (extracting all tables without title gates)...")
            
            df_master_raw_fallback, error = extractor.extract_file(
                str(master_file),
                default_headings,
                threshold=fuzzy_threshold,
                table_headings=None,
                headings_config=headings_config
            )
            if not error and not df_master_raw_fallback.empty:
                df_master_clean = Cleaner.apply_all(df_master_raw_fallback)
                master_lines, master_exceptions = Normalizer.normalize_statement_dataframe(
                    df_master_clean,
                    source_file=master_file.name,
                    headings_config=headings_config
                )
                master_df = Normalizer.statement_lines_to_dataframe(master_lines)
                
                # Verify that fallback recovered the missing families
                still_missing, fallback_families = validate_statement_families(
                    master_df, master_file.name, is_master=True, headings_config=headings_config
                )
                
                if still_missing:
                    logger.error(f"Fallback extraction failed to recover missing statement families: {still_missing}")
                    print(f"\nERROR: Fallback extraction did not recover expected statement families: {still_missing}.")
                    print("Cannot proceed with reconciliation without primary statement types.")
                    return
                else:
                    logger.info("Successfully re-extracted master file with full-page fallback. All statement families recovered.")
            else:
                logger.error(f"Fallback extraction failed: {error or 'Empty result'}")
                print(f"\nERROR: Fallback extraction failed to recover master file: {error or 'Empty result'}")
                return
    else:
        master_txns, master_exceptions = Normalizer.normalize_dataframe(
            df_master_clean,
            source_file=master_file.name,
            confidence=1.0
        )
        master_df = Normalizer.transactions_to_dataframe(master_txns)
        
    if master_df.empty:
        logger.error("No items extracted from master.")
        print("\nERROR: Master file was loaded but 0 items were parsed.")
        return
        
    logger.info(f"Loaded {len(master_df)} master items successfully.")
    
    # -------------------------------------------------------
    # STEP 2: SEQUENTIAL RECONCILIATION OF SOURCES
    # -------------------------------------------------------
    
    raw_files = scan_files(raw_dir, supported_extensions)
    if not raw_files:
        logger.warning("No source files found in data/raw/")
        print(f"\nWARNING: No source files found in {raw_dir}")
        return
        
    print(f"\nFound {len(raw_files)} source statement(s) to process against Master")
    
    source_results = {}
    extraction_results = []
    all_exceptions = list(master_exceptions) if master_exceptions else []
    all_duplicates = []
    
    for file_path in raw_files:
        source_name = get_display_name(file_path, raw_dir)
        logger.info(f"\n>>> Processing Source: {source_name}")
        
        # Extract source using the same target rules
        df_raw, error = extractor.extract_file(
            str(file_path),
            master_schema,
            threshold=fuzzy_threshold,
            table_headings=targets_to_use if is_statement_mode else None,
            headings_config=headings_config
        )
        
        if error or df_raw.empty:
            logger.error(f"[FAIL] {source_name} -- {error or 'Empty'}")
            extraction_results.append((source_name, 'FAIL', error or 'Empty result'))
            continue
            
        # Map source columns using custom alias mapping
        df_mapped, _ = schema_mapper.map_source(df_raw, master_schema)
        df_clean = Cleaner.apply_all(df_mapped)
        
        # Normalize Source
        if is_statement_mode:
            source_lines, exceptions = Normalizer.normalize_statement_dataframe(
                df_clean,
                source_file=source_name,
                headings_config=headings_config
            )
            source_df = Normalizer.statement_lines_to_dataframe(source_lines)
            
            # Check expected statement families in source (context-sensitive: allow partial)
            missing_families, found_families = validate_statement_families(
                source_df, source_name, is_master=False, headings_config=headings_config
            )
            
            if found_families:
                logger.info(f"Source {source_name} extracted statement families: {found_families}")
            
            # For sources: only trigger fallback if NO families at all were extracted
            # If partial families found, proceed with a warning
            if not found_families:
                logger.warning(f"Source {source_name} extracted NO recognizable statement families. Attempting fallback extraction...")
                print(f"\n[WARN] Source {source_name} extracted no recognizable statement families.")
                print("Attempting full-page fallback extraction...")
                
                df_raw_fallback, err_fallback = extractor.extract_file(
                    str(file_path),
                    master_schema,
                    threshold=fuzzy_threshold,
                    table_headings=None,
                    headings_config=headings_config
                )
                if not err_fallback and not df_raw_fallback.empty:
                    df_mapped_fallback, _ = schema_mapper.map_source(df_raw_fallback, master_schema)
                    df_clean_fallback = Cleaner.apply_all(df_mapped_fallback)
                    source_lines_fb, exceptions_fb = Normalizer.normalize_statement_dataframe(
                        df_clean_fallback,
                        source_file=source_name,
                        headings_config=headings_config
                    )
                    source_df_fb = Normalizer.statement_lines_to_dataframe(source_lines_fb)
                    if not source_df_fb.empty:
                        # Check if fallback recovered any families
                        fb_missing, fb_found = validate_statement_families(
                            source_df_fb, source_name, is_master=False, headings_config=headings_config
                        )
                        
                        if not fb_found:
                            # Fallback also found no families - skip this source
                            logger.error(f"Fallback extraction for {source_name} also found no recognizable statement families")
                            logger.error(f"Skipping {source_name} - cannot identify statement content")
                            extraction_results.append((source_name, 'FAIL', 'No recognizable statement families found'))
                            continue
                        else:
                            source_df = source_df_fb
                            exceptions = exceptions_fb
                            logger.info(f"Successfully re-extracted source {source_name} with fallback. Families found: {fb_found}")
                    else:
                        logger.error(f"Fallback extraction for {source_name} produced empty result")
                        extraction_results.append((source_name, 'FAIL', 'Fallback produced empty result'))
                        continue
                else:
                    logger.error(f"Fallback extraction for {source_name} failed: {err_fallback or 'Empty result'}")
                    extraction_results.append((source_name, 'FAIL', f'Fallback failed: {err_fallback or "Empty"}'))
                    continue
            elif missing_families:
                # Partial families found - downgrade to warning and continue
                logger.warning(f"Source {source_name} is missing some expected statement families: {missing_families}. "
                               f"Proceeding with partial families: {found_families}")
                print(f"[WARN] Source {source_name} is missing: {', '.join(missing_families)}. "
                      f"Proceeding with: {', '.join(found_families)}")
        else:
            transactions, exceptions = Normalizer.normalize_dataframe(
                df_clean,
                source_file=source_name,
                confidence=0.9 if file_path.suffix.lower() == '.pdf' else 1.0
            )
            source_df = Normalizer.transactions_to_dataframe(transactions)
            
        # Retain exceptions
        if exceptions:
            all_exceptions.extend(exceptions)
            
        if source_df.empty:
            logger.warning(f"[WARN] {source_name} -- 0 items parsed")
            extraction_results.append((source_name, 'WARN', f'0 rows ({len(exceptions)} exceptions)'))
            continue
            
        # Detect duplicates within normalized data
        if 'is_duplicate_flag' in source_df.columns:
            dup_rows = source_df[source_df['is_duplicate_flag'] == True]
            if len(dup_rows) > 0:
                for _, row in dup_rows.iterrows():
                    amt = row.get('current_value') if is_statement_mode else row.get('net_amount')
                    desc = row.get('line_item') if is_statement_mode else row.get('description')
                    all_duplicates.append({
                        'source': source_name,
                        'transaction_id': row.get('line_id', '') if is_statement_mode else row.get('transaction_id', ''),
                        'date': datetime.now().strftime('%Y-%m-%d') if is_statement_mode else row.get('transaction_date'),
                        'description': desc,
                        'amount': amt
                    })
                    
        extraction_results.append((source_name, 'OK', f'{len(source_df)} rows'))
        
        # Reconcile against Uncleared Master rows
        if is_statement_mode:
            matches, master_df, cross_source_duplicates = Reconciler.reconcile_statement_lines(
                source_df,
                master_df,
                source_name=source_name,
                value_tolerance=Decimal('1.00'),
                description_threshold=description_threshold
            )
        else:
            matches, master_df, cross_source_duplicates = Reconciler.reconcile_source(
                source_df,
                master_df,
                source_name=source_name,
                date_tolerance_days=date_tolerance,
                amount_tolerance_pct=amount_tolerance,
                description_threshold=description_threshold
            )
            
        if cross_source_duplicates:
            all_duplicates.extend(cross_source_duplicates)
            
        source_results[source_name] = {
            'df': source_df,
            'matches': matches
        }
        
    # -------------------------------------------------------
    # STEP 3: GENERATE REPORT
    # -------------------------------------------------------
    
    report_date = datetime.now().strftime('%Y-%m-%d_%H%M%S')
    report_filename = f"reconciliation_{report_date}.xlsx"
    report_path = reports_dir / report_filename
    
    # Load output settings
    output_settings = settings_config.get('output', {})
    include_duplicates = output_settings.get('include_duplicates_sheet', True)
    include_exceptions = output_settings.get('include_exceptions_sheet', True)
    
    logger.info("\nGenerating Traced Report...")
    try:
        Reporter.write_report(
            str(report_path),
            master_df,
            source_results,
            duplicates=all_duplicates if include_duplicates and all_duplicates else None,
            exceptions=all_exceptions if include_exceptions and all_exceptions else None
        )
    except Exception as e:
        logger.error(f"Failed to generate report: {e}")
        print(f"\nFATAL ERROR: Could not generate Excel report at {report_path}")
        print(f"Reason: {str(e)}")
        sys.exit(1)
    
    # -------------------------------------------------------
    # PRINT SUMMARY
    # -------------------------------------------------------
    
    print("\n" + "="*60)
    print("SEQUENTIAL RECONCILIATION COMPLETE")
    print("="*60)
    
    print(f"\nExtraction Results:")
    for filename, status, msg in extraction_results:
        symbol = "+" if status == "OK" else ("!" if status == "WARN" else "X")
        print(f"  {symbol} {filename:<45} {status:<6} {msg}")
        
    total_master = len(master_df)
    uncleared_master = (master_df.get('cleared_status', 'Outstanding') == 'Outstanding').sum()
    cleared_master = total_master - uncleared_master
    
    print(f"\nMaster Ledger Status:")
    print(f"  Total Master Items:      {total_master}")
    print(f"  Cleared Items:           {cleared_master}")
    print(f"  Outstanding Items:       {uncleared_master}")
    
    print(f"\nReport written to: {report_path}")
    print("="*60 + "\n")


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        print("\n\nOperation cancelled by user.")
        sys.exit(1)
    except Exception as e:
        logging.error(f"Fatal error: {e}", exc_info=True)
        print(f"\nFATAL ERROR: {e}")
        sys.exit(1)
