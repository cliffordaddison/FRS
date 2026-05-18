"""
Data models for the Financial Reconciliation System.
Defines canonical data structures for transactions, statement lines, and summaries.
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from uuid import uuid4
from typing import Optional


# =====================================================================
# UNIFIED RECONCILIATION STATUS CONSTANTS (Comment 5)
# =====================================================================
STATUS_OUTSTANDING = "Outstanding"
STATUS_CLEARED_EXACT = "Cleared - Exact Match"
STATUS_CLEARED_MINOR = "Cleared - Minor Variance"
STATUS_CLEARED_TIMING = "Cleared - Timing/Value Variance"
STATUS_DUPLICATE_SAME = "Duplicate - Same File"
STATUS_DUPLICATE_CLEARED = "Duplicate - Already Cleared"


@dataclass
class CanonicalTransaction:
    """
    Canonical representation of a single transaction.
    All transactions are normalized to this schema.
    """
    
    transaction_id: str = field(default_factory=lambda: str(uuid4()))
    source_file: str = ""
    transaction_date: Optional[date] = None
    description: str = ""
    debit_amount: Decimal = Decimal("0.00")
    credit_amount: Decimal = Decimal("0.00")
    net_amount: Decimal = Decimal("0.00")
    running_balance: Optional[Decimal] = None
    reference: Optional[str] = None
    row_type: str = "detail"  # "detail" or "summary"
    confidence: float = 1.0
    is_duplicate_flag: bool = False
    exception_reason: Optional[str] = None  # If null row, why?
    
    # Audit trail fields
    _source_row: Optional[int] = None
    _extraction_timestamp: Optional[str] = None
    _mapping_trace: Optional[str] = None
    
    # Traceability fields for sequential ticking
    cleared_status: str = STATUS_OUTSTANDING
    cleared_by: Optional[str] = None  # Will store the source_file that cleared this master row
    cleared_date: Optional[str] = None # Will store the date of clearing
    
    def __post_init__(self):
        """Validate and auto-compute net amount if needed."""
        if self.net_amount == Decimal("0.00"):
            self.net_amount = self.credit_amount - self.debit_amount


@dataclass
class CanonicalStatementLine:
    """
    Canonical representation of a single line item in an annual financial statement.
    Used for Statement Mode where transactions do not have transaction dates.
    """
    
    line_id: str = field(default_factory=lambda: str(uuid4()))
    source_file: str = ""
    statement_type: str = ""      # e.g., "Financial Position", "Operations", "Cash Flows"
    section: str = ""             # e.g., "Cash provided by operating activities"
    line_item: str = ""           # e.g., "Annual surplus", "Cash and cash equivalents"
    note_reference: Optional[str] = None # e.g., "Note 28" or "28"
    current_value: Decimal = Decimal("0.00")
    comparative_value: Optional[Decimal] = None
    period_values: dict = field(default_factory=dict)  # Stores all dynamic period columns (Budget, Restated, etc.)
    row_type: str = "detail"      # "detail" or "summary" (for totals/subtotals)
    confidence: float = 1.0
    is_duplicate_flag: bool = False
    exception_reason: Optional[str] = None
    
    # Scale and Taxonomy Fields
    scale_multiplier: int = 1
    canonical_line_item: str = ""
    raw_line_item: str = ""
    raw_current_value: Decimal = Decimal("0.00")
    raw_comparative_value: Optional[Decimal] = None
    raw_period_values: dict = field(default_factory=dict)
    
    # Audit trail fields
    _source_row: Optional[int] = None
    _extraction_timestamp: Optional[str] = None
    _mapping_trace: Optional[str] = None
    
    # Traceability fields for sequential ticking
    cleared_status: str = STATUS_OUTSTANDING
    cleared_by: Optional[str] = None  # Will store the source_file that cleared this master row
    cleared_date: Optional[str] = None # Will store the date of clearing


@dataclass
class CanonicalSummary:
    """
    Summary-level data extracted from statement (if available).
    Used for balance validation.
    """
    
    source_file: str = ""
    opening_balance: Optional[Decimal] = None
    closing_balance: Optional[Decimal] = None
    total_debits: Decimal = Decimal("0.00")
    total_credits: Decimal = Decimal("0.00")
    period_start: Optional[date] = None
    period_end: Optional[date] = None


@dataclass
class ReconciliationMatch:
    """
    Result of comparing a master transaction or statement line against consolidated sources.
    """
    
    master_id: str
    source_id: Optional[str] = None
    match_status: str = STATUS_OUTSTANDING
    match_tier: int = 0  # 1 (exact), 2 (fuzzy), 3 (tolerance), 0 (unmatched)
    amount_delta: Decimal = Decimal("0.00")
    date_delta: int = 0  # days (or 0 for statement lines)
    description_similarity: float = 0.0  # 0-100
    notes: str = ""
