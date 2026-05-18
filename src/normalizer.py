"""
Data Normalizer - Maps cleaned DataFrames to canonical transaction schema.
Converts rows into CanonicalTransaction objects.

Uses expanded keyword matching to handle all common financial column
name variations: Dr/Cr, Withdrawal/Deposit, Narration/Particulars, etc.
"""

import logging
from typing import List, Tuple, Optional
from datetime import date
from decimal import Decimal
import pandas as pd
from uuid import uuid4

from models import CanonicalTransaction, CanonicalSummary
from amount_parser import parse_financial_amount

logger = logging.getLogger(__name__)


# -------------------------------------------------------------------
# COLUMN KEYWORD MAPS
# These map canonical field names to all known synonyms found in
# financial statements from banks, auditors, government, ERP, etc.
# The normalizer checks if ANY keyword appears in the column name.
# -------------------------------------------------------------------

DATE_KEYWORDS = [
    'date', 'dt', 'posting', 'value date', 'txn date',
    'transaction date', 'entry date', 'effective',
]

DESCRIPTION_KEYWORDS = [
    'description', 'desc', 'narration', 'particulars',
    'details', 'memo', 'payee', 'remarks', 'narrative',
    'transaction details', 'payment details', 'gl description',
]

DEBIT_KEYWORDS = [
    'debit', 'dr', 'withdrawal', 'withdrawals',
    'payment', 'outflow', 'paid', 'dr amount',
    'debit amount', 'money out',
]

CREDIT_KEYWORDS = [
    'credit', 'cr', 'deposit', 'deposits',
    'receipt', 'inflow', 'received', 'cr amount',
    'credit amount', 'money in',
]

AMOUNT_KEYWORDS = [
    'net_amount', 'amount', 'value', 'total',
    'sum', 'net', 'transaction amount',
]

BALANCE_KEYWORDS = [
    'balance', 'bal', 'closing', 'running',
    'running balance', 'closing balance', 'ledger balance',
    'available balance', 'book balance',
]

REFERENCE_KEYWORDS = [
    'reference', 'ref', 'check', 'cheque', 'chq',
    'voucher', 'doc', 'invoice', 'receipt no',
    'transaction id', 'trans id', 'txn id', 'document',
    'ref no', 'reference no', 'check no', 'cheque no',
]


def _find_column(
    columns: list,
    keywords: list,
    exclude: list = None,
    exact_only: bool = False
) -> Optional[str]:
    """
    Find a DataFrame column matching any of the given keywords.
    
    First tries exact match (column name equals keyword),
    then tries substring match (keyword appears in column name).
    For short keywords (<=3 chars like 'dr', 'cr'), uses word-boundary
    matching to avoid false positives (e.g., 'dr' inside 'description').
    
    Args:
        columns: List of column names from DataFrame
        keywords: List of keyword strings to search for
        exclude: List of column names to skip (already claimed)
        exact_only: If True, only do exact matching
        
    Returns:
        Column name if found, None otherwise
    """
    import re
    
    exclude_lower = set(c.lower().strip() for c in (exclude or []))
    col_lower_map = {c.lower().strip(): c for c in columns
                     if c.lower().strip() not in exclude_lower}
    
    # Pass 1: Exact match (column name IS the keyword)
    for kw in keywords:
        kw_lower = kw.lower().strip()
        if kw_lower in col_lower_map:
            return col_lower_map[kw_lower]
    
    if exact_only:
        return None
    
    # Pass 2: Substring match with word-boundary protection
    # Sort keywords longest-first so 'dr amount' matches before 'dr'
    sorted_kws = sorted(keywords, key=len, reverse=True)
    
    for kw in sorted_kws:
        kw_lower = kw.lower().strip()
        for col_lower, col_original in col_lower_map.items():
            if len(kw_lower) <= 3:
                # Short keywords: require word boundary
                # 'dr' matches 'dr amount' but NOT 'description'
                if re.search(r'\b' + re.escape(kw_lower) + r'\b', col_lower):
                    return col_original
            else:
                # Longer keywords: substring match is safe
                if kw_lower in col_lower:
                    return col_original
    
    return None


def _sniff_date_column(df: pd.DataFrame, exclude: list = None) -> Optional[str]:
    """Fallback: Inspect column data to see if it looks like dates."""
    exclude_lower = set(c.lower().strip() for c in (exclude or []))
    for col in df.columns:
        if col.lower().strip() in exclude_lower:
            continue
            
        sample = df[col].dropna().astype(str).head(15)
        if len(sample) < 3:
            continue
            
        valid = 0
        for val in sample:
            try:
                # Basic check for date-like strings (e.g. 2024-01-01, 01/15/2024)
                # Ignore plain numbers which pandas might parse as year 1970
                if len(val) >= 6 and ('-' in val or '/' in val):
                    pd.to_datetime(val)
                    valid += 1
            except:
                pass
                
        if valid / len(sample) >= 0.8:
            return col
    return None


def _sniff_amount_column(df: pd.DataFrame, exclude: list = None) -> Optional[str]:
    """Fallback: Inspect column data to see if it looks like amounts."""
    import re
    exclude_lower = set(c.lower().strip() for c in (exclude or []))
    for col in df.columns:
        if col.lower().strip() in exclude_lower:
            continue
            
        sample = df[col].dropna().astype(str).head(15)
        if len(sample) < 3:
            continue
            
        valid = 0
        for val in sample:
            # Strip currency and commas
            v = re.sub(r'[£€$¥₹R,()\s]', '', val)
            v = re.sub(r'(?i)(USD|EUR|GBP|ZAR|NGN|KES|INR|CAD|AUD|-)', '', v)
            if not v:
                continue
            try:
                float(v)
                valid += 1
            except ValueError:
                pass
                
        if valid / len(sample) >= 0.8:
            return col
    return None


def _sniff_description_column(df: pd.DataFrame, exclude: list = None) -> Optional[str]:
    """Fallback: Inspect column data to find a text column for description."""
    exclude_lower = set(c.lower().strip() for c in (exclude or []))
    best_col = None
    best_avg_len = 0
    
    for col in df.columns:
        if col.lower().strip() in exclude_lower:
            continue
            
        sample = df[col].dropna().astype(str).head(15)
        if len(sample) < 3:
            continue
            
        # Check if it's mostly text (contains spaces, not just numbers/dates)
        text_count = 0
        total_len = 0
        for val in sample:
            if any(c.isalpha() for c in val):
                text_count += 1
                total_len += len(val)
                
        if text_count / len(sample) >= 0.5:
            avg_len = total_len / text_count
            if avg_len > best_avg_len:
                best_avg_len = avg_len
                best_col = col
                
    return best_col


def _clean_amount_string(val) -> Decimal:
    """Helper to cleanly parse raw strings to Decimal, using the shared parser."""
    return parse_financial_amount(val)

class Normalizer:
    """
    Converts cleaned DataFrames into canonical transaction objects.
    """
    
    @staticmethod
    def normalize_dataframe(
        df: pd.DataFrame,
        source_file: str,
        confidence: float = 1.0
    ) -> Tuple[List[CanonicalTransaction], List[dict]]:
        """
        Convert a cleaned DataFrame into a list of CanonicalTransaction objects.
        
        Args:
            df: Cleaned DataFrame
            source_file: Source filename (for reference)
            confidence: Confidence level for all transactions (1.0 for Excel/CSV, 0.9 for PDF)
            
        Returns:
            (list of CanonicalTransaction, list of exception dictionaries)
        """
        
        transactions = []
        exceptions = []
        
        columns = df.columns.tolist()
        
        # Find columns using expanded keyword matching
        # Order matters: find description FIRST, then exclude it from debit/credit
        # This prevents 'GL Description' from false-matching 'dr' keyword
        date_col = _find_column(columns, DATE_KEYWORDS)
        desc_col = _find_column(columns, DESCRIPTION_KEYWORDS)
        balance_col = _find_column(columns, BALANCE_KEYWORDS)
        ref_col = _find_column(columns, REFERENCE_KEYWORDS)
        
        # Exclude already-claimed columns from debit/credit/amount matching
        claimed = [c for c in [date_col, desc_col, balance_col, ref_col] if c]
        debit_col = _find_column(columns, DEBIT_KEYWORDS, exclude=claimed)
        credit_col = _find_column(columns, CREDIT_KEYWORDS, exclude=claimed + [debit_col] if debit_col else claimed)
        amount_col = _find_column(columns, AMOUNT_KEYWORDS, exclude=claimed)
        
        # --- DATA SNIFFING FALLBACK ---
        # If keyword matching completely missed Date, Amount, or Desc, inspect the data
        if not date_col:
            date_col = _sniff_date_column(df, exclude=claimed + [debit_col, credit_col, amount_col, desc_col] if desc_col else [])
            if date_col:
                logger.info(f"Auto-detected Date column via data sniffing: '{date_col}'")
                
        if not amount_col and not debit_col and not credit_col:
            sniff_claimed = [c for c in [date_col, desc_col, balance_col, ref_col] if c]
            amount_col = _sniff_amount_column(df, exclude=sniff_claimed)
            if amount_col:
                logger.info(f"Auto-detected Amount column via data sniffing: '{amount_col}'")
                
        if not desc_col:
            sniff_claimed = [c for c in [date_col, debit_col, credit_col, amount_col, balance_col, ref_col] if c]
            desc_col = _sniff_description_column(df, exclude=sniff_claimed)
            if desc_col:
                logger.info(f"Auto-detected Description column via data sniffing: '{desc_col}'")
        
        row_type_col = _find_column(columns, ['row_type'])
        dup_flag_col = _find_column(columns, ['is_duplicate_flag'])
        
        # Log what was found
        found = []
        if date_col: found.append(f"date='{date_col}'")
        if desc_col: found.append(f"desc='{desc_col}'")
        if debit_col: found.append(f"debit='{debit_col}'")
        if credit_col: found.append(f"credit='{credit_col}'")
        if amount_col: found.append(f"amount='{amount_col}'")
        if balance_col: found.append(f"balance='{balance_col}'")
        if ref_col: found.append(f"ref='{ref_col}'")
        logger.info(f"Column mapping for {source_file}: {', '.join(found)}")
        
        for idx, row in df.iterrows():
            transaction_id = str(uuid4())
            
            try:
                # Extract and normalize fields
                transaction_date = None
                if date_col:
                    dt = row[date_col]
                    if pd.notna(dt) and dt != '':
                        if isinstance(dt, pd.Timestamp):
                            transaction_date = dt.date()
                        elif isinstance(dt, date):
                            transaction_date = dt
                        else:
                            try:
                                parsed = pd.to_datetime(dt)
                                transaction_date = parsed.date()
                            except:
                                pass
                
                description = ""
                if desc_col:
                    desc = str(row[desc_col]).strip() if pd.notna(row[desc_col]) else ""
                    description = desc.upper()
                
                debit_amount = Decimal('0.00')
                if debit_col and pd.notna(row[debit_col]):
                    debit_amount = _clean_amount_string(row[debit_col])
                
                credit_amount = Decimal('0.00')
                if credit_col and pd.notna(row[credit_col]):
                    credit_amount = _clean_amount_string(row[credit_col])
                
                net_amount = Decimal('0.00')
                if amount_col and pd.notna(row[amount_col]):
                    net_amount = _clean_amount_string(row[amount_col])
                else:
                    net_amount = credit_amount - debit_amount
                
                running_balance = None
                if balance_col and pd.notna(row[balance_col]):
                    val = row[balance_col]
                    if isinstance(val, Decimal):
                        running_balance = val
                    else:
                        try:
                            running_balance = Decimal(str(val))
                        except:
                            running_balance = None
                
                reference = None
                if ref_col and pd.notna(row[ref_col]):
                    reference = str(row[ref_col]).strip()
                
                row_type = 'detail'
                if row_type_col and pd.notna(row[row_type_col]):
                    row_type = str(row[row_type_col]).strip()
                
                is_dup = False
                if dup_flag_col and pd.notna(row[dup_flag_col]):
                    is_dup = bool(row[dup_flag_col])
                    
                # Audit Trail Fields
                source_row = None
                if '_source_row' in df.columns and pd.notna(row['_source_row']):
                    try:
                        source_row = int(row['_source_row'])
                    except:
                        pass
                        
                mapping_trace = None
                if '_mapping_trace' in df.columns and pd.notna(row['_mapping_trace']):
                    mapping_trace = str(row['_mapping_trace'])
                    
                import datetime
                extraction_timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                
                # Validate required fields
                if transaction_date is None:
                    exceptions.append({
                        'source_file': source_file,
                        'transaction_id': transaction_id,
                        'row_index': idx,
                        'exception_reason': 'Missing transaction_date',
                        'row_data': row.to_dict()
                    })
                    continue
                
                if net_amount == Decimal('0.00') and debit_amount == Decimal('0.00') and credit_amount == Decimal('0.00'):
                    exceptions.append({
                        'source_file': source_file,
                        'transaction_id': transaction_id,
                        'row_index': idx,
                        'exception_reason': 'Zero or missing net_amount',
                        'row_data': row.to_dict()
                    })
                    continue
                
                # Create transaction
                transaction = CanonicalTransaction(
                    transaction_id=transaction_id,
                    source_file=source_file,
                    transaction_date=transaction_date,
                    description=description,
                    debit_amount=debit_amount,
                    credit_amount=credit_amount,
                    net_amount=net_amount,
                    running_balance=running_balance,
                    reference=reference,
                    row_type=row_type,
                    confidence=confidence,
                    is_duplicate_flag=is_dup,
                    _source_row=source_row,
                    _extraction_timestamp=extraction_timestamp,
                    _mapping_trace=mapping_trace
                )
                
                transactions.append(transaction)
            
            except Exception as e:
                exceptions.append({
                    'source_file': source_file,
                    'transaction_id': transaction_id,
                    'row_index': idx,
                    'exception_reason': f"Normalization error: {str(e)}",
                    'row_data': row.to_dict() if isinstance(row, pd.Series) else str(row)
                })
        
        logger.info(f"Normalized {len(transactions)} transactions from {source_file}")
        if exceptions:
            logger.warning(f"Encountered {len(exceptions)} exceptions during normalization")
        
        return transactions, exceptions
    
    @staticmethod
    def transactions_to_dataframe(transactions: List[CanonicalTransaction]) -> pd.DataFrame:
        """
        Convert a list of CanonicalTransaction objects to a DataFrame.
        
        Args:
            transactions: List of CanonicalTransaction
            
        Returns:
            DataFrame representation with Decimal precision preserved
        """
        
        data = []
        for tx in transactions:
            data.append({
                'transaction_id': tx.transaction_id,
                'source_file': tx.source_file,
                'transaction_date': tx.transaction_date,
                'description': tx.description,
                'debit_amount': tx.debit_amount,
                'credit_amount': tx.credit_amount,
                'net_amount': tx.net_amount,
                'running_balance': tx.running_balance,
                'reference': tx.reference,
                'row_type': tx.row_type,
                'confidence': tx.confidence,
                'is_duplicate_flag': tx.is_duplicate_flag,
                '_source_row': tx._source_row,
                '_extraction_timestamp': tx._extraction_timestamp,
                '_mapping_trace': tx._mapping_trace
            })
        
        return pd.DataFrame(data)
        
    @staticmethod
    def normalize_statement_dataframe(
        df: pd.DataFrame,
        source_file: str,
        headings_config: Optional[dict] = None
    ) -> Tuple[List, List[dict]]:
        """
        Normalize annual statement line item DataFrame into list of CanonicalStatementLine objects.
        Allows non-dated rows and preserves summary (total/subtotal) rows.
        Uses dynamic period column discovery and inferred structural sections.
        """
        import datetime
        import re
        from models import CanonicalStatementLine
        from amount_parser import parse_financial_amount
        
        lines = []
        exceptions = []
        
        # Load line item taxonomy
        taxonomy = {}
        if headings_config and 'statement_mode' in headings_config and 'line_item_taxonomy' in headings_config['statement_mode']:
            taxonomy = headings_config['statement_mode']['line_item_taxonomy']
            
        # Determine scale multiplier
        scale_multiplier = 1
        if 'scale_multiplier' in df.columns:
            valid_scales = df['scale_multiplier'].dropna()
            scale_multiplier = int(valid_scales.iloc[0]) if not valid_scales.empty else 1
            
        # Identify target columns using default column synonyms or direct names
        col_line_item = _find_column(df.columns, ['line_item', 'particulars', 'account', 'description'])
        col_note_ref = _find_column(df.columns, ['note_reference', 'note', 'notes', 'ref'])
        
        # Fallback if line item column not found: pick first string-like column
        if not col_line_item:
            str_cols = df.select_dtypes(include=['object']).columns
            col_line_item = str_cols[0] if len(str_cols) > 0 else None
            
        # --- DYNAMIC PERIOD DISCOVERY ---
        non_period_keywords = [
            'line_item', 'particulars', 'account', 'description', 'details',
            'note_reference', 'note', 'notes', 'ref', 'reference',
            'statement_type', 'section', 'subsection', 'row_type',
            'cleared_status', 'cleared_by', 'cleared_date',
            '_source_row', '_mapping_trace', '_extraction_timestamp',
            'line_id', 'source_file', 'scale_multiplier'
        ]
        
        unique_periods = []
        for col in df.columns:
            col_str = str(col).strip()
            col_lower = col_str.lower()
            
            if any(kw == col_lower or kw in col_lower for kw in non_period_keywords):
                continue
                
            if re.search(r'\b(19|20)\d{2}\b', col_str):
                unique_periods.append(col_str)
                continue
                
            period_keywords = ['current', 'prior', 'comparative', 'budget', 'restated', 'actual', 'forecast', 'year', 'period']
            if any(kw in col_lower for kw in period_keywords):
                unique_periods.append(col_str)
                continue
                
            sample = df[col].dropna().astype(str).head(10)
            if len(sample) >= 2:
                numeric_count = 0
                for val in sample:
                    val_clean = val.strip().replace('$', '').replace(',', '').replace('(', '').replace(')', '').replace('-', '')
                    if val_clean.replace('.', '', 1).isdigit() or val_clean in ['', '—', '-']:
                        numeric_count += 1
                if numeric_count / len(sample) >= 0.7:
                    unique_periods.append(col_str)
                    
        seen_p = set()
        discovered_periods = []
        for c in unique_periods:
            if c not in seen_p:
                seen_p.add(c)
                discovered_periods.append(c)
                
        col_current = None
        col_comparative = None
        
        years_extracted = []
        for col in discovered_periods:
            m_yr = re.search(r'\b((?:19|20)\d{2})\b', col)
            if m_yr:
                years_extracted.append((int(m_yr.group(1)), col))
                
        if years_extracted:
            years_sorted = sorted(years_extracted, key=lambda x: x[0], reverse=True)
            col_current = years_sorted[0][1]
            if len(years_sorted) > 1:
                col_comparative = years_sorted[1][1]
        
        if not col_current:
            for col in discovered_periods:
                col_lower = col.lower()
                if 'current' in col_lower or 'actual' in col_lower:
                    col_current = col
                    break
            if not col_current and discovered_periods:
                col_current = discovered_periods[0]
                
        if not col_comparative:
            for col in discovered_periods:
                col_lower = col.lower()
                if col != col_current and ('prior' in col_lower or 'comparative' in col_lower or 'restated' in col_lower):
                    col_comparative = col
                    break
            if not col_comparative and len(discovered_periods) > 1:
                col_comparative = [c for c in discovered_periods if c != col_current][0]
                
        # Legacies fallback
        if not col_current:
            col_current = _find_column(df.columns, ['current_value', 'value', 'amount'])
        if not col_comparative:
            col_comparative = _find_column(df.columns, ['comparative_value', 'prior', 'comparative'])
            
        logger.info(
            f"Statement normalization columns: line_item='{col_line_item}', note='{col_note_ref}', "
            f"current='{col_current}', comparative='{col_comparative}', "
            f"discovered_periods={discovered_periods}"
        )
        
        inferred_section = "Detail"
        
        for idx, row in df.iterrows():
            line_id = str(uuid4())
            try:
                # Line item
                line_item_val = ""
                if col_line_item and pd.notna(row[col_line_item]):
                    line_item_val = str(row[col_line_item]).strip()
                    
                if not line_item_val or line_item_val == 'nan' or len(line_item_val) < 2:
                    continue
                    
                # Check if this row is a section/hierarchy row (has line item but no values in any discovered period columns)
                has_values = False
                for col in discovered_periods:
                    if pd.notna(row[col]) and str(row[col]).strip() not in ['', '-', '—', '--']:
                        try:
                            val = parse_financial_amount(row[col])
                            if val != Decimal('0.00'):
                                has_values = True
                                break
                        except:
                            pass
                            
                if not discovered_periods:
                    for col in [col_current, col_comparative]:
                        if col and pd.notna(row[col]) and str(row[col]).strip() not in ['', '-', '—', '--']:
                            try:
                                val = parse_financial_amount(row[col])
                                if val != Decimal('0.00'):
                                    has_values = True
                                    break
                            except:
                                pass
                                
                if not has_values:
                    # Update inferred structural context from hierarchy section row
                    inferred_section = line_item_val
                    continue
                    
                # Section
                statement_type = str(row.get('statement_type', 'General Statement')).strip()
                row_section = str(row.get('section', '')).strip()
                if not row_section or row_section == 'Detail':
                    section = inferred_section
                else:
                    section = row_section
                    inferred_section = row_section
                
                # Resilient Line Item Taxonomy Standardization
                raw_line_item = line_item_val
                canonical_line_item = line_item_val
                
                stmt_upper = statement_type.upper()
                family_key = None
                if "POSITION" in stmt_upper or "CONDITION" in stmt_upper or "BALANCE" in stmt_upper or "ASSETS" in stmt_upper:
                    family_key = "financial_position"
                elif "OPERATIONS" in stmt_upper or "REVENUE" in stmt_upper or "INCOME" in stmt_upper:
                    family_key = "operations"
                    
                sec_upper = section.upper()
                section_key = None
                if family_key == "financial_position":
                    if "ASSET" in sec_upper:
                        section_key = "assets"
                    elif "LIABILIT" in sec_upper or "PAYABLE" in sec_upper or "EQUITY" in sec_upper or "DEBT" in sec_upper:
                        section_key = "liabilities"
                elif family_key == "operations":
                    if "REVENUE" in sec_upper or "INCOME" in sec_upper or "GRANT" in sec_upper:
                        section_key = "revenues"
                    elif "EXPENSE" in sec_upper or "COST" in sec_upper or "AMORTIZ" in sec_upper:
                        section_key = "expenses"
                        
                if family_key and section_key and family_key in taxonomy and section_key in taxonomy[family_key]:
                    taxons = taxonomy[family_key][section_key]
                    line_clean = line_item_val.strip().lower()
                    line_clean_stripped = re.sub(r'\[.*?\]|\(.*?\)', '', line_clean).strip()
                    
                    matched_taxon = None
                    for taxon in taxons:
                        canon = taxon['canonical'].strip().lower()
                        aliases = [a.strip().lower() for a in taxon.get('aliases', [])]
                        if line_clean == canon or line_clean_stripped == canon or any(line_clean == a or line_clean_stripped == a for a in aliases):
                            matched_taxon = taxon['canonical']
                            break
                    if matched_taxon:
                        canonical_line_item = matched_taxon
                
                # Note Ref
                note_ref = None
                if col_note_ref and pd.notna(row[col_note_ref]):
                    note_ref = str(row[col_note_ref]).strip()
                    
                # Current Value Normalization
                current_val_raw = Decimal('0.00')
                if col_current and pd.notna(row[col_current]):
                    current_val_raw = parse_financial_amount(row[col_current])
                current_val = current_val_raw * scale_multiplier
                    
                # Comparative Value Normalization
                comparative_val_raw = None
                if col_comparative and pd.notna(row[col_comparative]):
                    comparative_val_raw = parse_financial_amount(row[col_comparative])
                comparative_val = comparative_val_raw * scale_multiplier if comparative_val_raw is not None else None
                    
                # Populate period_values dict
                period_values = {}
                raw_period_values = {}
                for col in discovered_periods:
                    if pd.notna(row[col]) and str(row[col]).strip() not in ['', '-', '—', '--']:
                        try:
                            raw_val = parse_financial_amount(row[col])
                        except:
                            raw_val = Decimal('0.00')
                    else:
                        raw_val = Decimal('0.00')
                    raw_period_values[col] = raw_val
                    period_values[col] = raw_val * scale_multiplier
                        
                # Row type detection (preserves summary rows)
                line_upper = line_item_val.upper()
                summary_keywords = ["TOTAL", "SUBTOTAL", "BALANCE, ", "INCREASE IN", "DECREASE IN", "SURPLUS", "DEFICIT", "ACCUMULATED", "NET DEBT"]
                is_summary = any(k in line_upper for k in summary_keywords)
                row_type = 'summary' if is_summary else 'detail'
                
                # Audit Trail Fields
                source_row = None
                if '_source_row' in df.columns and pd.notna(row['_source_row']):
                    try:
                        source_row = int(row['_source_row'])
                    except:
                        pass
                        
                mapping_trace = None
                if '_mapping_trace' in df.columns and pd.notna(row['_mapping_trace']):
                    mapping_trace = str(row['_mapping_trace'])
                    
                extraction_timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                
                line = CanonicalStatementLine(
                    line_id=line_id,
                    source_file=source_file,
                    statement_type=statement_type,
                    section=section,
                    line_item=line_item_val,
                    note_reference=note_ref,
                    current_value=current_val,
                    comparative_value=comparative_val,
                    period_values=period_values,
                    scale_multiplier=scale_multiplier,
                    canonical_line_item=canonical_line_item,
                    raw_line_item=raw_line_item,
                    raw_current_value=current_val_raw,
                    raw_comparative_value=comparative_val_raw,
                    raw_period_values=raw_period_values,
                    row_type=row_type,
                    _source_row=source_row,
                    _extraction_timestamp=extraction_timestamp,
                    _mapping_trace=mapping_trace
                )
                lines.append(line)
                
            except Exception as e:
                exceptions.append({
                    'source_file': source_file,
                    'transaction_id': line_id,
                    'row_index': idx,
                    'exception_reason': f"Statement Normalization error: {str(e)}",
                    'row_data': row.to_dict() if isinstance(row, pd.Series) else str(row)
                })
                
        logger.info(f"Normalized {len(lines)} statement lines from {source_file}")
        return lines, exceptions

    @staticmethod
    def statement_lines_to_dataframe(lines: List) -> pd.DataFrame:
        """
        Convert a list of CanonicalStatementLine objects to a DataFrame.
        """
        data = []
        for ln in lines:
            row_dict = {
                'line_id': ln.line_id,
                'source_file': ln.source_file,
                'statement_type': ln.statement_type,
                'section': ln.section,
                'line_item': ln.line_item,
                'note_reference': ln.note_reference,
                'current_value': ln.current_value,
                'comparative_value': ln.comparative_value,
                'scale_multiplier': ln.scale_multiplier,
                'canonical_line_item': ln.canonical_line_item,
                'raw_line_item': ln.raw_line_item,
                'raw_current_value': ln.raw_current_value,
                'raw_comparative_value': ln.raw_comparative_value,
                'row_type': ln.row_type,
                'cleared_status': ln.cleared_status,
                'cleared_by': ln.cleared_by,
                'cleared_date': ln.cleared_date,
                '_source_row': ln._source_row,
                '_extraction_timestamp': ln._extraction_timestamp,
                '_mapping_trace': ln._mapping_trace
            }
            if hasattr(ln, 'period_values') and ln.period_values:
                for k, v in ln.period_values.items():
                    row_dict[k] = v
            if hasattr(ln, 'raw_period_values') and ln.raw_period_values:
                for k, v in ln.raw_period_values.items():
                    row_dict[f"raw_{k}"] = v
            data.append(row_dict)
        return pd.DataFrame(data)
