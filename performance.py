"""
Performance Tracker for Polymarket Trading
Daily/weekly/monthly reports and analytics
"""
import os
import sys
import json
import logging
import statistics
from datetime import datetime, timedelta, date
from typing import Optional, List, Dict, Any
from collections import defaultdict
from dataclasses import dataclass

sys.path.insert(0, os.path.dirname(__file__))

from database import get_connection, transaction
from paper_trader import PaperTrader

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@dataclass
class PerformanceReport:
    """Performance report summary"""
    period: str
    start_date: str
    end_date: str
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    total_pnl: float
    starting_balance: float
    ending_balance: float
    return_pct: float
    sharpe_ratio: float
    max_drawdown: float
    best_trade: float
    worst_trade: float
    avg_trade_pnl: float
    strategy_breakdown: Dict[str, Any]
    category_breakdown: Dict[str, Any]


class PerformanceTracker:
    """Track and report trading performance"""
    
    def __init__(self):
        self.conn = get_connection()
    
    def __del__(self):
        if self.conn:
            self.conn.close()
    
    def record_daily_performance(self, date_str: Optional[str] = None):
        """Record daily performance metrics"""
        if date_str is None:
            date_str = date.today().isoformat()
        
        trader = PaperTrader()
        stats = trader.get_performance_stats()
        
        # Get strategy breakdown
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT strategy, COUNT(*) as trades, SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins,
                   SUM(pnl) as total_pnl
            FROM trades 
            WHERE status = 'CLOSED' 
            AND closed_at >= ? 
            AND closed_at < ?
            GROUP BY strategy
        ''', (date_str, date_str + ' 23:59:59'))
        
        strategy_breakdown = {}
        for row in cursor.fetchall():
            strategy_breakdown[row['strategy']] = {
                'trades': row['trades'],
                'wins': row['wins'],
                'pnl': row['total_pnl'] or 0
            }
        
        # Record in database
        with transaction() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT OR REPLACE INTO performance 
                (date, trades, wins, losses, pnl, balance)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (
                date_str,
                stats['total_trades'],
                stats['winning_trades'],
                stats['losing_trades'],
                stats['total_pnl'],
                stats['balance']
            ))
        
        return {
            'date': date_str,
            'stats': stats,
            'strategies': strategy_breakdown
        }
    
    def get_daily_stats(self, start_date: str, end_date: str) -> List[Dict[str, Any]]:
        """Get daily stats for a date range"""
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT * FROM performance 
            WHERE date >= ? AND date <= ?
            ORDER BY date ASC
        ''', (start_date, end_date))
        
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    
    def get_weekly_report(self, week_offset: int = 0) -> PerformanceReport:
        """Generate weekly performance report"""
        today = date.today()
        week_start = today - timedelta(days=today.weekday() + 7 * week_offset)
        week_end = week_start + timedelta(days=6)
        
        return self._generate_report(week_start.isoformat(), week_end.isoformat(), 'Weekly')
    
    def get_monthly_report(self, month_offset: int = 0) -> PerformanceReport:
        """Generate monthly performance report"""
        today = date.today()
        first_day = today.replace(day=1) - timedelta(days=32 * month_offset)
        month_start = first_day.replace(day=1)
        
        if month_offset == 0:
            month_end = today
        else:
            next_month = month_start + timedelta(days=32)
            month_end = next_month.replace(day=1) - timedelta(days=1)
        
        return self._generate_report(month_start.isoformat(), month_end.isoformat(), 'Monthly')
    
    def _generate_report(
        self,
        start_date: str,
        end_date: str,
        period_name: str
    ) -> PerformanceReport:
        """Generate a performance report for a period"""
        cursor = self.conn.cursor()
        
        # Get trades in period
        cursor.execute('''
            SELECT * FROM trades 
            WHERE status = 'CLOSED'
            AND closed_at >= ?
            AND closed_at <= ?
        ''', (start_date, end_date + ' 23:59:59'))
        
        trades = []
        for row in cursor.fetchall():
            trades.append({
                'id': row['id'],
                'market_id': row['market_id'],
                'strategy': row['strategy'],
                'side': row['side'],
                'pnl': row['pnl'] or 0,
                'return_pct': (row['pnl'] or 0) / (row['quantity'] * row['entry_price']) if row['quantity'] and row['entry_price'] else 0
            })
        
        # Calculate stats
        total_trades = len(trades)
        winning_trades = sum(1 for t in trades if t['pnl'] > 0)
        losing_trades = total_trades - winning_trades
        win_rate = winning_trades / total_trades if total_trades > 0 else 0
        total_pnl = sum(t['pnl'] for t in trades)
        
        returns = [t['return_pct'] for t in trades]
        avg_return = statistics.mean(returns) if returns else 0
        
        # Sharpe ratio (annualized)
        if len(returns) >= 2 and statistics.stdev(returns) > 0:
            daily_sharpe = avg_return / statistics.stdev(returns)
            sharpe_ratio = daily_sharpe * (252 ** 0.5)
        else:
            sharpe_ratio = 0
        
        # Max drawdown from trades
        sorted_trades = sorted(trades, key=lambda x: x['return_pct'])
        worst_trade = sorted_trades[0]['return_pct'] if sorted_trades else 0
        best_trade = sorted_trades[-1]['return_pct'] if sorted_trades else 0
        
        # Strategy breakdown
        strategy_stats = defaultdict(lambda: {'trades': 0, 'wins': 0, 'pnl': 0})
        for t in trades:
            strat = t['strategy'] or 'unknown'
            strategy_stats[strat]['trades'] += 1
            if t['pnl'] > 0:
                strategy_stats[strat]['wins'] += 1
            strategy_stats[strat]['pnl'] += t['pnl']
        
        # Category breakdown
        cursor.execute('''
            SELECT m.category, COUNT(*) as trades, SUM(t.pnl) as pnl
            FROM trades t
            JOIN markets m ON t.market_id = m.id
            WHERE t.status = 'CLOSED'
            AND t.closed_at >= ?
            AND t.closed_at <= ?
            GROUP BY m.category
        ''', (start_date, end_date + ' 23:59:59'))
        
        category_breakdown = {}
        for row in cursor.fetchall():
            category_breakdown[row['category'] or 'Unknown'] = {
                'trades': row['trades'],
                'pnl': row['pnl'] or 0
            }
        
        # Get balance
        cursor.execute('SELECT balance FROM performance WHERE date = ?', (end_date,))
        result = cursor.fetchone()
        ending_balance = result['balance'] if result else 10000
        
        cursor.execute('SELECT balance FROM performance WHERE date = ?', (start_date,))
        result = cursor.fetchone()
        starting_balance = result['balance'] if result else 10000
        
        return_pct = (ending_balance - starting_balance) / starting_balance if starting_balance > 0 else 0
        
        return PerformanceReport(
            period=period_name,
            start_date=start_date,
            end_date=end_date,
            total_trades=total_trades,
            winning_trades=winning_trades,
            losing_trades=losing_trades,
            win_rate=win_rate,
            total_pnl=total_pnl,
            starting_balance=starting_balance,
            ending_balance=ending_balance,
            return_pct=return_pct,
            sharpe_ratio=sharpe_ratio,
            max_drawdown=0,  # Would need more complex calculation
            best_trade=best_trade,
            worst_trade=worst_trade,
            avg_trade_pnl=total_pnl / total_trades if total_trades > 0 else 0,
            strategy_breakdown=dict(strategy_stats),
            category_breakdown=category_breakdown
        )
    
    def get_trade_journal(
        self,
        limit: int = 100,
        strategy: Optional[str] = None,
        start_date: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """Get trade journal with reasoning"""
        cursor = self.conn.cursor()
        
        query = '''
            SELECT t.*, m.title as market_title, m.category
            FROM trades t
            JOIN markets m ON t.market_id = m.id
            WHERE t.status = 'CLOSED'
        '''
        params = []
        
        if strategy:
            query += ' AND t.strategy = ?'
            params.append(strategy)
        
        if start_date:
            query += ' AND t.closed_at >= ?'
            params.append(start_date)
        
        query += ' ORDER BY t.closed_at DESC LIMIT ?'
        params.append(limit)
        
        cursor.execute(query, params)
        
        journal = []
        for row in cursor.fetchall():
            journal.append({
                'id': row['id'],
                'date': row['closed_at'][:10] if row['closed_at'] else None,
                'market': row['market_title'],
                'category': row['category'],
                'strategy': row['strategy'],
                'side': row['side'],
                'quantity': row['quantity'],
                'entry_price': row['entry_price'],
                'exit_price': row['exit_price'],
                'pnl': row['pnl'],
                'return_pct': f"{(row['pnl'] or 0) / (row['quantity'] * row['entry_price']) * 100:.1f}%" if row['quantity'] and row['entry_price'] else "0%",
                'rationale': row['rationale'],
                'status': 'WIN' if row['pnl'] and row['pnl'] > 0 else 'LOSS'
            })
        
        return journal
    
    def generate_summary_dashboard(self) -> Dict[str, Any]:
        """Generate summary dashboard data"""
        cursor = self.conn.cursor()
        
        # All-time stats
        cursor.execute('''
            SELECT COUNT(*) as total, 
                   SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins,
                   SUM(pnl) as total_pnl,
                   MAX(pnl) as best_trade,
                   MIN(pnl) as worst_trade
            FROM trades WHERE status = 'CLOSED'
        ''')
        all_time = cursor.fetchone()
        
        # Recent performance (last 30 days)
        thirty_days_ago = (date.today() - timedelta(days=30)).isoformat()
        cursor.execute('''
            SELECT COUNT(*) as total, 
                   SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins,
                   SUM(pnl) as total_pnl
            FROM trades 
            WHERE status = 'CLOSED' AND closed_at >= ?
        ''', (thirty_days_ago,))
        recent = cursor.fetchone()
        
        # Open positions
        cursor.execute('SELECT COUNT(*) FROM trades WHERE status = "OPEN"')
        open_positions = cursor.fetchone()[0]
        
        # By strategy
        cursor.execute('''
            SELECT strategy, COUNT(*) as trades, SUM(pnl) as pnl
            FROM trades WHERE status = 'CLOSED'
            GROUP BY strategy
        ''')
        by_strategy = {}
        for row in cursor.fetchall():
            by_strategy[row['strategy'] or 'unknown'] = {
                'trades': row['trades'],
                'pnl': row['pnl'] or 0
            }
        
        # By category
        cursor.execute('''
            SELECT m.category, COUNT(*) as trades, SUM(t.pnl) as pnl
            FROM trades t
            JOIN markets m ON t.market_id = m.id
            WHERE t.status = 'CLOSED'
            GROUP BY m.category
        ''')
        by_category = {}
        for row in cursor.fetchall():
            by_category[row['category'] or 'Unknown'] = {
                'trades': row['trades'],
                'pnl': row['pnl'] or 0
            }
        
        return {
            'all_time': {
                'total_trades': all_time['total'] or 0,
                'winning_trades': all_time['wins'] or 0,
                'win_rate': (all_time['wins'] / all_time['total'] * 100) if all_time['total'] else 0,
                'total_pnl': all_time['total_pnl'] or 0,
                'best_trade': all_time['best_trade'] or 0,
                'worst_trade': all_time['worst_trade'] or 0
            },
            'last_30_days': {
                'total_trades': recent['total'] or 0,
                'winning_trades': recent['wins'] or 0,
                'win_rate': (recent['wins'] / recent['total'] * 100) if recent['total'] else 0,
                'total_pnl': recent['total_pnl'] or 0
            },
            'open_positions': open_positions,
            'by_strategy': by_strategy,
            'by_category': by_category
        }
    
    def export_performance_csv(self, filepath: str):
        """Export performance data to CSV"""
        cursor = self.conn.cursor()
        cursor.execute('SELECT * FROM performance ORDER BY date ASC')
        
        import csv
        
        with open(filepath, 'w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['date', 'trades', 'wins', 'losses', 'pnl', 'balance'])
            
            for row in cursor.fetchall():
                writer.writerow([
                    row['date'],
                    row['trades'],
                    row['wins'],
                    row['losses'],
                    row['pnl'],
                    row['balance']
                ])
        
        logger.info(f"Exported performance data to {filepath}")


def print_weekly_report():
    """Print weekly report"""
    tracker = PerformanceTracker()
    report = tracker.get_weekly_report()
    
    print("\n" + "=" * 60)
    print(f"WEEKLY PERFORMANCE REPORT")
    print("=" * 60)
    print(f"Period: {report.start_date} to {report.end_date}")
    print(f"Trades: {report.total_trades} ({report.winning_trades}W/{report.losing_trades}L)")
    print(f"Win Rate: {report.win_rate:.1%}")
    print(f"P&L: ${report.total_pnl:,.2f}")
    print(f"Balance: ${report.starting_balance:,.2f} -> ${report.ending_balance:,.2f}")
    print(f"Return: {report.return_pct:.1%}")
    print(f"Sharpe: {report.sharpe_ratio:.2f}")
    
    if report.strategy_breakdown:
        print("\nBy Strategy:")
        for strat, data in report.strategy_breakdown.items():
            print(f"  {strat}: {data['trades']} trades, ${data['pnl']:,.2f}")
    
    if report.category_breakdown:
        print("\nBy Category:")
        for cat, data in report.category_breakdown.items():
            print(f"  {cat}: {data['trades']} trades, ${data['pnl']:,.2f}")


def print_monthly_report():
    """Print monthly report"""
    tracker = PerformanceTracker()
    report = tracker.get_monthly_report()
    
    print("\n" + "=" * 60)
    print(f"MONTHLY PERFORMANCE REPORT")
    print("=" * 60)
    print(f"Period: {report.start_date} to {report.end_date}")
    print(f"Trades: {report.total_trades} ({report.winning_trades}W/{report.losing_trades}L)")
    print(f"Win Rate: {report.win_rate:.1%}")
    print(f"P&L: ${report.total_pnl:,.2f}")
    print(f"Balance: ${report.starting_balance:,.2f} -> ${report.ending_balance:,.2f}")
    print(f"Return: {report.return_pct:.1%}")
    print(f"Sharpe: {report.sharpe_ratio:.2f}")


if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='Polymarket Performance Tracking')
    parser.add_argument('--daily', action='store_true', help='Record daily performance')
    parser.add_argument('--weekly', action='store_true', help='Show weekly report')
    parser.add_argument('--monthly', action='store_true', help='Show monthly report')
    parser.add_argument('--journal', action='store_true', help='Show trade journal')
    parser.add_argument('--dashboard', action='store_true', help='Show summary dashboard')
    parser.add_argument('--json', action='store_true', help='Output as JSON')
    parser.add_argument('--limit', type=int, default=50, help='Journal limit')
    
    args = parser.parse_args()
    
    tracker = PerformanceTracker()
    
    if args.daily:
        result = tracker.record_daily_performance()
        print(json.dumps(result, indent=2))
    
    elif args.weekly:
        report = tracker.get_weekly_report()
        if args.json:
            print(json.dumps({
                'period': report.period,
                'start_date': report.start_date,
                'end_date': report.end_date,
                'total_trades': report.total_trades,
                'win_rate': report.win_rate,
                'total_pnl': report.total_pnl,
                'return_pct': report.return_pct
            }, indent=2))
        else:
            print_weekly_report()
    
    elif args.monthly:
        report = tracker.get_monthly_report()
        if args.json:
            print(json.dumps({
                'period': report.period,
                'start_date': report.start_date,
                'end_date': report.end_date,
                'total_trades': report.total_trades,
                'win_rate': report.win_rate,
                'total_pnl': report.total_pnl,
                'return_pct': report.return_pct
            }, indent=2))
        else:
            print_monthly_report()
    
    elif args.journal:
        journal = tracker.get_trade_journal(limit=args.limit)
        for trade in journal[:10]:
            print(f"{trade['date']}: {trade['market'][:40]}")
            print(f"  {trade['side']} {trade['quantity']} @ {trade['entry_price']:.2f} -> {trade['exit_price']:.2f}")
            print(f"  P&L: ${trade['pnl']:.2f} ({trade['return_pct']}) - {trade['rationale'][:50]}")
            print()
    
    elif args.dashboard:
        dashboard = tracker.generate_summary_dashboard()
        print(json.dumps(dashboard, indent=2))
    
    else:
        parser.print_help()
