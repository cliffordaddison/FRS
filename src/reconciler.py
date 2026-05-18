"""
Data Reconciler - Matches a single source statement against the master ledger.
Implements sequential ticking: master rows are marked as 'Cleared' and 
skipped in subsequent runs.
"""

import logging
from typing import List, Dict, Tuple
from decimal import Decimal
from datetime import date, datetime
import pandas as pd
from rapidfuzz import fuzz

from models import ReconciliationMatch

logger = logging.getLogger(__name__)


class Reconciler:
    """
    Reconciles a source statement against the master ledger.
    Uses sequential ticking to clear items off the master.
    """
    
    @staticmethod
    def reconcile_source(
        source_df: pd.DataFrame,
        master_df: pd.DataFrame,
        source_name: str,
        date_tolerance_days: int = 2,
        amount_tolerance_pct: float = 0.01,
        description_threshold: int = 80
    ) -> Tuple[List[ReconciliationMatch], pd.DataFrame, List[Dict]]:
        """
        Match a single source's transactions against uncleared master rows.
        Updates master_df in-place with clearance status.
        
        Args:
            source_df: DataFrame of source transactions
            master_df: DataFrame of master ledger (with state)
            source_name: Name of the institution/file
            date_tolerance_days: Date tolerance in days
            amount_tolerance_pct: Amount tolerance as decimal
            description_threshold: Fuzzy match threshold for descriptions
            
        Returns:
            (list of matches for this source, updated master_df, list of cross-source duplicates)
        """
        
        matches = []
        matched_source_indices = set()
        
        # Pre-identify same-file duplicates (already flagged in Cleaner)
        if 'is_duplicate_flag' in source_df.columns:
            for s_idx, source_row in source_df.iterrows():
                if source_row.get('is_duplicate_flag') == True:
                    match = ReconciliationMatch(
                        master_id="",
                        source_id=str(s_idx),
                        match_status="Duplicate - Same File",
                        match_tier=0
                    )
                    matches.append(match)
                    matched_source_indices.add(s_idx)
        
        # Ensure tracking columns exist in master
        if 'cleared_status' not in master_df.columns:
            master_df['cleared_status'] = 'Outstanding'
        if 'cleared_by' not in master_df.columns:
            master_df['cleared_by'] = None
        if 'cleared_date' not in master_df.columns:
            master_df['cleared_date'] = None
            
        uncleared_master_count = (master_df['cleared_status'] == 'Outstanding').sum()
        logger.info(f"Reconciling {source_name}: {len(source_df)} items against {uncleared_master_count} uncleared master items")
        
        # Ensure date columns are datetime for comparison
        if 'transaction_date' in source_df.columns:
            source_df['transaction_date'] = pd.to_datetime(source_df['transaction_date'], errors='coerce')
        if 'transaction_date' in master_df.columns:
            master_df['transaction_date'] = pd.to_datetime(master_df['transaction_date'], errors='coerce')
            
        today_str = datetime.now().strftime('%Y-%m-%d')
        
        def mark_cleared(m_idx: int, s_idx: int, status: str, tier: int, amt_delta: Decimal, date_delta: int, sim: float):
            master_df.at[m_idx, 'cleared_status'] = status
            master_df.at[m_idx, 'cleared_by'] = source_name
            master_df.at[m_idx, 'cleared_date'] = today_str
            
            match = ReconciliationMatch(
                master_id=str(m_idx),
                source_id=str(s_idx),
                match_status=status,
                match_tier=tier,
                amount_delta=amt_delta,
                date_delta=date_delta,
                description_similarity=sim
            )
            matches.append(match)
            matched_source_indices.add(s_idx)

        # ---------------------------------------------------------
        # Tier 1: Exact Match (date + amount + reference)
        # ---------------------------------------------------------
        tier1_count = 0
        for m_idx, master_row in master_df.iterrows():
            if master_row.get('cleared_status') != 'Outstanding':
                continue
            
            master_date = master_row.get('transaction_date')
            master_amount = master_row.get('net_amount')
            if isinstance(master_amount, float):
                master_amount = Decimal(str(master_amount))
            master_ref = str(master_row.get('reference', '')).strip() if pd.notna(master_row.get('reference')) else None
            
            if not master_ref:
                continue
                
            for s_idx, source_row in source_df.iterrows():
                if s_idx in matched_source_indices:
                    continue
                    
                source_date = source_row.get('transaction_date')
                source_amount = source_row.get('net_amount')
                if isinstance(source_amount, float):
                    source_amount = Decimal(str(source_amount))
                source_ref = str(source_row.get('reference', '')).strip() if pd.notna(source_row.get('reference')) else None
                
                if not source_ref:
                    continue
                    
                if master_date == source_date and abs(master_amount - source_amount) < Decimal('0.01') and master_ref == source_ref:
                    mark_cleared(m_idx, s_idx, 'Cleared - Exact Match', 1, Decimal('0'), 0, 100.0)
                    tier1_count += 1
                    break

        # ---------------------------------------------------------
        # Tier 2: Match - Description Variance (amount exact + date tol + desc fuzzy)
        # ---------------------------------------------------------
        tier2_count = 0
        for m_idx, master_row in master_df.iterrows():
            if master_row.get('cleared_status') != 'Outstanding':
                continue
                
            master_date = master_row.get('transaction_date')
            master_amount = master_row.get('net_amount')
            if isinstance(master_amount, float):
                master_amount = Decimal(str(master_amount))
            master_desc = str(master_row.get('description', '')).upper()
            
            best_match = None
            best_similarity = 0
            
            for s_idx, source_row in source_df.iterrows():
                if s_idx in matched_source_indices:
                    continue
                    
                source_date = source_row.get('transaction_date')
                source_amount = source_row.get('net_amount')
                if isinstance(source_amount, float):
                    source_amount = Decimal(str(source_amount))
                source_desc = str(source_row.get('description', '')).upper()
                
                # Safe date difference calculation
                try:
                    date_diff = abs((pd.Timestamp(master_date) - pd.Timestamp(source_date)).days)
                except:
                    date_diff = 999
                    
                if abs(master_amount - source_amount) < Decimal('0.01') and date_diff <= date_tolerance_days:
                    similarity = fuzz.ratio(master_desc, source_desc)
                    if similarity >= description_threshold and similarity > best_similarity:
                        best_similarity = similarity
                        best_match = (s_idx, date_diff, similarity)
                        
            if best_match:
                s_idx, date_delta, similarity = best_match
                mark_cleared(m_idx, s_idx, 'Cleared - Description Variance', 2, Decimal('0'), date_delta, similarity)
                tier2_count += 1

        # ---------------------------------------------------------
        # Tier 3: Match - Timing/Value Variance (amount tol + date tol)
        # ---------------------------------------------------------
        # Calculate tolerance per pair being compared, using the actual
        # transaction amounts in the pair to derive tolerance
        tier3_count = 0
        
        for m_idx, master_row in master_df.iterrows():
            if master_row.get('cleared_status') != 'Outstanding':
                continue
                
            master_date = master_row.get('transaction_date')
            master_amount = master_row.get('net_amount')
            if isinstance(master_amount, float):
                master_amount = Decimal(str(master_amount))
            
            best_match = None
            best_diff = Decimal('inf')
            
            for s_idx, source_row in source_df.iterrows():
                if s_idx in matched_source_indices:
                    continue
                    
                source_date = source_row.get('transaction_date')
                source_amount = source_row.get('net_amount')
                if isinstance(source_amount, float):
                    source_amount = Decimal(str(source_amount))
                
                # Calculate pair-specific tolerance based on the actual amounts
                # Use the larger of the two amounts as the basis for percentage
                pair_basis = max(abs(master_amount), abs(source_amount))
                if pair_basis == 0:
                    pair_basis = Decimal('0.01')  # Avoid division by zero
                pair_tolerance = pair_basis * Decimal(str(amount_tolerance_pct))
                
                amount_diff = abs(master_amount - source_amount)
                try:
                    date_diff = abs((pd.Timestamp(master_date) - pd.Timestamp(source_date)).days)
                except:
                    date_diff = 999
                    
                if amount_diff <= pair_tolerance and date_diff <= date_tolerance_days:
                    if amount_diff < best_diff:
                        best_diff = amount_diff
                        best_match = (s_idx, date_diff)
                        
            if best_match:
                s_idx, date_delta = best_match
                source_amount = source_df.loc[s_idx, 'net_amount']
                if isinstance(source_amount, float):
                    source_amount = Decimal(str(source_amount))
                amount_delta = master_amount - source_amount
                mark_cleared(m_idx, s_idx, 'Cleared - Timing/Value Variance', 3, amount_delta, date_delta, 0.0)
                tier3_count += 1
                
        cross_source_duplicates = []
        
        # Handle outstanding source items and detect cross-source duplicates
        for s_idx, source_row in source_df.iterrows():
            if s_idx not in matched_source_indices:
                source_date = source_row.get('transaction_date')
                source_amount = source_row.get('net_amount')
                if isinstance(source_amount, float):
                    source_amount = Decimal(str(source_amount))
                source_ref = str(source_row.get('reference', '')).strip() if pd.notna(source_row.get('reference')) else None
                source_desc = str(source_row.get('description', '')).upper()
                
                is_duplicate = False
                matched_m_idx = ""
                
                # Check against already-cleared master items
                for m_idx, master_row in master_df.iterrows():
                    if master_row.get('cleared_status') == 'Outstanding':
                        continue
                        
                    master_date = master_row.get('transaction_date')
                    master_amount = master_row.get('net_amount')
                    if isinstance(master_amount, float):
                        master_amount = Decimal(str(master_amount))
                    master_ref = str(master_row.get('reference', '')).strip() if pd.notna(master_row.get('reference')) else None
                    master_desc = str(master_row.get('description', '')).upper()
                    
                    match_found = False
                    
                    # Exact Match check
                    if master_ref and source_ref and master_date == source_date and abs(master_amount - source_amount) < Decimal('0.01') and master_ref == source_ref:
                        match_found = True
                    # Desc Variance Check
                    elif abs(master_amount - source_amount) < Decimal('0.01'):
                        try:
                            date_diff = abs((pd.Timestamp(master_date) - pd.Timestamp(source_date)).days)
                        except:
                            date_diff = 999
                        if date_diff <= date_tolerance_days:
                            similarity = fuzz.ratio(master_desc, source_desc)
                            if similarity >= description_threshold:
                                match_found = True
                    
                    if match_found:
                        is_duplicate = True
                        matched_m_idx = m_idx
                        cross_source_duplicates.append({
                            'source': source_name,
                            'original_clearing_source': master_row.get('cleared_by', 'Unknown'),
                            'transaction_id': source_row.get('transaction_id', ''),
                            'date': source_date,
                            'description': source_row.get('description', ''),
                            'amount': source_amount,
                            'master_matched_id': m_idx
                        })
                        break # Stop checking other master rows
                
                if is_duplicate:
                    match = ReconciliationMatch(
                        master_id=str(matched_m_idx),
                        source_id=str(s_idx),
                        match_status="Duplicate - Already Cleared",
                        match_tier=0
                    )
                    matches.append(match)
                else:
                    match = ReconciliationMatch(
                        master_id="",
                        source_id=str(s_idx),
                        match_status="Outstanding",
                        match_tier=0
                    )
                    matches.append(match)

        logger.info(f"{source_name} complete: {tier1_count} Exact, {tier2_count} Desc Var, {tier3_count} Val Var, {len(cross_source_duplicates)} Duplicates, {len(source_df) - len(matched_source_indices) - len(cross_source_duplicates)} Outstanding")
        
        return matches, master_df, cross_source_duplicates

    @staticmethod
    def reconcile_statement_lines(
        source_df: pd.DataFrame,
        master_df: pd.DataFrame,
        source_name: str,
        value_tolerance: Decimal = Decimal('1.00'),
        description_threshold: int = 80
    ) -> Tuple[List, pd.DataFrame, List[Dict]]:
        """
        Match source statement lines against master statement lines.
        Updates master_df in-place with clearance status.
        """
        from models import (
            STATUS_OUTSTANDING, STATUS_CLEARED_EXACT, STATUS_CLEARED_MINOR, 
            STATUS_CLEARED_TIMING, STATUS_DUPLICATE_SAME, STATUS_DUPLICATE_CLEARED
        )
        
        matches = []
        matched_source_indices = set()
        cross_source_duplicates = []
        
        # Ensure tracking columns exist in master
        if 'cleared_status' not in master_df.columns:
            master_df['cleared_status'] = STATUS_OUTSTANDING
        if 'cleared_by' not in master_df.columns:
            master_df['cleared_by'] = None
        if 'cleared_date' not in master_df.columns:
            master_df['cleared_date'] = None
            
        today_str = datetime.now().strftime('%Y-%m-%d')
        
        # Identify all extra period columns shared between source and master
        # Exclude standard_cols and all raw_ columns (used for audit display only, not for matching)
        standard_cols = {
            'cleared_status', 'cleared_by', 'cleared_date', 'statement_type', 
            'section', 'subsection', 'line_item', 'note_reference', 'current_value', 
            'comparative_value', 'row_type', 'confidence', 'is_duplicate_flag', 
            'exception_reason', 'line_id', 'source_file', '_source_row', 
            '_extraction_timestamp', '_mapping_trace', 'scale_multiplier',
            'canonical_line_item', 'raw_line_item', 'raw_current_value',
            'raw_comparative_value'
        }
        overlapping_periods = [
            col for col in source_df.columns 
            if col in master_df.columns and col not in standard_cols and not col.startswith('raw_')
        ]
        
        def get_dynamic_tolerance(m_row, s_row) -> Decimal:
            m_scale = Decimal(str(m_row.get('scale_multiplier', 1)))
            s_scale = Decimal(str(s_row.get('scale_multiplier', 1)))
            if m_scale != s_scale:
                return max(m_scale, s_scale) * Decimal('0.1')
            else:
                return value_tolerance * m_scale

        def overlapping_periods_match(source_row, master_row) -> bool:
            for col in overlapping_periods:
                s_val = source_row.get(col)
                m_val = master_row.get(col)
                if pd.notna(s_val) and pd.notna(m_val):
                    try:
                        s_dec = Decimal(str(s_val))
                        m_dec = Decimal(str(m_val))
                        m_scale = Decimal(str(master_row.get('scale_multiplier', 1)))
                        s_scale = Decimal(str(source_row.get('scale_multiplier', 1)))
                        if m_scale != s_scale:
                            tol = max(m_scale, s_scale) * Decimal('0.1')
                        else:
                            tol = Decimal('0.01')
                        if abs(s_dec - m_dec) > tol:
                            return False
                    except:
                        pass
            return True
        
        def mark_cleared(m_idx: int, s_idx: int, status: str, tier: int, amt_delta: Decimal, sim: float):
            master_df.at[m_idx, 'cleared_status'] = status
            master_df.at[m_idx, 'cleared_by'] = source_name
            master_df.at[m_idx, 'cleared_date'] = today_str
            
            match = ReconciliationMatch(
                master_id=str(m_idx),
                source_id=str(s_idx),
                match_status=status,
                match_tier=tier,
                amount_delta=amt_delta,
                date_delta=0,
                description_similarity=sim
            )
            matches.append(match)
            matched_source_indices.add(s_idx)
 
        def statement_types_align(s_type: str, m_type: str) -> bool:
            s_clean = str(s_type).strip().upper() if pd.notna(s_type) else ''
            m_clean = str(m_type).strip().upper() if pd.notna(m_type) else ''
            
            if not s_clean: s_clean = 'GENERAL STATEMENT'
            if not m_clean: m_clean = 'GENERAL STATEMENT'
            
            if s_clean == m_clean:
                return True
                
            aliases = [
                {"BALANCE SHEET", "FINANCIAL POSITION", "STATEMENT OF FINANCIAL POSITION", "GENERAL STATEMENT", "STATEMENT OF FINANCIAL CONDITION", "FINANCIAL CONDITION", "STATEMENT OF NET POSITION", "NET POSITION"},
                {"OPERATIONS", "STATEMENT OF OPERATIONS", "INCOME STATEMENT", "GENERAL STATEMENT", "SUMMARY OF REVENUES AND EXPENSES"},
                {"CASH FLOWS", "STATEMENT OF CASH FLOWS", "CASH FLOW", "GENERAL STATEMENT"},
            ]
            for group in aliases:
                if any(a in s_clean for a in group) and any(a in m_clean for a in group):
                    return True
            return False

        def sections_align(s_sec: str, m_sec: str, threshold: int = 80) -> bool:
            s_clean = str(s_sec).strip().upper() if pd.notna(s_sec) else ''
            m_clean = str(m_sec).strip().upper() if pd.notna(m_sec) else ''
            
            if s_clean in ['', 'DETAIL'] and m_clean in ['', 'DETAIL']:
                return True
                
            if s_clean == m_clean:
                return True
                
            if fuzz.ratio(s_clean, m_clean) >= threshold:
                return True
            return False

        def calculate_match_score(source_row, master_row, sim) -> float:
            score = float(sim)
            
            s_note = str(source_row.get('note_reference', '')).strip().upper() if pd.notna(source_row.get('note_reference')) else ''
            m_note = str(master_row.get('note_reference', '')).strip().upper() if pd.notna(master_row.get('note_reference')) else ''
            if s_note.startswith("NOTE"): s_note = s_note.replace("NOTE", "").strip()
            if m_note.startswith("NOTE"): m_note = m_note.replace("NOTE", "").strip()
            
            if s_note and m_note:
                if s_note == m_note:
                    score += 50.0
                else:
                    score -= 30.0
                    
            s_comp = source_row.get('comparative_value')
            m_comp = master_row.get('comparative_value')
            if pd.notna(s_comp) and pd.notna(m_comp):
                try:
                    s_comp_dec = Decimal(str(s_comp))
                    m_comp_dec = Decimal(str(m_comp))
                    if abs(s_comp_dec - m_comp_dec) < Decimal('0.01'):
                        score += 100.0
                    else:
                        score -= 50.0
                except:
                    pass
                    
            for col in overlapping_periods:
                s_val = source_row.get(col)
                m_val = master_row.get(col)
                if pd.notna(s_val) and pd.notna(m_val):
                    try:
                        s_dec = Decimal(str(s_val))
                        m_dec = Decimal(str(m_val))
                        if abs(s_dec - m_dec) < Decimal('0.01'):
                            score += 30.0
                        else:
                            score -= 100.0
                    except:
                        pass
                        
            return score

        logger.info(f"Reconciling statement lines for {source_name}: {len(source_df)} items")
        
        if 'is_duplicate_flag' in source_df.columns:
            for s_idx, source_row in source_df.iterrows():
                if source_row.get('is_duplicate_flag') == True:
                    match = ReconciliationMatch(
                        master_id="",
                        source_id=str(s_idx),
                        match_status=STATUS_DUPLICATE_SAME,
                        match_tier=0
                    )
                    matches.append(match)
                    matched_source_indices.add(s_idx)

        # TIER 1: Exact Matches (Description >= 95% OR Canonical Taxonomy Match AND Exact Values)
        tier1_count = 0
        for s_idx, source_row in source_df.iterrows():
            if s_idx in matched_source_indices:
                continue
                
            source_item = str(source_row.get('line_item', '')).upper().strip()
            source_curr = source_row.get('current_value')
            if isinstance(source_curr, float): source_curr = Decimal(str(source_curr))
            
            source_stmt = source_row.get('statement_type', '')
            source_sec = source_row.get('section', '')
            
            candidates = []
            for m_idx, master_row in master_df.iterrows():
                if master_row.get('cleared_status') != STATUS_OUTSTANDING:
                    continue
                    
                master_item = str(master_row.get('line_item', '')).upper().strip()
                master_curr = master_row.get('current_value')
                if isinstance(master_curr, float): master_curr = Decimal(str(master_curr))
                
                master_stmt = master_row.get('statement_type', '')
                master_sec = master_row.get('section', '')
                
                if not statement_types_align(source_stmt, master_stmt):
                    continue
                if not sections_align(source_sec, master_sec):
                    continue
                if not overlapping_periods_match(source_row, master_row):
                    continue
                    
                if abs(master_curr - source_curr) < Decimal('0.01'):
                    m_canonical = str(master_row.get('canonical_line_item', '')).strip().upper()
                    s_canonical = str(source_row.get('canonical_line_item', '')).strip().upper()
                    
                    if m_canonical and s_canonical and m_canonical == s_canonical:
                        score = calculate_match_score(source_row, master_row, 100.0)
                        candidates.append((m_idx, score, 100.0))
                    else:
                        sim = fuzz.ratio(master_item, source_item)
                        if sim >= 95:
                            score = calculate_match_score(source_row, master_row, sim)
                            candidates.append((m_idx, score, sim))
                        
            if candidates:
                candidates.sort(key=lambda x: x[1], reverse=True)
                best_m_idx, best_score, best_sim = candidates[0]
                mark_cleared(best_m_idx, s_idx, STATUS_CLEARED_EXACT, 1, Decimal('0.00'), best_sim)
                tier1_count += 1

        # TIER 2: Description Variances (Description fuzzy >= description_threshold OR Canonical Taxonomy Match AND Exact Values)
        tier2_count = 0
        for s_idx, source_row in source_df.iterrows():
            if s_idx in matched_source_indices:
                continue
                
            source_item = str(source_row.get('line_item', '')).upper().strip()
            source_curr = source_row.get('current_value')
            if isinstance(source_curr, float): source_curr = Decimal(str(source_curr))
            
            source_stmt = source_row.get('statement_type', '')
            source_sec = source_row.get('section', '')
            
            candidates = []
            for m_idx, master_row in master_df.iterrows():
                if master_row.get('cleared_status') != STATUS_OUTSTANDING:
                    continue
                    
                master_item = str(master_row.get('line_item', '')).upper().strip()
                master_curr = master_row.get('current_value')
                if isinstance(master_curr, float): master_curr = Decimal(str(master_curr))
                
                master_stmt = master_row.get('statement_type', '')
                master_sec = master_row.get('section', '')
                
                if not statement_types_align(source_stmt, master_stmt):
                    continue
                if not sections_align(source_sec, master_sec):
                    continue
                if not overlapping_periods_match(source_row, master_row):
                    continue
                    
                if abs(master_curr - source_curr) < Decimal('0.01'):
                    m_canonical = str(master_row.get('canonical_line_item', '')).strip().upper()
                    s_canonical = str(source_row.get('canonical_line_item', '')).strip().upper()
                    
                    if m_canonical and s_canonical and m_canonical == s_canonical:
                        score = calculate_match_score(source_row, master_row, 100.0)
                        candidates.append((m_idx, score, 100.0))
                    else:
                        sim = fuzz.ratio(master_item, source_item)
                        if sim >= description_threshold:
                            score = calculate_match_score(source_row, master_row, sim)
                            candidates.append((m_idx, score, sim))
                        
            if candidates:
                candidates.sort(key=lambda x: x[1], reverse=True)
                best_m_idx, best_score, best_sim = candidates[0]
                mark_cleared(best_m_idx, s_idx, STATUS_CLEARED_MINOR, 2, Decimal('0.00'), best_sim)
                tier2_count += 1

        # TIER 3: Timing/Value Variances (Description fuzzy >= description_threshold OR Canonical Taxonomy Match AND Value within tolerance)
        tier3_count = 0
        for s_idx, source_row in source_df.iterrows():
            if s_idx in matched_source_indices:
                continue
                
            source_item = str(source_row.get('line_item', '')).upper().strip()
            source_curr = source_row.get('current_value')
            if isinstance(source_curr, float): source_curr = Decimal(str(source_curr))
            
            source_stmt = source_row.get('statement_type', '')
            source_sec = source_row.get('section', '')
            
            candidates = []
            for m_idx, master_row in master_df.iterrows():
                if master_row.get('cleared_status') != STATUS_OUTSTANDING:
                    continue
                    
                master_item = str(master_row.get('line_item', '')).upper().strip()
                master_curr = master_row.get('current_value')
                if isinstance(master_curr, float): master_curr = Decimal(str(master_curr))
                
                master_stmt = master_row.get('statement_type', '')
                master_sec = master_row.get('section', '')
                
                if not statement_types_align(source_stmt, master_stmt):
                    continue
                if not sections_align(source_sec, master_sec):
                    continue
                if not overlapping_periods_match(source_row, master_row):
                    continue
                    
                delta = abs(master_curr - source_curr)
                dyn_tol = get_dynamic_tolerance(master_row, source_row)
                if delta <= dyn_tol:
                    m_canonical = str(master_row.get('canonical_line_item', '')).strip().upper()
                    s_canonical = str(source_row.get('canonical_line_item', '')).strip().upper()
                    
                    if m_canonical and s_canonical and m_canonical == s_canonical:
                        score = calculate_match_score(source_row, master_row, 100.0)
                        candidates.append((m_idx, score, 100.0, delta))
                    else:
                        sim = fuzz.ratio(master_item, source_item)
                        if sim >= description_threshold:
                            score = calculate_match_score(source_row, master_row, sim)
                            candidates.append((m_idx, score, sim, delta))
                        
            if candidates:
                candidates.sort(key=lambda x: x[1], reverse=True)
                best_m_idx, best_score, best_sim, best_delta = candidates[0]
                mark_cleared(best_m_idx, s_idx, STATUS_CLEARED_TIMING, 3, best_delta, best_sim)
                tier3_count += 1

        # Cross-Source Duplicate Check & Outstanding mark
        for s_idx, source_row in source_df.iterrows():
            if s_idx in matched_source_indices:
                continue
                
            source_item = str(source_row.get('line_item', '')).upper().strip()
            source_curr = source_row.get('current_value')
            if isinstance(source_curr, float): source_curr = Decimal(str(source_curr))
            
            source_stmt = source_row.get('statement_type', '')
            source_sec = source_row.get('section', '')
            
            is_dup = False
            matched_m_idx = None
            for m_idx, master_row in master_df.iterrows():
                if master_row.get('cleared_status') == STATUS_OUTSTANDING:
                    continue
                    
                master_item = str(master_row.get('line_item', '')).upper().strip()
                master_curr = master_row.get('current_value')
                if isinstance(master_curr, float): master_curr = Decimal(str(master_curr))
                
                master_stmt = master_row.get('statement_type', '')
                master_sec = master_row.get('section', '')
                
                if not statement_types_align(source_stmt, master_stmt):
                    continue
                if not sections_align(source_sec, master_sec):
                    continue
                if not overlapping_periods_match(source_row, master_row):
                    continue
                    
                if abs(master_curr - source_curr) < Decimal('0.01'):
                    m_canonical = str(master_row.get('canonical_line_item', '')).strip().upper()
                    s_canonical = str(source_row.get('canonical_line_item', '')).strip().upper()
                    is_match = False
                    sim = 0.0
                    
                    if m_canonical and s_canonical and m_canonical == s_canonical:
                        is_match = True
                        sim = 100.0
                    else:
                        sim = fuzz.ratio(master_item, source_item)
                        if sim >= description_threshold:
                            is_match = True
                            
                    if is_match:
                        is_dup = True
                        matched_m_idx = m_idx
                        cross_source_duplicates.append({
                            'source': source_name,
                            'original_clearing_source': master_row.get('cleared_by', 'Unknown'),
                            'transaction_id': source_row.get('line_id', ''),
                            'date': today_str,
                            'description': source_row.get('line_item', ''),
                            'amount': source_curr,
                            'master_matched_id': m_idx
                        })
                        break
                        
            if is_dup:
                match = ReconciliationMatch(
                    master_id=str(matched_m_idx),
                    source_id=str(s_idx),
                    match_status=STATUS_DUPLICATE_CLEARED,
                    match_tier=0
                )
                matches.append(match)
            else:
                match = ReconciliationMatch(
                    master_id="",
                    source_id=str(s_idx),
                    match_status=STATUS_OUTSTANDING,
                    match_tier=0
                )
                matches.append(match)
 
        logger.info(f"{source_name} complete: {tier1_count} Exact, {tier2_count} Minor Var, {tier3_count} Val Var, {len(cross_source_duplicates)} Duplicates")
        return matches, master_df, cross_source_duplicates
