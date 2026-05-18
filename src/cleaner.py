"""
Data Cleaner - Sequential filter chain to clean and normalize data.
Handles noise removal, amount parsing, date parsing, and duplicate detection.

Uses the same expanded keyword matching as normalizer.py to handle
all common financial column name variations.
"""

import logging
import re
from decimal import Decimal, InvalidOperation
from datetime import datetime
import pandas as pd
import numpy as np

from amount_parser import parse_financial_amount

logger = logging.getLogger(__name__)


# -------------------------------------------------------------------
# COLUMN KEYWORD LISTS
# Same keywords as normalizer.py — keeps detection consistent
# -------------------------------------------------------------------

DATE_KEYWORDS = ['date', 'dt', 'posting', 'value date', 'txn date',
                 'transaction date', 'entry date', 'effective']

DESCRIPTION_KEYWORDS = ['description', 'desc', 'narration', 'particulars',
                        'details', 'memo', 'payee', 'remarks', 'narrative',
                        'gl description']

DEBIT_KEYWORDS = ['debit', 'dr', 'withdrawal', 'withdrawals',
                  'payment', 'outflow', 'paid', 'dr amount',
                  'debit amount', 'money out']

CREDIT_KEYWORDS = ['credit', 'cr', 'deposit', 'deposits',
                   'receipt', 'inflow', 'received', 'cr amount',
                   'credit amount', 'money in']

AMOUNT_KEYWORDS = ['net_amount', 'amount', 'value', 'total',
                   'sum', 'net', 'transaction amount']

BALANCE_KEYWORDS = ['balance', 'bal', 'closing', 'running',
                    'running balance', 'closing balance', 'ledger balance']


def _find_cols(columns: list, keywords: list, exclude: list = None) -> list:
    """Find ALL columns matching any keyword.
    Uses word-boundary matching for short keywords (<=3 chars)
    to avoid false positives like 'dr' matching 'description'.
    """
    import re
    exclude_lower = set(c.lower().strip() for c in (exclude or []))
    result = []
    for col in columns:
        col_lower = col.lower().strip()
        if col_lower in exclude_lower:
            continue
        for kw in keywords:
            kw_lower = kw.lower().strip()
            if len(kw_lower) <= 3:
                # Short keyword: word boundary match
                if re.search(r'\b' + re.escape(kw_lower) + r'\b', col_lower):
                    if col not in result:
                        result.append(col)
                    break
            else:
                # Longer keyword: substring match is safe
                if kw_lower in col_lower:
                    if col not in result:
                        result.append(col)
                    break
    return result


def _find_col(columns: list, keywords: list, exclude: list = None):
    """Find FIRST column matching any keyword."""
    cols = _find_cols(columns, keywords, exclude)
    return cols[0] if cols else None


class Cleaner:
    """
    Applies a sequence of cleaning transformations to extracted data.
    Each method returns a cleaned DataFrame.
    """
    
    @staticmethod
    def remove_noise_rows(df: pd.DataFrame) -> pd.DataFrame:
        """
        Remove or tag noise rows.
        - Drop rows where key columns (date + amount) are empty
        - Tag summary rows (don't drop): "Total", "Opening Balance", etc.
        
        Args:
            df: Input DataFrame
            
        Returns:
            Cleaned DataFrame with noise rows removed or tagged
        """
        
        df = df.copy()
        columns = df.columns.tolist()
        
        # Identify key columns using expanded keywords
        date_cols = _find_cols(columns, DATE_KEYWORDS)
        amount_cols = (_find_cols(columns, DEBIT_KEYWORDS) +
                      _find_cols(columns, CREDIT_KEYWORDS) +
                      _find_cols(columns, AMOUNT_KEYWORDS) +
                      _find_cols(columns, BALANCE_KEYWORDS))
        # Remove duplicates while preserving order
        amount_cols = list(dict.fromkeys(amount_cols))
        
        # Create a row_type column if it doesn't exist
        if 'row_type' not in df.columns:
            df['row_type'] = 'detail'
        
        # Mark summary rows
        summary_patterns = [
            r'(?i)^total',
            r'(?i)opening\s+balance',
            r'(?i)closing\s+balance',
            r'(?i)page\s+\d+',
            r'(?i)^subtotal',
            r'(?i)^grand\s+total'
        ]
        
        for idx, row in df.iterrows():
            row_text = str(row).upper()
            for pattern in summary_patterns:
                if re.search(pattern, row_text):
                    df.at[idx, 'row_type'] = 'summary'
                    break
        
        # Drop rows where all key columns are empty
        if date_cols and amount_cols:
            empty_mask = True
            for col in date_cols + amount_cols:
                if col in df.columns:
                    empty_mask &= df[col].isna() | (df[col].astype(str).str.strip() == '')
            
            dropped_count = empty_mask.sum()
            if dropped_count > 0:
                logger.info(f"Removed {dropped_count} noise rows")
            
            df = df[~empty_mask].reset_index(drop=True)
        
        return df
    
    @staticmethod
    def parse_amounts(df: pd.DataFrame) -> pd.DataFrame:
        """
        Clean and parse amount columns.
        - Strip currency symbols
        - Handle comma/space thousands separators
        - Convert (1,234.56) to -1234.56
        - Convert to Decimal
        
        Args:
            df: Input DataFrame
            
        Returns:
            DataFrame with parsed amounts as Decimal
        """
        
        df = df.copy()
        columns = df.columns.tolist()
        
        # Find amount columns using expanded keywords
        amount_cols = (_find_cols(columns, DEBIT_KEYWORDS) +
                      _find_cols(columns, CREDIT_KEYWORDS) +
                      _find_cols(columns, AMOUNT_KEYWORDS) +
                      _find_cols(columns, BALANCE_KEYWORDS))
        # Remove duplicates
        amount_cols = list(dict.fromkeys(amount_cols))
        
        for col in amount_cols:
            if col not in df.columns:
                continue
            
            def parse_amount_safe(val):
                try:
                    return parse_financial_amount(val)
                except ValueError as e:
                    logger.warning(f"Failed to parse amount in cleaner: {e}")
                    return val # Return original so normalizer can catch exception
            
            df[col] = df[col].apply(parse_amount_safe)
        
        logger.info(f"Parsed {len(amount_cols)} amount column(s)")
        return df
    
    @staticmethod
    def parse_dates(df: pd.DataFrame) -> pd.DataFrame:
        """
        Parse date columns using multiple format attempts.
        
        Args:
            df: Input DataFrame
            
        Returns:
            DataFrame with parsed dates
        """
        
        df = df.copy()
        columns = df.columns.tolist()
        
        # Find date columns using expanded keywords
        date_cols = _find_cols(columns, DATE_KEYWORDS)
        
        for col in date_cols:
            if col not in df.columns:
                continue
            
            # Try pandas.to_datetime with multiple formats
            try:
                df[col] = pd.to_datetime(df[col], dayfirst=True, errors='coerce')
            except Exception as e:
                logger.warning(f"Error parsing dates in column '{col}': {e}")
        
        logger.info(f"Parsed {len(date_cols)} date column(s)")
        return df
    
    @staticmethod
    def derive_net_amount(df: pd.DataFrame) -> pd.DataFrame:
        """
        Compute net amount if debit/credit columns exist.
        If single amount column, use as-is.
        
        Args:
            df: Input DataFrame
            
        Returns:
            DataFrame with net_amount column
        """
        
        df = df.copy()
        columns = df.columns.tolist()
        
        # Removed unconditional creation of 'net_amount' column
        # It will only be created if we can populate it.
        
        # Find description first, then exclude it from debit/credit
        desc_col = _find_col(columns, DESCRIPTION_KEYWORDS)
        exclude = [desc_col] if desc_col else []
        
        debit_col = _find_col(columns, DEBIT_KEYWORDS, exclude=exclude)
        credit_col = _find_col(columns, CREDIT_KEYWORDS, exclude=exclude + ([debit_col] if debit_col else []))
        
        if debit_col and credit_col:
            df['net_amount'] = Decimal('0.00')
            # Compute net = credit - debit
            for idx, row in df.iterrows():
                debit = row[debit_col] if pd.notna(row[debit_col]) else Decimal('0.00')
                credit = row[credit_col] if pd.notna(row[credit_col]) else Decimal('0.00')
                
                if not isinstance(debit, Decimal):
                    try:
                        debit = parse_financial_amount(debit)
                    except ValueError:
                        pass
                
                if not isinstance(credit, Decimal):
                    try:
                        credit = parse_financial_amount(credit)
                    except ValueError:
                        pass
                
                if isinstance(debit, Decimal) and isinstance(credit, Decimal):
                    df.at[idx, 'net_amount'] = credit - debit
                else:
                    df.at[idx, 'net_amount'] = debit if not isinstance(debit, Decimal) else credit
            
            logger.info(f"Computed net_amount from '{debit_col}' and '{credit_col}'")
        
        else:
            # Try single amount column
            amount_col = _find_col(columns, AMOUNT_KEYWORDS)
            if amount_col and amount_col != 'net_amount':
                df['net_amount'] = Decimal('0.00')
                for idx, row in df.iterrows():
                    amt = row[amount_col]
                    if isinstance(amt, Decimal):
                        df.at[idx, 'net_amount'] = amt
                    elif pd.notna(amt):
                        try:
                            df.at[idx, 'net_amount'] = parse_financial_amount(amt)
                        except ValueError:
                            df.at[idx, 'net_amount'] = amt # Let normalizer catch it
                
                logger.info(f"Using '{amount_col}' as net_amount")
        
        return df
    
    @staticmethod
    def flag_duplicates(df: pd.DataFrame) -> pd.DataFrame:
        """
        Within a single statement, flag duplicate rows.
        Duplicates: same (date, net_amount, description[:20])
        Do NOT drop -- just set is_duplicate_flag column.
        
        Args:
            df: Input DataFrame
            
        Returns:
            DataFrame with is_duplicate_flag column
        """
        
        df = df.copy()
        columns = df.columns.tolist()
        
        if 'is_duplicate_flag' not in df.columns:
            df['is_duplicate_flag'] = False
        
        # Find columns using expanded keywords
        date_col = _find_col(columns, DATE_KEYWORDS)
        desc_col = _find_col(columns, DESCRIPTION_KEYWORDS)
        amount_col = 'net_amount' if 'net_amount' in df.columns else _find_col(columns, AMOUNT_KEYWORDS)
        
        if date_col and desc_col and amount_col and amount_col in df.columns:
            # Create duplicate key
            df['_dup_key'] = (
                df[date_col].astype(str) + '|' +
                df[desc_col].astype(str).str[:20] + '|' +
                df[amount_col].astype(str)
            )
            
            # Mark duplicates (keep first occurrence, mark rest)
            for key, group in df.groupby('_dup_key'):
                if len(group) > 1:
                    # Mark all but first as duplicate
                    group_indices = group.index.tolist()
                    for dup_idx in group_indices[1:]:
                        df.at[dup_idx, 'is_duplicate_flag'] = True
            
            df = df.drop(columns=['_dup_key'])
            duplicate_count = df['is_duplicate_flag'].sum()
            
            if duplicate_count > 0:
                logger.info(f"Flagged {duplicate_count} potential duplicate rows")
        
        return df
    
    @staticmethod
    def apply_all(df: pd.DataFrame) -> pd.DataFrame:
        """
        Apply all cleaning transformations in sequence.
        
        Args:
            df: Input DataFrame
            
        Returns:
            Fully cleaned DataFrame
        """
        
        logger.info("Starting data cleaning pipeline...")
        
        df = Cleaner.remove_noise_rows(df)
        df = Cleaner.parse_amounts(df)
        df = Cleaner.parse_dates(df)
        df = Cleaner.derive_net_amount(df)
        df = Cleaner.flag_duplicates(df)
        
        logger.info(f"Cleaning complete. {len(df)} rows remaining.")
        return df
