"""
Heading Matcher - Core heading-driven extraction engine.
Fuzzy-matches user-typed headings to actual file column headers.
"""

import logging
from typing import List, Dict, Optional, Tuple
from rapidfuzz.process import extractOne

logger = logging.getLogger(__name__)


class HeadingMatcher:
    """
    Matches user-specified column headings to actual headers in files.
    Uses fuzzy matching to handle variations in naming.
    """
    
    def __init__(self, threshold: int = 85):
        """
        Initialize the heading matcher.
        
        Args:
            threshold: Fuzzy match threshold (0-100). Default 85.
        """
        self.threshold = threshold
    
    def match_headings(
        self,
        your_headings: List[str],
        actual_headers: List[str],
        threshold: Optional[int] = None
    ) -> Tuple[Dict[str, str], List[str]]:
        """
        Fuzzy-match your typed headings to actual column headers.
        
        Args:
            your_headings: List of column names you want to extract
            actual_headers: List of column headers found in the file
            threshold: Optional override for match threshold
            
        Returns:
            (matched_map, unmatched_list)
            - matched_map: dict mapping your_heading → actual_column_name
            - unmatched_list: list of your_headings that couldn't be matched
        """
        
        if threshold is None:
            threshold = self.threshold
        
        matched_map = {}
        unmatched_list = []
        
        # Normalize headers to uppercase for matching safely
        actual_headers_clean = [str(h) if h is not None else "" for h in actual_headers]
        actual_headers_upper = [h.upper() for h in actual_headers_clean]
        actual_headers_normalized = {h.upper(): original for h, original in zip(actual_headers_upper, actual_headers)}
        
        for your_heading in your_headings:
            your_heading_upper = your_heading.upper()
            
            # Use rapidfuzz to find the best match
            match = extractOne(
                your_heading_upper,
                actual_headers_upper,
                score_cutoff=threshold
            )
            
            if match:
                matched_actual_header = match[0]
                similarity = match[1]
                # Get original casing
                original_header = actual_headers_normalized[matched_actual_header]
                matched_map[your_heading] = original_header
                logger.info(
                    f"Matched '{your_heading}' -> '{original_header}' (similarity: {similarity:.1f}%)"
                )
            else:
                unmatched_list.append(your_heading)
                logger.warning(
                    f"Could not match heading '{your_heading}' "
                    f"(threshold: {threshold}). "
                    f"Available headers: {actual_headers}"
                )
        
        return matched_map, unmatched_list
    
    def detect_header_row(
        self,
        rows: List[List[str]],
        your_headings: List[str],
        threshold: Optional[int] = None
    ) -> int:
        """
        Auto-detect which row in a file is the actual header row.
        Scans rows and finds the one with the most matches to your typed headings,
        while also scoring common financial headers and identifying data rows 
        to safely skip preamble text.
        
        Args:
            rows: List of rows, each row is a list of cell values
            your_headings: Your typed column headings
            threshold: Optional override for match threshold
            
        Returns:
            Row index (0-based) of the detected header row, or 0 if none found
        """
        import re
        
        if threshold is None:
            threshold = self.threshold
        
        best_row_idx = 0
        best_score = 0
        
        # Common financial headers to fall back on if your_headings are missed
        common_headers = ['DATE', 'DESCRIPTION', 'AMOUNT', 'DEBIT', 'CREDIT', 'BALANCE', 'REFERENCE', 'TRANSACTION']
        
        date_pattern = re.compile(r'\b(?:\d{1,4}[-/]\d{1,2}[-/]\d{1,4}|\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4})\b', re.IGNORECASE)
        amount_pattern = re.compile(r'^\$?\s*-?[\d,]+\.\d{2}$|^-?\$?\s*[\d,]+\.\d{2}$')
        
        # Scan first 20 rows to skip longer preambles
        for row_idx, row in enumerate(rows[:20]):
            if not row:
                continue
            
            # Convert row to strings
            row_str = [str(cell).strip() for cell in row if cell]
            if not row_str:
                continue
                
            score = 0
            
            # 1. Score based on explicit your_headings
            if your_headings:
                matched_map, _ = self.match_headings(your_headings, row_str, threshold)
                score += len(matched_map) * 10
                
            # 2. Score based on common financial header keywords
            row_upper = [str(cell).upper() for cell in row_str]
            for header in common_headers:
                if any(header in cell for cell in row_upper):
                    score += 2
                    
            # 3. Detect data patterns (dates, amounts)
            # If a row looks like pure data, it's NOT a header.
            # But the row BEFORE it might be!
            data_matches = 0
            for cell in row_str:
                if date_pattern.search(cell):
                    data_matches += 1
                elif amount_pattern.match(cell):
                    data_matches += 1
            
            if data_matches >= 2:
                # This is likely a data row. Penalize it heavily as a header candidate.
                score -= 100
                
                # If we haven't found a good header yet, and this is a data row,
                # the header is very likely the row immediately preceding it if it looks like a header.
                if best_score < 10 and row_idx > 0:
                    prev_row_raw = rows[row_idx-1]
                    prev_row = [str(c).strip() for c in prev_row_raw if c is not None and str(c).strip() != '']
                    
                    # Require the preceding row to contain multiple non-empty cells
                    if len(prev_row) >= 2:
                        # Count cells that look like transaction data (dates or amounts)
                        prev_data_matches = 0
                        for cell in prev_row:
                            if date_pattern.search(cell) or amount_pattern.match(cell):
                                prev_data_matches += 1
                        
                        # Only promote if little or no transaction-like data (0 matches)
                        # and at least two cells contain text/letters (not just punctuation/numbers)
                        if prev_data_matches == 0:
                            text_cells = [cell for cell in prev_row if any(char.isalpha() for char in cell)]
                            if len(text_cells) >= 2:
                                logger.info(f"Data pattern detected at row {row_idx}. Confidently promoting preceding row {row_idx-1} as header (labels: {prev_row})")
                                return row_idx - 1
            
            if score > best_score:
                best_score = score
                best_row_idx = row_idx
        
        if best_score > 0:
            logger.info(f"Detected header row at index {best_row_idx} (score: {best_score})")
        else:
            logger.warning("No header row confidently detected; assuming row 0")
        
        return best_row_idx
