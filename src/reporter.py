"""
Reconciliation Reporter - Writes final Excel reconciliation report.
Generates Summary, Master Ledger / Statement, and per-institution recon sheets.
Supports both Transaction Mode and Statement Mode.
"""

import logging
from pathlib import Path
from typing import List, Dict, Any
from datetime import datetime
import pandas as pd
from decimal import Decimal

logger = logging.getLogger(__name__)


class Reporter:
    """
    Generates traced Excel reconciliation reports for transactions and annual statement lines.
    """
    
    @staticmethod
    def write_report(
        output_path: str,
        master_df: pd.DataFrame,
        source_results: Dict[str, Dict[str, Any]],
        duplicates: List = None,
        exceptions: List = None
    ) -> None:
        """
        Write a complete Excel reconciliation report.
        
        Args:
            output_path: Path to write .xlsx file
            master_df: The updated Master ledger with clearance statuses
            source_results: Dict mapping source_name -> {'df': DataFrame, 'matches': list[ReconciliationMatch]}
            duplicates: List of flagged duplicate records
            exceptions: List of exception records encountered during normalization
        """
        try:
            with pd.ExcelWriter(output_path, engine='openpyxl') as writer:
                # 1. Summary Sheet
                Reporter._write_summary_sheet(writer, master_df, source_results)
                
                # 2. Master Ledger (Traced)
                Reporter._write_master_ledger(writer, master_df)
                
                # 3. Individual Institution Sheets
                for source_name, data in source_results.items():
                    Reporter._write_institution_sheet(writer, source_name, data['df'], data['matches'], master_df)
                
                # 4. Exceptions (if any)
                if exceptions:
                    Reporter._write_exceptions_sheet(writer, exceptions)
                
                # 5. Duplicates (if any)
                if duplicates:
                    Reporter._write_duplicates_sheet(writer, duplicates)
            
            logger.info(f"Report written to {output_path}")
        
        except Exception as e:
            logger.error(f"Error writing report: {str(e)}")
            raise
            
    @staticmethod
    def _write_summary_sheet(writer, master_df: pd.DataFrame, source_results: Dict) -> None:
        """Write global summary sheet."""
        total_master = len(master_df)
        uncleared_master = (master_df.get('cleared_status', 'Outstanding') == 'Outstanding').sum()
        cleared_master = total_master - uncleared_master
        
        total_source_items = sum(len(d['df']) for d in source_results.values())
        
        # Dynamically count matches by status across all sources
        counts = {}
        for data in source_results.values():
            for m in data['matches']:
                status = m.match_status
                counts[status] = counts.get(status, 0) + 1
                
        summary_data = [
            ['Metric', 'Value'],
            ['Report Date', datetime.now().strftime('%Y-%m-%d %H:%M:%S')],
            ['', ''],
            ['MASTER LEDGER / STATEMENT ITEMS', ''],
            ['Total Items', total_master],
            ['Cleared Items', cleared_master],
            ['Outstanding Items', uncleared_master],
            ['', ''],
            ['SOURCE STATEMENTS', ''],
            ['Total Source Items', total_source_items],
        ]
        
        # Append encountered status counts dynamically
        for status, count in sorted(counts.items()):
            summary_data.append([status, count])
            
        df_summary = pd.DataFrame(summary_data[1:], columns=summary_data[0])
        df_summary.to_excel(writer, sheet_name='Summary', index=False)
        
    @staticmethod
    def _write_master_ledger(writer, master_df: pd.DataFrame) -> None:
        """Write the master ledger or statement with its clearance statuses."""
        # Select columns to display
        display_cols = [
            'cleared_status', 'cleared_by', 'cleared_date',
            'statement_type', 'section', 'line_item', 'note_reference', 'current_value', 'comparative_value'
        ]
        
        # Dynamically append any other non-metadata columns in master_df that are not already in display_cols
        # (e.g. dynamic years/periods like "2024 Budget", "2023 Restated" etc.)
        for col in master_df.columns:
            if col not in display_cols and col not in [
                'transaction_date', 'description', 'debit_amount', 'credit_amount',
                'net_amount', 'running_balance', 'reference',
                '_source_row', '_extraction_timestamp', '_mapping_trace',
                'line_id', 'source_file', 'cleared_status', 'cleared_by', 'cleared_date',
                'row_type', 'confidence', 'is_duplicate_flag', 'exception_reason',
                'scale_multiplier', 'canonical_line_item', 'raw_line_item',
                'raw_current_value', 'raw_comparative_value'
            ] and not col.startswith('raw_'):
                display_cols.append(col)
                
        # Append the rest of standard fields
        rest_cols = [
            'transaction_date', 'description', 'debit_amount', 'credit_amount',
            'net_amount', 'running_balance', 'reference',
            '_source_row', '_extraction_timestamp', '_mapping_trace'
        ]
        for col in rest_cols:
            if col not in display_cols:
                display_cols.append(col)
                
        cols_to_use = [c for c in display_cols if c in master_df.columns]
        df_display = master_df[cols_to_use].copy()
        
        # Replace normalized values with raw display values if available
        if 'raw_current_value' in master_df.columns:
            df_display['current_value'] = master_df['raw_current_value']
        if 'raw_comparative_value' in master_df.columns:
            df_display['comparative_value'] = master_df['raw_comparative_value']
            
        for col in df_display.columns:
            raw_col = f"raw_{col}"
            if raw_col in master_df.columns:
                df_display[col] = master_df[raw_col]
        
        # Sort so Outstanding items are at the top
        if 'cleared_status' in df_display.columns:
            # Determine sorting columns
            sort_by = ['cleared_status']
            ascending = [False]
            
            if 'transaction_date' in df_display.columns:
                sort_by.append('transaction_date')
                ascending.append(True)
            elif 'line_item' in df_display.columns:
                sort_by.append('line_item')
                ascending.append(True)
                
            df_display.sort_values(
                by=sort_by, 
                ascending=ascending, 
                inplace=True
            )
            
        # Clean up columns to be standard capital case in header (optional, keep lowercase for matching audit trail)
        df_display.to_excel(writer, sheet_name='Master Ledger', index=False)
        
    @staticmethod
    def _write_institution_sheet(writer, source_name: str, source_df: pd.DataFrame, matches: List, master_df: pd.DataFrame) -> None:
        """Write a specific sheet for a single institution, handling statement mode vs transaction mode."""
        records = []
        is_statement = 'line_item' in source_df.columns
        
        for m in matches:
            s_idx = int(m.source_id) if m.source_id else -1
            m_idx = int(m.master_id) if m.master_id else -1
            
            s_row = source_df.iloc[s_idx] if s_idx >= 0 and s_idx < len(source_df) else {}
            m_row = master_df.iloc[m_idx] if m_idx >= 0 and m_idx < len(master_df) else {}
            
            if is_statement:
                # Statement row format
                curr_val = s_row.get('raw_current_value', s_row.get('current_value', ''))
                if curr_val and hasattr(curr_val, '__float__'):
                    curr_val = float(curr_val)
                    
                comp_val = s_row.get('raw_comparative_value', s_row.get('comparative_value', ''))
                if comp_val and hasattr(comp_val, '__float__'):
                    comp_val = float(comp_val)
                    
                amount_variance = m.amount_delta
                if amount_variance and hasattr(amount_variance, '__float__'):
                    amount_variance = float(amount_variance)
                    
                record = {
                    'Status': m.match_status,
                    'Statement Type': s_row.get('statement_type', ''),
                    'Section': s_row.get('section', ''),
                    'Line Item': s_row.get('line_item', ''),
                    'Note Ref': s_row.get('note_reference', ''),
                    'Current Year Value': curr_val,
                    'Comparative Year Value': comp_val,
                    'Matched To Master Line': m_row.get('line_item', '') if m_idx >= 0 else '',
                    'Amount Variance': amount_variance if m.match_status.startswith('Cleared') else '',
                    'Source Row': s_row.get('_source_row', '') if '_source_row' in s_row else '',
                    'Extraction Timestamp': s_row.get('_extraction_timestamp', '') if '_extraction_timestamp' in s_row else '',
                    'Mapping Trace': str(s_row.get('_mapping_trace', 'N/A'))[:100] if '_mapping_trace' in s_row else 'N/A'
                }
                
                # Append other dynamic columns
                for col in source_df.columns:
                    if col not in [
                        'current_value', 'comparative_value', 'statement_type', 'section', 
                        'subsection', 'line_item', 'note_reference', 'row_type', 'confidence', 
                        'is_duplicate_flag', 'exception_reason', 'line_id', 'source_file', 
                        '_source_row', '_extraction_timestamp', '_mapping_trace', 'scale_multiplier',
                        'canonical_line_item', 'raw_line_item', 'raw_current_value',
                        'raw_comparative_value'
                    ] and not col.startswith('raw_'):
                        raw_col = f"raw_{col}"
                        val = s_row.get(raw_col, s_row.get(col, ''))
                        if val and hasattr(val, '__float__'):
                            val = float(val)
                        record[col] = val
                        
                records.append(record)
            else:
                # Transaction row format
                net_amount = s_row.get('net_amount', '')
                if net_amount and hasattr(net_amount, '__float__'):
                    net_amount = float(net_amount)
                
                debit_amount = s_row.get('debit_amount', '')
                if debit_amount and hasattr(debit_amount, '__float__'):
                    debit_amount = float(debit_amount)
                
                credit_amount = s_row.get('credit_amount', '')
                if credit_amount and hasattr(credit_amount, '__float__'):
                    credit_amount = float(credit_amount)
                
                amount_variance = m.amount_delta
                if amount_variance and hasattr(amount_variance, '__float__'):
                    amount_variance = float(amount_variance)
                
                records.append({
                    'Status': m.match_status,
                    'Date': s_row.get('transaction_date', ''),
                    'Description': str(s_row.get('description', ''))[:60],
                    'Debit': debit_amount,
                    'Credit': credit_amount,
                    'Net Amount': net_amount,
                    'Reference': s_row.get('reference', ''),
                    'Matched To Master Ref': m_row.get('reference', '') if m_idx >= 0 else '',
                    'Master Date': m_row.get('transaction_date', '') if m_idx >= 0 else '',
                    'Date Variance': m.date_delta if m.match_status.startswith('Cleared') else '',
                    'Amount Variance': amount_variance if m.match_status.startswith('Cleared') else '',
                    'Source Row': s_row.get('_source_row', '') if '_source_row' in s_row else '',
                    'Extraction Timestamp': s_row.get('_extraction_timestamp', '') if '_extraction_timestamp' in s_row else '',
                    'Mapping Trace': str(s_row.get('_mapping_trace', 'N/A'))[:100] if '_mapping_trace' in s_row else 'N/A'
                })
            
        if records:
            df_inst = pd.DataFrame(records)
            df_inst.sort_values(by=['Status'], ascending=False, inplace=True)
            
            # Clean up sheet name (Excel limit is 31 chars)
            safe_name = source_name.replace('/', '_').replace('\\', '_')
            if len(safe_name) > 28:
                safe_name = safe_name[:28] + "..."
                
            df_inst.to_excel(writer, sheet_name=f"Recon - {safe_name}", index=False)
            
    @staticmethod
    def _write_exceptions_sheet(writer, exceptions: List) -> None:
        """Write exceptions sheet for rows that couldn't be normalized."""
        exc_records = []
        for exc in exceptions:
            exc_records.append({
                'Source File': exc.get('source_file', ''),
                'Transaction ID': exc.get('transaction_id', '')[:30],
                'Row Index': exc.get('row_index', ''),
                'Reason': exc.get('exception_reason', ''),
                'Details': str(exc.get('row_data', ''))[:100]
            })
        
        if exc_records:
            df_exc = pd.DataFrame(exc_records)
            df_exc.to_excel(writer, sheet_name='Exceptions', index=False)
            
    @staticmethod
    def _write_duplicates_sheet(writer, duplicates: List) -> None:
        """Write duplicates sheet."""
        dup_records = []
        for dup in duplicates:
            amount = dup.get('amount', '')
            if amount and hasattr(amount, '__float__'):
                amount = float(amount)
                
            dup_records.append({
                'Repeated Source': dup.get('source', ''),
                'Original Clearing Source': dup.get('original_clearing_source', 'Same File / Pre-Normalization'),
                'Transaction ID': dup.get('transaction_id', ''),
                'Date': dup.get('date', ''),
                'Description': dup.get('description', ''),
                'Amount': amount,
                'Master Matched ID': dup.get('master_matched_id', 'N/A')
            })
        
        if dup_records:
            df_dups = pd.DataFrame(dup_records)
            df_dups.to_excel(writer, sheet_name='Duplicates', index=False)
