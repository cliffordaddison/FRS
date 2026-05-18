"""
Data Extractor - Reads Excel, CSV, PDF, and Word files.
Uses heading matcher to extract only relevant columns.
Supports table-section targeting in PDFs via section headings.
"""

import logging
from pathlib import Path
from typing import Optional, Tuple, List
import pandas as pd
from decimal import Decimal

from heading_matcher import HeadingMatcher
from models import CanonicalTransaction, CanonicalSummary

logger = logging.getLogger(__name__)


class Extractor:
    """
    Reads data files (Excel, CSV, PDF, Word) and extracts matched columns.
    """
    
    def __init__(self, heading_matcher: HeadingMatcher):
        """
        Initialize extractor with a heading matcher.
        
        Args:
            heading_matcher: HeadingMatcher instance for column matching
        """
        self.matcher = heading_matcher
        self.ignored_tables = []
        
    def _deduplicate_columns(self, df: pd.DataFrame) -> pd.DataFrame:
        """Deduplicate column names in a DataFrame to prevent pd.concat errors."""
        if df.empty:
            return df
        cols = []
        count = {}
        for col in df.columns:
            col_str = str(col) if col is not None else ""
            col_str = col_str.strip()
            if not col_str:
                col_str = "unnamed"
            if col_str in count:
                count[col_str] += 1
                cols.append(f"{col_str}_{count[col_str]}")
            else:
                count[col_str] = 1
                cols.append(col_str)
        df.columns = cols
        return df
    
    def extract_file(
        self,
        file_path: str,
        your_headings: list,
        threshold: Optional[int] = None,
        table_headings: Optional[List[str]] = None,
        headings_config: Optional[dict] = None
    ) -> Tuple[pd.DataFrame, Optional[str]]:
        self.ignored_tables = []
        """
        Auto-detect file type and extract data.
        
        Args:
            file_path: Path to the file
            your_headings: Your typed column headings
            threshold: Optional fuzzy match threshold override
            table_headings: Optional list of table section titles to target
                           (e.g., ["Balance Sheet", "Income Statement"])
            headings_config: Optional configuration with statement aliases
            
        Returns:
            (DataFrame with matched columns only, error message if any)
        """
        
        file_path = Path(file_path)
        suffix = file_path.suffix.lower()
        
        df = pd.DataFrame()
        error_msg = None
        
        try:
            if suffix in ['.xlsx', '.xls']:
                df, error_msg = self._extract_excel(file_path, your_headings, threshold, table_headings)
            elif suffix == '.csv':
                df, error_msg = self._extract_csv(file_path, your_headings, threshold)
            elif suffix == '.pdf':
                df, error_msg = self._extract_pdf(file_path, your_headings, threshold, table_headings, headings_config)
            elif suffix in ['.docx', '.doc']:
                df, error_msg = self._extract_word(file_path, your_headings, threshold, table_headings)
            else:
                error_msg = f"Unsupported file type: {suffix}"
                logger.error(error_msg)
                return pd.DataFrame(), error_msg
        
        except Exception as e:
            error_msg = f"Error reading {file_path}: {str(e)}"
            logger.error(error_msg)
            return pd.DataFrame(), error_msg

        if not df.empty and error_msg is None:
            pdf_text = getattr(self, '_last_pdf_text', "")
            scale_multiplier = self.detect_scale_multiplier_from_sources(file_path, df, pdf_text)
            df['scale_multiplier'] = scale_multiplier
            logger.info(f"Detected scale multiplier {scale_multiplier} for {file_path.name}")
            
        return df, error_msg
    
    def _extract_excel(
        self,
        file_path: Path,
        your_headings: list,
        threshold: Optional[int] = None,
        table_headings: Optional[List[str]] = None
    ) -> Tuple[pd.DataFrame, Optional[str]]:
        """
        Extract from Excel (.xlsx, .xls).
        Scores ALL sheets and picks the one with the most heading matches.
        """
        
        try:
            import openpyxl
        except ImportError:
            return pd.DataFrame(), "openpyxl not installed. Run: pip install --user openpyxl"
        
        try:
            # Read all sheets to find best match
            xls = pd.ExcelFile(file_path)
            
            best_df = None
            best_match_count = 0
            best_sheet_name = None
            
            for sheet_name in xls.sheet_names:
                try:
                    # Read sheet as strings to detect header row
                    df_raw = pd.read_excel(file_path, sheet_name=sheet_name, dtype=str)
                    
                    if df_raw.empty:
                        continue
                    
                    # Auto-detect header row by scanning first 15 rows
                    rows = [df_raw.columns.tolist()] + df_raw.values.tolist()
                    header_idx = self.matcher.detect_header_row(rows, your_headings, threshold)
                    
                    # Re-read with detected header
                    df = pd.read_excel(file_path, sheet_name=sheet_name, header=header_idx)
                    
                    if df.empty:
                        continue
                    
                    # Apply heading matcher to get column mapping
                    matched_map, unmatched = self.matcher.match_headings(
                        your_headings,
                        df.columns.tolist(),
                        threshold
                    )
                    
                    match_count = len(matched_map)
                    
                    # If table_headings specified, check if sheet name matches
                    sheet_bonus = 0
                    if table_headings:
                        sheet_upper = sheet_name.upper()
                        for th in table_headings:
                            if th.upper() in sheet_upper or sheet_upper in th.upper():
                                sheet_bonus = 100  # Huge bonus for matching sheet name
                                break
                    
                    total_score = match_count + sheet_bonus
                    
                    # Allow all candidate sheets, even with zero matches
                    # Keep the best available non-empty candidate and let downstream decide
                    if best_df is None or total_score > best_match_count:
                        best_match_count = total_score
                        best_sheet_name = sheet_name
                        
                        # Add source row trace (Excel row numbers are 1-based, plus header)
                        df['_source_row'] = df.index + header_idx + 2
                        
                        # Build the matched DataFrame (keeping unmapped columns for data sniffing)
                        reverse_map = {v: k for k, v in matched_map.items()}
                        best_df = df.rename(columns=reverse_map)
                
                except Exception as e:
                    logger.warning(f"Error reading sheet '{sheet_name}': {e}")
                    continue
            
            if best_df is not None and not best_df.empty:
                logger.info(
                    f"Extracted {len(best_df)} rows from {file_path.name} "
                    f"(sheet: '{best_sheet_name}', score: {best_match_count})"
                )
                return best_df, None
            
            return pd.DataFrame(), f"No suitable data found in {file_path.name}"
        
        except Exception as e:
            return pd.DataFrame(), f"Error reading Excel: {str(e)}"
    
    def _extract_csv(
        self,
        file_path: Path,
        your_headings: list,
        threshold: Optional[int] = None
    ) -> Tuple[pd.DataFrame, Optional[str]]:
        """Extract from CSV."""
        
        try:
            # Try UTF-8 first, then Latin-1
            for encoding in ['utf-8', 'latin-1', 'cp1252']:
                try:
                    df = pd.read_csv(file_path, encoding=encoding)
                    
                    if df.empty:
                        continue
                    
                    # Apply heading matcher
                    matched_map, unmatched = self.matcher.match_headings(
                        your_headings,
                        df.columns.tolist(),
                        threshold
                    )
                    
                    # Add source row trace (CSV line numbers, approx)
                    df['_source_row'] = df.index + 2
                    
                    # Return all candidate sheets (even with zero matches)
                    # Let downstream decide usability
                    reverse_map = {v: k for k, v in matched_map.items()}
                    df_matched = df.rename(columns=reverse_map)
                    
                    logger.info(f"Extracted {len(df_matched)} rows from {file_path.name} (encoding: {encoding}, {len(matched_map)} matches)")
                    return df_matched, None
                
                except (UnicodeDecodeError, Exception):
                    continue
            
            return pd.DataFrame(), f"Could not read CSV with standard encodings: {file_path.name}"
        
        except Exception as e:
            return pd.DataFrame(), f"Error reading CSV: {str(e)}"
    
    def _is_financial_value(self, token: str) -> bool:
        token_clean = token.strip().replace('$', '').replace('’', '').replace("'", "")
        if token_clean.startswith('(') and token_clean.endswith(')'):
            token_clean = token_clean[1:-1]
        if token_clean.startswith('-'):
            token_clean = token_clean[1:]
        token_clean = token_clean.replace(',', '')
        if token_clean in ['', '-', '—', '--']:
            return True
        try:
            float(token_clean)
            return True
        except ValueError:
            return False

    def detect_scale_multiplier_from_sources(self, file_path: Path, df: pd.DataFrame, pdf_text: str = "") -> int:
        text_to_check = str(file_path.name).lower()
        if pdf_text:
            text_to_check += " " + pdf_text.lower()
            
        # Check sheet name or contents if Excel/DataFrame
        if df is not None and not df.empty:
            for col in df.columns:
                text_to_check += " " + str(col).lower()
            for idx in range(min(15, len(df))):
                row_vals = [str(v).lower() for v in df.iloc[idx].values if pd.notna(v)]
                text_to_check += " " + " ".join(row_vals)
                
        if 'million' in text_to_check or 'millions' in text_to_check:
            return 1000000
        if 'thousand' in text_to_check or 'thousands' in text_to_check or "$'000" in text_to_check or "$’000" in text_to_check or "$' 000" in text_to_check or "thousands of dollars" in text_to_check:
            return 1000
        return 1

    def _parse_borderless_text_table(self, page_text: str) -> pd.DataFrame:
        """
        Parses raw text of a page into a structured DataFrame.
        Used when the page matches a targeted section but has no grid borders.
        """
        lines = page_text.split('\n')
        
        # Stacked Header Merging
        import re
        header_lines = []
        first_detail_idx = len(lines)
        for idx, line in enumerate(lines):
            line_str = line.strip()
            if not line_str:
                continue
            
            # Filter out non-header page headers
            ignore_keywords = [
                "THE UNIVERSITY OF", "STATEMENT OF", "BALANCE SHEET", 
                "COMBINED STATEMENT", "COMBINED STATEMENT OF", "SUMMARY OF REVENUES",
                "FOR THE YEAR ENDED", "AS AT", "STATEMENT 1", "STATEMENT 2", 
                "STATEMENT 3", "STATEMENT 4", "thousands of dollars", "millions of dollars"
            ]
            if any(kw in line_str.upper() for kw in ignore_keywords):
                continue
                
            tokens = line_str.split()
            
            # Check if this line looks like a column header line
            header_keywords = {"BUDGET", "RESTATED", "ACTUAL", "TOTAL", "UNRESTRICTED", "RESTRICTED", "ENDOWMENTS", "OPERATING", "INTERNALLY", "EXTERNALLY", "ANNUAL", "FORECAST", "PROJECTED", "ESTIMATE", "ESTIMATED", "NOTE", "NOTES", "REF", "REFERENCE", "YEAR", "PERIOD"}
            has_header_cue = any(tok.isdigit() or tok.upper() in header_keywords or "NOTE" in tok.upper() or re.search(r'[\[\(\]\)]', tok) for tok in tokens)
            if not has_header_cue:
                break  # Stop collecting header lines once we hit a line that has no header cues!
                
            # Check if this line has financial values
            vals = [tok for tok in tokens if self._is_financial_value(tok)]
            # If the line has at least 1 financial value and has a description, check if it's a detail row
            if vals:
                non_vals = [t for t in tokens if not self._is_financial_value(t)]
                header_labels = {"BUDGET", "RESTATED", "ACTUAL", "TOTAL", "FORECAST", "PROJECTED", "PRIOR", "CURRENT", "YEAR", "PERIOD", "NOTE", "NOTES", "REF", "REFERENCE", "UNRESTRICTED", "RESTRICTED", "ENDOWMENTS", "STATEMENT", "POSITION", "ASSETS", "LIABILITIES", "COMBINED", "FINANCIAL"}
                is_detail = False
                if all(nv.upper() in header_labels or nv.isdigit() or "NOTE" in nv.upper() or re.search(r'[\[\(\]\)]', nv) for nv in non_vals):
                    is_detail = False
                elif len(tokens) - len(vals) >= 1:
                    is_detail = True
                    
                if is_detail:
                    first_detail_idx = idx
                    break
                
            header_lines.append(line_str)

        def segment_header_into_columns(line: str):
            """
            Segment a header row into column groups using spacing runs and character positions.
            Returns a list of column groups with position info.
            """
            # Find all words and their positions
            words = []
            for m in re.finditer(r'\S+', line):
                words.append({
                    'text': m.group(0),
                    'start': m.start(),
                    'end': m.end()
                })
            
            if not words:
                return []
            
            # Identify spacing runs to define column boundaries
            # A large gap (> 3 characters) indicates a new column
            column_groups = []
            current_group = [words[0]]
            
            for i in range(1, len(words)):
                gap = words[i]['start'] - words[i-1]['end']
                if gap > 3:  # New column if gap > 3 chars
                    column_groups.append(current_group)
                    current_group = [words[i]]
                else:
                    current_group.append(words[i])
            
            if current_group:
                column_groups.append(current_group)
            
            # Convert word groups to column definitions with position ranges
            columns = []
            for group in column_groups:
                col_start = group[0]['start']
                col_end = group[-1]['end']
                col_text = " ".join(w['text'] for w in group)
                columns.append({
                    'text': col_text,
                    'start': col_start,
                    'end': col_end,
                    'words': group
                })
            
            return columns

        unique_periods = []
        if header_lines:
            # Segment each header line into column groups
            segmented_lines = [segment_header_into_columns(hl) for hl in header_lines]
            
            # Use the last (most detailed) line as the base for column structure
            base_columns = segmented_lines[-1] if segmented_lines else []
            
            # Merge stacked headers by aligned column groups
            for prev_cols in reversed(segmented_lines[:-1]):
                for b_col in base_columns:
                    b_col_mid = (b_col['start'] + b_col['end']) / 2  # Midpoint of base column
                    
                    # Find overlapping or nearby previous-line columns
                    overlapped_texts = []
                    for p_col in prev_cols:
                        p_col_mid = (p_col['start'] + p_col['end']) / 2
                        # Check if columns are within 15 characters of each other (accounting for text width variation)
                        if abs(b_col_mid - p_col_mid) <= 15:
                            overlapped_texts.append(p_col['text'])
                    
                    if overlapped_texts:
                        # Prepend stacked header text to preserve hierarchical labels (e.g., "2024 Budget" -> "Budget 2024")
                        stacked = " ".join(overlapped_texts)
                        b_col['text'] = stacked + " " + b_col['text']
            
            # Extract unique period labels, excluding non-period keywords
            non_period_keywords = ['particulars', 'description', 'line item', 'note', 'notes', 'ref', 'reference', 'page']
            for col in base_columns:
                col_text = col['text'].strip()
                col_lower = col_text.lower()
                if any(kw == col_lower or kw in col_lower for kw in non_period_keywords):
                    continue
                unique_periods.append(col_text)            
            # Validate that extracted period keys preserve separate labels for key variants
            # Ensure we have distinct labels for budget, current, comparative, restated, etc.
            if unique_periods:
                period_labels_lower = {p.lower() for p in unique_periods}
                key_variants = {'budget', 'current', 'comparative', 'restated', 'actual', 'prior'}
                found_variants = {v for v in key_variants if any(v in label for label in period_labels_lower)}
                
                if found_variants:
                    logger.debug(f"Validated period keys contain separate labels for: {found_variants}. "
                                f"Full extracted periods: {unique_periods}")
        # Fallback to the 4-digit years extraction if no dynamic headers were detected
        if not unique_periods:
            years = []
            for line in lines:
                for tok in line.split():
                    tok_clean = tok.strip().replace('$', '').replace('’', '').replace("'", "").replace('(', '').replace(')', '')
                    if tok_clean.isdigit() and len(tok_clean) == 4 and int(tok_clean) in range(1900, 2100):
                        years.append(tok_clean)
            seen = set()
            for y in years:
                if y not in seen:
                    seen.add(y)
                    unique_periods.append(y)
                
        parsed_rows = []
        current_section = ""
        current_subsection = ""
        for idx, line in enumerate(lines):
            line_str = line.strip()
            if not line_str:
                continue
                
            if line_str.upper().startswith("PAGE |") or "SEE ACCOMPANYING NOTES" in line_str.upper():
                continue
                
            tokens = line_str.split()
            if len(tokens) < 1:
                continue
                
            vals = []
            i = len(tokens) - 1
            while i >= 0:
                tok = tokens[i]
                if self._is_financial_value(tok):
                    vals.insert(0, tok)
                    i -= 1
                else:
                    break
                    
            desc_tokens = tokens[:i+1]
            desc = " ".join(desc_tokens)
            
            if not vals:
                clean_text = line_str.strip()
                if clean_text and len(clean_text) > 2:
                    if not any(t.isdigit() for t in clean_text.split()):
                        if clean_text.isupper():
                            current_section = clean_text
                            current_subsection = ""
                        else:
                            if not current_section:
                                current_section = clean_text
                            else:
                                current_subsection = clean_text
                continue
            
            if vals and len(desc) > 2:
                row_data = {'line_item': desc}
                
                note_ref = None
                desc_str = desc.strip()
                m_bracket = re.search(r'\[(?:note\s+)?([0-9a-zA-Z,\s\(\)]+)\]\s*$', desc_str, re.IGNORECASE)
                if m_bracket:
                    note_ref = "Note " + m_bracket.group(1).strip()
                    desc_clean = desc_str[:m_bracket.start()].strip()
                else:
                    m_note = re.search(r'\bnote\s+([0-9a-zA-Z,\s\(\)]+)\s*$', desc_str, re.IGNORECASE)
                    if m_note:
                        note_ref = "Note " + m_note.group(1).strip()
                        desc_clean = desc_str[:m_note.start()].strip()
                    else:
                        m_brief = re.search(r'\b(\d+(?:\([a-zA-Z]\))?|\d+,\s*\d+)\s*$', desc_str)
                        if m_brief and len(m_brief.group(1)) <= 10:
                            note_ref = m_brief.group(1).strip()
                            desc_clean = desc_str[:m_brief.start()].strip()
                        else:
                            desc_clean = desc_str
                            note_ref = None
                            
                row_data['line_item'] = desc_clean
                row_data['note_reference'] = note_ref
                
                # Preserve left-to-right ordering and map to dynamic columns
                for val_idx, val in enumerate(vals):
                    col_name = unique_periods[val_idx] if val_idx < len(unique_periods) else f"val_{val_idx+1}"
                    row_data[col_name] = val
                    
                row_data['section'] = current_section
                row_data['subsection'] = current_subsection
                row_data['_source_row'] = idx + 1
                parsed_rows.append(row_data)
                
        if parsed_rows:
            return pd.DataFrame(parsed_rows)
        return pd.DataFrame()

    def _classify_page_content(self, page_text: str, headings_config: dict = None) -> Optional[str]:
        """
        Classify page content to best-effort determine statement_type.
        Used by both targeted and fallback branches to ensure consistent classification.
        
        Args:
            page_text: The extracted text from the PDF page
            headings_config: Optional headings configuration with statement aliases
            
        Returns:
            Best-effort statement_type string, or None if unclassifiable
        """
        try:
            from rapidfuzz import fuzz
        except ImportError:
            return None
        
        page_text_upper = page_text.upper()
        page_lines = [l.strip() for l in page_text.split('\n') if l.strip()]
        top_lines_text = " ".join(page_lines[:5]).upper()
        
        # Common statement family patterns (extended to include net-debt and other variants)
        statement_patterns = {
            'Statement of Financial Position': [
                'STATEMENT OF FINANCIAL POSITION', 'BALANCE SHEET',
                'STATEMENT OF POSITION', 'STATEMENT OF ASSETS AND LIABILITIES'
            ],
            'Statement of Operations': [
                'STATEMENT OF OPERATIONS', 'INCOME STATEMENT', 'PROFIT AND LOSS',
                'STATEMENT OF EARNINGS', 'STATEMENT OF REVENUES AND EXPENSES'
            ],
            'Statement of Changes in Net Assets': [
                'STATEMENT OF CHANGES IN NET ASSETS', 'STATEMENT OF CHANGES IN EQUITY',
                'STATEMENT OF CHANGES IN NET', 'CHANGES IN MEMBERS EQUITY',
                'CHANGES IN NET ASSETS', 'CHANGES IN NET DEBT',
                'STATEMENT OF NET DEBT', 'NET DEBT STATEMENT'
            ],
            'Statement of Cash Flows': [
                'STATEMENT OF CASH FLOWS', 'CASH FLOW STATEMENT', 'STATEMENT OF CASH POSITION'
            ]
        }
        
        # First pass: exact keyword matching in top lines
        for stmt_type, keywords in statement_patterns.items():
            for kw in keywords:
                if kw in top_lines_text or kw in page_text_upper:
                    logger.debug(f"Classified page content as '{stmt_type}' via exact keyword match")
                    return stmt_type
        
        # Second pass: fuzzy matching in top lines
        for stmt_type, keywords in statement_patterns.items():
            for kw in keywords:
                for line in page_lines[:5]:
                    if fuzz.partial_ratio(kw, line.upper()) >= 75:
                        logger.debug(f"Classified page content as '{stmt_type}' via fuzzy match ({kw})")
                        return stmt_type
        
        # Third pass: check for configuration-based aliases
        if headings_config:
            sections = headings_config.get('statement_mode', {}).get('sections', {})
            for fam_key, aliases in sections.items():
                if isinstance(aliases, str):
                    aliases = [aliases]
                for alias in aliases:
                    alias_upper = str(alias).strip().upper()
                    if alias_upper in top_lines_text:
                        fam_mapping = {
                            'financial_position': 'Statement of Financial Position',
                            'operations': 'Statement of Operations',
                            'changes_net_assets': 'Statement of Changes in Net Assets',
                            'cash_flows': 'Statement of Cash Flows'
                        }
                        result = fam_mapping.get(fam_key)
                        if result:
                            logger.debug(f"Classified page content as '{result}' via config alias")
                            return result
        
        return None

    def _extract_pdf(
        self,
        file_path: Path,
        your_headings: list,
        threshold: Optional[int] = None,
        table_headings: Optional[List[str]] = None,
        headings_config: Optional[dict] = None
    ) -> Tuple[pd.DataFrame, Optional[str]]:
        """
        Extract from PDF with resilient classification of primary statements.
        """
        try:
            import pdfplumber
        except ImportError:
            return pd.DataFrame(), "pdfplumber not installed. Run: pip install --user pdfplumber"
        
        try:
            from rapidfuzz import fuzz
            all_tables = []
            matched_pages_text = []
            
            with pdfplumber.open(file_path) as pdf:
                if table_headings:
                    for page_num, page in enumerate(pdf.pages):
                        page_text = page.extract_text() or ""
                        page_text_upper = page_text.upper()
                        page_lines = [l.strip() for l in page_text.split('\n') if l.strip()]
                        top_lines_text = " ".join(page_lines[:5]).upper()
                        
                        # Resilient Classifier table-shape cues
                        table_like_lines = 0
                        for line in page_lines:
                            toks = line.split()
                            if len(toks) >= 3:
                                num_count = sum(1 for t in toks if self._is_financial_value(t))
                                if num_count >= 2:
                                    table_like_lines += 1
                                    
                        has_table_shape_cue = (table_like_lines >= 3)
                        match_threshold = 75 if has_table_shape_cue else 85
                        
                        matched_heading = None
                        for target in table_headings:
                            target_upper = target.upper().strip()
                            if target_upper in top_lines_text or target_upper in page_text_upper:
                                matched_heading = target
                                break
                            
                            is_fuzzy_match = False
                            for tl in page_lines[:5]:
                                if fuzz.partial_ratio(target_upper, tl.upper()) >= match_threshold:
                                    is_fuzzy_match = True
                                    break
                            if is_fuzzy_match:
                                matched_heading = target
                                break
                        
                        if matched_heading:
                            logger.info(f"Classified page {page_num + 1} as PRIMARY STATEMENT: '{matched_heading}'")
                            matched_pages_text.append(page_text)
                            
                            tables = page.extract_tables()
                            if tables:
                                for table in tables:
                                    if table and len(table) > 1:
                                        df_table = pd.DataFrame(table[1:], columns=table[0])
                                        df_table['_source_row'] = df_table.index + 2
                                        df_table['statement_type'] = matched_heading
                                        
                                        matched_map, _ = self.matcher.match_headings(
                                            your_headings,
                                            df_table.columns.tolist(),
                                            threshold
                                        )
                                        reverse_map = {v: k for k, v in matched_map.items()} if matched_map else {}
                                        df_matched = df_table.rename(columns=reverse_map)
                                        all_tables.append(df_matched)
                            else:
                                logger.info(f"Page {page_num + 1} has no grid borders. Invoking text-to-table parser...")
                                df_parsed = self._parse_borderless_text_table(page_text)
                                if not df_parsed.empty:
                                    df_parsed['statement_type'] = matched_heading
                                    all_tables.append(df_parsed)
                                    logger.info(f"Successfully parsed {len(df_parsed)} borderless statement rows from page {page_num + 1}")
                        else:
                            tables = page.extract_tables()
                            if tables:
                                logger.info(f"Classified page {page_num + 1} tables as NOTE DISCLOSURES (Redirected to ignored review bucket)")
                                for table in tables:
                                    if table and len(table) > 1:
                                        df_note = pd.DataFrame(table[1:], columns=table[0])
                                        df_note['_source_row'] = df_note.index + 2
                                        df_note['statement_type'] = "Note Disclosure / Supplementary Schedule"
                                        self.ignored_tables.append(df_note)
                else:
                    for page_num, page in enumerate(pdf.pages):
                        page_text = page.extract_text() or ""
                        matched_pages_text.append(page_text)
                        tables = page.extract_tables()
                        if tables:
                            for table in tables:
                                if table and len(table) > 1:
                                    df_table = pd.DataFrame(table[1:], columns=table[0])
                                    df_table['_source_row'] = df_table.index + 2
                                    
                                    # Classify page for fallback grid tables to assign statement_type
                                    classified_type = self._classify_page_content(page_text, headings_config)
                                    if classified_type:
                                        df_table['statement_type'] = classified_type
                                        logger.info(f"Assigned statement_type '{classified_type}' to fallback grid table on page {page_num + 1}")
                                    else:
                                        df_table['statement_type'] = "Unknown Statement"
                                        logger.warning(f"Could not classify statement type for fallback grid table on page {page_num + 1}; using 'Unknown Statement'")
                                    
                                    matched_map, _ = self.matcher.match_headings(
                                        your_headings,
                                        df_table.columns.tolist(),
                                        threshold
                                    )
                                    reverse_map = {v: k for k, v in matched_map.items()} if matched_map else {}
                                    df_matched = df_table.rename(columns=reverse_map)
                                    all_tables.append(df_matched)
                        else:
                            # No grid table found; check if page has strong statement-like text structure
                            page_lines = [l.strip() for l in page_text.split('\n') if l.strip()]
                            table_like_lines = 0
                            for line in page_lines:
                                toks = line.split()
                                if len(toks) >= 3:
                                    num_count = sum(1 for t in toks if self._is_financial_value(t))
                                    if num_count >= 2:
                                        table_like_lines += 1
                            
                            has_table_shape_cue = (table_like_lines >= 3)
                            if has_table_shape_cue:
                                logger.info(f"Page {page_num + 1} has no grid borders but strong statement-like text structure. Invoking borderless parser...")
                                df_parsed = self._parse_borderless_text_table(page_text)
                                if not df_parsed.empty:
                                    # Classify page to assign statement_type for fallback borderless branch
                                    classified_type = self._classify_page_content(page_text, headings_config)
                                    if classified_type:
                                        df_parsed['statement_type'] = classified_type
                                        logger.info(f"Assigned statement_type '{classified_type}' to borderless page {page_num + 1}")
                                    else:
                                        # Fallback: mark as unknown statement
                                        df_parsed['statement_type'] = "Unknown Statement"
                                        logger.warning(f"Could not classify statement type for borderless page {page_num + 1}; using 'Unknown Statement'")
                                    all_tables.append(df_parsed)
                                    logger.info(f"Successfully parsed {len(df_parsed)} borderless statement rows from page {page_num + 1}")
            
            self._last_pdf_text = "\n".join(matched_pages_text)
            
            if all_tables:
                all_tables_dedup = [self._deduplicate_columns(df) for df in all_tables]
                result = pd.concat(all_tables_dedup, ignore_index=True)
                logger.info(f"Extracted {len(result)} primary statement rows from {file_path.name}")
                return result, None
            else:
                return pd.DataFrame(), f"No primary tables found in {file_path.name}"
        
        except Exception as e:
            return pd.DataFrame(), f"Error reading PDF: {str(e)}"
        
        except Exception as e:
            return pd.DataFrame(), f"Error reading PDF: {str(e)}"
    
    def _extract_word(
        self,
        file_path: Path,
        your_headings: list,
        threshold: Optional[int] = None,
        table_headings: Optional[List[str]] = None
    ) -> Tuple[pd.DataFrame, Optional[str]]:
        """
        Extract from Word (.docx).
        If table_headings provided, only extract tables that appear
        after a paragraph containing the heading text.
        """
        
        try:
            from docx import Document
        except ImportError:
            return pd.DataFrame(), "python-docx not installed. Run: pip install --user python-docx"
        
        try:
            doc = Document(file_path)
            all_tables = []
            
            if table_headings:
                # Build a map of paragraph positions to find which tables
                # are near the requested section headings
                target_headings_upper = [h.upper().strip() for h in table_headings]
                
                # Walk through the document body elements in order
                # to find paragraphs followed by tables
                active_heading = False
                
                for element in doc.element.body:
                    # Check if this is a paragraph
                    if element.tag.endswith('}p'):
                        para_text = element.text.upper().strip() if element.text else ""
                        # Check if this paragraph matches any target heading
                        active_heading = any(
                            th in para_text for th in target_headings_upper
                        )
                    
                    # Check if this is a table and we just saw a target heading
                    elif element.tag.endswith('}tbl') and active_heading:
                        # Find the matching Table object from doc.tables
                        for doc_table in doc.tables:
                            if doc_table._element is element:
                                rows = []
                                for row in doc_table.rows:
                                    rows.append([cell.text.strip() for cell in row.cells])
                                
                                if rows and len(rows) > 1:
                                    df_table = pd.DataFrame(rows[1:], columns=rows[0])
                                    df_table['_source_row'] = df_table.index + 2
                                    
                                    matched_map, _ = self.matcher.match_headings(
                                        your_headings,
                                        df_table.columns.tolist(),
                                        threshold
                                    )
                                    
                                    # Keep all candidate tables even with zero matches
                                    # Let downstream normalization decide usability
                                    reverse_map = {v: k for k, v in matched_map.items()} if matched_map else {}
                                    df_matched = df_table.rename(columns=reverse_map)
                                    all_tables.append(df_matched)
                                break
                        
                        active_heading = False  # Reset after processing
            
            else:
                # Original behavior: extract from all tables
                for table in doc.tables:
                    # Extract table data
                    rows = []
                    for row in table.rows:
                        rows.append([cell.text.strip() for cell in row.cells])
                    
                    if rows and len(rows) > 1:
                        df_table = pd.DataFrame(rows[1:], columns=rows[0])
                        df_table['_source_row'] = df_table.index + 2
                        
                        # Check if this table matches your headings
                        matched_map, _ = self.matcher.match_headings(
                            your_headings,
                            df_table.columns.tolist(),
                            threshold
                        )
                        
                        # Keep all candidate tables even with zero matches
                        # Let downstream normalization decide usability
                        reverse_map = {v: k for k, v in matched_map.items()} if matched_map else {}
                        df_matched = df_table.rename(columns=reverse_map)
                        all_tables.append(df_matched)
            
            if all_tables:
                all_tables_dedup = [self._deduplicate_columns(df) for df in all_tables]
                result = pd.concat(all_tables_dedup, ignore_index=True)
                logger.info(f"Extracted {len(result)} rows from {file_path.name}")
                return result, None
            
            return pd.DataFrame(), f"No tables found in {file_path.name}"
        
        except Exception as e:
            return pd.DataFrame(), f"Error reading Word document: {str(e)}"
