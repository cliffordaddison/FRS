"""
Schema Mapper - Extracts target schema from the master file and maps source files to it.
Uses configured naming contract aliases from headings.yaml and provides explicit audit trace.
"""

import logging
from typing import List, Dict, Tuple, Optional
import pandas as pd

from heading_matcher import HeadingMatcher

logger = logging.getLogger(__name__)

class SchemaMapper:
    """
    Learns the required schema from the master ledger and maps incoming source data to it.
    Generates mapping traces for auditability.
    """
    
    def __init__(self, threshold: int = 85, headings_config: dict = None):
        self.threshold = threshold
        self.matcher = HeadingMatcher(threshold=threshold)
        self.headings_config = headings_config or {}
        
    def canonicalize_column(self, col_name: str) -> str:
        """
        Maps a raw column name to its canonical standard key using headings.yaml aliases.
        """
        import re
        col_str = str(col_name).strip()
        col_upper = col_str.upper()
        
        # Check if it is a specific year or named period column
        # e.g., "2024", "2023", "2024 Budget", "2023 Restated", "Budget 2024"
        is_year = re.search(r'\b(19|20)\d{2}\b', col_str)
        is_named_period = any(kw in col_upper for kw in ['BUDGET', 'RESTATED', 'FORECAST', 'PRIOR', 'CURRENT'])
        
        if is_year or is_named_period:
            # Clean and return explicit header text as the canonical key itself
            # without collapsing future or named periods into fixed year assumptions.
            normalized_period = re.sub(r'\s+', ' ', col_str).strip()
            return normalized_period
            
        # Load aliases config from statement_mode.headings or default
        aliases_config = self.headings_config.get('statement_mode', {}).get('headings', {})
        if not aliases_config:
            # Fallback to default headings if available
            aliases_config = {
                'transaction_date': self.headings_config.get('default_headings', []),
            }
            
        col_upper = str(col_name).strip().upper()
        
        # 1. Direct match / substring match
        for canonical_key, aliases in aliases_config.items():
            for alias in aliases:
                alias_clean = str(alias).strip().upper()
                if alias_clean == col_upper or alias_clean in col_upper or col_upper in alias_clean:
                    return canonical_key
                    
        # 2. Fuzzy match using rapidfuzz
        from rapidfuzz.process import extractOne
        best_canonical = None
        best_score = 0
        
        for canonical_key, aliases in aliases_config.items():
            aliases_upper = [str(a).strip().upper() for a in aliases]
            match = extractOne(col_upper, aliases_upper)
            if match and match[1] >= self.threshold:
                if match[1] > best_score:
                    best_score = match[1]
                    best_canonical = canonical_key
                    
        if best_canonical:
            return best_canonical
            
        return col_name
        
    def learn_schema(self, master_df: pd.DataFrame) -> List[str]:
        """
        Extract the canonical schema directly from the master file.
        
        Args:
            master_df: DataFrame representing the master ledger.
            
        Returns:
            List of column names required by the master schema.
        """
        schema = [col for col in master_df.columns if not str(col).startswith('_')]
        logger.info(f"Learned master schema: {schema}")
        return schema
        
    def map_source(self, source_df: pd.DataFrame, master_schema: List[str]) -> Tuple[pd.DataFrame, Dict[str, str]]:
        """
        Map a source DataFrame to the master schema.
        Instead of rigidly requiring master columns, this renames source columns to match
        the master schema where possible using configured naming aliases.
        
        Args:
            source_df: The extracted source DataFrame.
            master_schema: The list of columns learned from the master file.
            
        Returns:
            Tuple of (Mapped DataFrame, Mapping Dictionary)
        """
        source_columns = list(source_df.columns)
        matched_map = {}
        
        # Build canonical representations
        master_canonical_map = {self.canonicalize_column(m_col): m_col for m_col in master_schema if not str(m_col).startswith('_')}
        source_canonical_map = {self.canonicalize_column(s_col): s_col for s_col in source_columns if not str(s_col).startswith('_')}
        
        # Match by canonical keys
        for canonical_key, m_col in master_canonical_map.items():
            if canonical_key in source_canonical_map:
                s_col = source_canonical_map[canonical_key]
                matched_map[m_col] = s_col
                
        # Fallback to standard fuzzy match for leftover columns
        unmatched_master = [m for m in master_schema if m not in matched_map and not str(m).startswith('_')]
        unmatched_source = [s for s in source_columns if s not in matched_map.values() and not str(s).startswith('_')]
        
        if unmatched_master and unmatched_source:
            fallback_map, _ = self.matcher.match_headings(
                your_headings=unmatched_master,
                actual_headers=unmatched_source,
                threshold=self.threshold
            )
            matched_map.update(fallback_map)
            
        # Rename columns
        rename_map = {v: k for k, v in matched_map.items()}
        mapped_df = source_df.rename(columns=rename_map)
        
        # Enforce source rows & statement type preservation
        for col in ['_source_row', 'statement_type']:
            if col in source_df.columns:
                mapped_df[col] = source_df[col]
                
        # Record trace
        mapping_trace_str = " | ".join([f"{v}->{k}" for k, v in matched_map.items()])
        if not mapping_trace_str:
            mapping_trace_str = "No column mappings found"
            
        mapped_df['_mapping_trace'] = mapping_trace_str
        logger.info(f"Source mapped to master. Trace: {mapping_trace_str}")
        
        return mapped_df, matched_map
