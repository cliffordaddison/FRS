"""
Amount Parser - Deterministically handles different decimal and thousands separators.
Shared logic across the cleaning and normalization stages to prevent blind commas removal.
"""

import logging
import re
from decimal import Decimal, InvalidOperation

logger = logging.getLogger(__name__)

def parse_financial_amount(val) -> Decimal:
    """
    Deterministically parses financial amounts handling both dot-decimal and comma-decimal formats.
    
    Args:
        val: The raw value to parse.
        
    Returns:
        Decimal representation of the amount.
        
    Raises:
        ValueError if the amount cannot be unambiguously parsed.
    """
    if val is None or val == '' or str(val).strip() == '' or str(val).strip() == '-':
        return Decimal('0.00')
        
    if isinstance(val, Decimal):
        return val
        
    if isinstance(val, (int, float)):
        return Decimal(str(val))
        
    val_str = str(val).strip()
    
    # Handle parentheses for negatives
    is_negative = val_str.startswith('(') and val_str.endswith(')')
    val_str = val_str.strip('()')
    
    # Check for trailing minus sign
    if val_str.endswith('-'):
        is_negative = True
        val_str = val_str[:-1].strip()
        
    # Remove currency symbols and spaces
    val_str = re.sub(r'[£€$¥₹R\s]', '', val_str)
    val_str = re.sub(r'(?i)(USD|EUR|GBP|ZAR|NGN|KES|INR|CAD|AUD)', '', val_str)
    
    if not val_str:
        return Decimal('0.00')
        
    # Determine the format based on dot and comma presence
    has_dot = '.' in val_str
    has_comma = ',' in val_str
    
    if has_dot and has_comma:
        # Both exist. The rightmost one is the decimal separator.
        last_dot_idx = val_str.rfind('.')
        last_comma_idx = val_str.rfind(',')
        
        if last_dot_idx > last_comma_idx:
            # Dot is decimal. E.g., 1,234.56
            val_str = val_str.replace(',', '')
        else:
            # Comma is decimal. E.g., 1.234,56
            val_str = val_str.replace('.', '').replace(',', '.')
    elif has_comma and not has_dot:
        # Only comma exists. Is it a thousands separator or a decimal?
        # Standard heuristic: if there are exactly 2 digits after the last comma, it's a decimal.
        parts = val_str.split(',')
        if len(parts[-1]) == 2:
            # e.g., 100,50 -> 100.50
            val_str = val_str.replace(',', '.')
        elif len(parts[-1]) == 3:
            # e.g., 1,000 -> 1000
            val_str = val_str.replace(',', '')
        else:
            raise ValueError(f"Ambiguous comma usage in amount: {val}")
    elif has_dot and not has_comma:
        # Only dot exists. Could be standard 100.50, or 1.000.
        # If it has multiple dots, they are thousands separators.
        if val_str.count('.') > 1:
            val_str = val_str.replace('.', '')
        else:
            parts = val_str.split('.')
            if len(parts[-1]) == 3:
                raise ValueError(f"Ambiguous dot usage in amount: {val}")

    try:
        amount = Decimal(val_str)
        if is_negative:
            amount = -amount
        return amount
    except (InvalidOperation, ValueError) as e:
        logger.warning(f"Ambiguous or invalid amount format: '{val}' -> '{val_str}'")
        raise ValueError(f"Cannot parse amount: {val}") from e
