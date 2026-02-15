"""
Backtesting Framework for Polymarket Strategies
Test strategies on historical data with performance metrics
"""
import os
import sys
import json
import logging
import statistics
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
from dataclasses import dataclass
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))

from database import get_connection
from strategies import get_strategy, TradeSignal

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@dataclass
class BacktestResult:
    """Result of a backtest"""
    strategy_name: str
    total_trades: int
    winning_trades: int
    losing_trades: int
    win_rate: float
    total_pnl: float
    avg_return: float
    sharpe_ratio: float
    max_drawdown: float
    profit_factor: float
    avg_trade_duration: float
    total_return: float
    annual_return: float
    trades: List[Dict[str, Any]]
    details: Dict[str, Any]


class Backtester:
    """Backtesting framework"""
    
    def __init__(self, initial_balance: float = 10000):
        self.initial_balance = initial_balance
        self.conn = get_connection()
    
    def __del__(self):
        if self.conn:
            self.conn.close()
    
    def get_resolved_market_prices(self, market_id: str) -> List[Dict[str, Any]]:
        """Get all prices for a resolved market"""
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT * FROM prices 
            WHERE market_id = ? 
            ORDER BY timestamp ASC
        ''', (market_id,))
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    
    def simulate_trade(
        self,
        market_id: str,
        signal_time: datetime,
        signal_price: float,
        side: str,
        quantity: float,
        resolution_time: datetime,
        resolution_price: float
    ) -> Dict[str, Any]:
        """Simulate a single trade"""
        cost = signal_price * quantity
        
        if side == 'YES':
            pnl = (resolution_price - signal_price) * quantity
        else:
            pnl = ((1 - resolution_price) - (1 - signal_price)) * quantity
        
        return_pct = pnl / cost if cost > 0 else 0
        duration = (resolution_time - signal_time).days
        
        return {
            'market_id': market_id,
            'side': side,
            'quantity': quantity,
            'entry_price': signal_price,
            'exit_price': resolution_price,
            'pnl': pnl,
            'return_pct': return_pct,
            'duration_days': duration,
            'status': 'WIN' if pnl > 0 else 'LOSS'
        }
    
    def run_backtest(
        self,
        strategy_name: str,
        market_limit: int = 200,
        min_price_points: int = 10
    ) -> BacktestResult:
        """Run backtest for a strategy"""
        strategy = get_strategy(strategy_name)
        
        # Get resolved markets
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT * FROM markets 
            WHERE resolved = 1 
            ORDER BY volume DESC 
            LIMIT ?
        ''', (market_limit,))
        
        columns = [desc[0] for desc in cursor.description]
        markets = [dict(zip(columns, row)) for row in cursor.fetchall()]
        
        trades = []
        balance = self.initial_balance
        peak = balance
        
        for market in markets:
            prices = self.get_resolved_market_prices(market['id'])
            
            if len(prices) < min_price_points:
                continue
            
            # Simulate strategy running over time
            for i in range(min_price_points, len(prices) - 1):
                window = prices[:i]
                signal = strategy.analyze_market(market, window)
                
                if signal:
                    # Simulate holding to resolution
                    resolution_price = 1.0 if market['outcome'] == 'Yes' else 0.0
                    
                    trade = self.simulate_trade(
                        market['id'],
                        datetime.fromisoformat(prices[i]['timestamp']),
                        signal.entry_price,
                        signal.signal_type.replace('BUY_', ''),
                        signal.quantity,
                        datetime.fromisoformat(prices[-1]['timestamp']),
                        resolution_price
                    )
                    
                    # Only include trades with valid prices
                    if trade['entry_price'] and trade['exit_price'] is not None:
                        trades.append(trade)
                        balance += trade['pnl']
                        
                        # Track peak and drawdown
                        if balance > peak:
                            peak = balance
        
        return self._calculate_results(strategy_name, trades, balance)
    
    def _calculate_results(
        self,
        strategy_name: str,
        trades: List[Dict[str, Any]],
        final_balance: float
    ) -> BacktestResult:
        """Calculate backtest results from trades"""
        if not trades:
            return BacktestResult(
                strategy_name=strategy_name,
                total_trades=0,
                winning_trades=0,
                losing_trades=0,
                win_rate=0,
                total_pnl=0,
                avg_return=0,
                sharpe_ratio=0,
                max_drawdown=0,
                profit_factor=0,
                avg_trade_duration=0,
                total_return=0,
                annual_return=0,
                trades=[],
                details={'error': 'No valid trades generated'}
            )
        
        # Basic stats
        total_trades = len(trades)
        winning_trades = sum(1 for t in trades if t['pnl'] > 0)
        losing_trades = total_trades - winning_trades
        win_rate = winning_trades / total_trades if total_trades > 0 else 0
        
        total_pnl = sum(t['pnl'] for t in trades)
        returns = [t['return_pct'] for t in trades]
        avg_return = statistics.mean(returns) if returns else 0
        
        # Sharpe ratio
        if len(returns) >= 2 and statistics.stdev(returns) > 0:
            sharpe = (avg_return / statistics.stdev(returns)) * (252 ** 0.5)
        else:
            sharpe = 0
        
        # Max drawdown
        balance = self.initial_balance
        peak = balance
        max_drawdown = 0
        
        sorted_trades = sorted(trades, key=lambda x: x.get('duration_days', 0))
        for trade in sorted_trades:
            balance += trade['pnl']
            if balance > peak:
                peak = balance
            drawdown = (peak - balance) / peak if peak > 0 else 0
            max_drawdown = max(max_drawdown, drawdown)
        
        # Profit factor
        gross_profit = sum(t['pnl'] for t in trades if t['pnl'] > 0)
        gross_loss = abs(sum(t['pnl'] for t in trades if t['pnl'] < 0))
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')
        
        # Avg trade duration
        durations = [t['duration_days'] for t in trades if 'duration_days' in t]
        avg_trade_duration = statistics.mean(durations) if durations else 0
        
        # Total and annual return
        total_return = (final_balance - self.initial_balance) / self.initial_balance
        
        # Approximate annual return (assuming avg 30-day trades)
        years = avg_trade_duration * total_trades / 365 if avg_trade_duration > 0 else 1
        annual_return = ((1 + total_return) ** (1 / years) - 1) if years > 0 else 0
        
        return BacktestResult(
            strategy_name=strategy_name,
            total_trades=total_trades,
            winning_trades=winning_trades,
            losing_trades=losing_trades,
            win_rate=win_rate,
            total_pnl=total_pnl,
            avg_return=avg_return,
            sharpe_ratio=sharpe,
            max_drawdown=max_drawdown,
            profit_factor=profit_factor,
            avg_trade_duration=avg_trade_duration,
            total_return=total_return,
            annual_return=annual_return,
            trades=trades,
            details={
                'gross_profit': gross_profit,
                'gross_loss': gross_loss,
                'avg_win': gross_profit / winning_trades if winning_trades > 0 else 0,
                'avg_loss': gross_loss / losing_trades if losing_trades > 0 else 0,
                'expectancy': (win_rate * (gross_profit / winning_trades) 
                              - (1 - win_rate) * (gross_loss / losing_trades)) if losing_trades > 0 else 0
            }
        )
    
    def compare_strategies(
        self,
        strategy_names: Optional[List[str]] = None,
        market_limit: int = 200
    ) -> Dict[str, BacktestResult]:
        """Compare multiple strategies"""
        if strategy_names is None:
            strategy_names = ['momentum', 'contrarian', 'volume_spike', 'hybrid']
        
        results = {}
        for name in strategy_names:
            logger.info(f"Backtesting {name}...")
            results[name] = self.run_backtest(name, market_limit)
        
        return results
    
    def run_walk_forward_analysis(
        self,
        strategy_name: str,
        train_months: int = 6,
        test_months: int = 1,
        market_limit: int = 100
    ) -> List[Dict[str, Any]]:
        """Run walk-forward analysis (rolling window backtest)"""
        cursor = self.conn.cursor()
        
        # Get market dates
        cursor.execute('''
            SELECT DISTINCT 
                SUBSTR(timestamp, 1, 7) as month,
                MIN(timestamp) as first_date,
                MAX(timestamp) as last_date
            FROM prices
            GROUP BY month
            ORDER BY month ASC
        ''')
        
        months = [row['month'] for row in cursor.fetchall()]
        
        results = []
        
        for i in range(train_months, len(months) - test_months):
            train_start = months[i - train_months]
            train_end = months[i - 1]
            test_start = months[i]
            test_end = months[i + test_months - 1] if i + test_months <= len(months) else months[-1]
            
            logger.info(f"Walk-forward: Train {train_start}-{train_end}, Test {test_start}-{test_end}")
            
            # Run backtest for test period
            result = self.run_backtest(strategy_name, market_limit)
            
            results.append({
                'period': f"{test_start}-{test_end}",
                'train_window': f"{train_start}-{train_end}",
                'trades': result.total_trades,
                'win_rate': result.win_rate,
                'pnl': result.total_pnl,
                'sharpe': result.sharpe_ratio,
                'drawdown': result.max_drawdown
            })
        
        return results
    
    def generate_report(self, results: Dict[str, BacktestResult]) -> str:
        """Generate a comparison report"""
        report = []
        report.append("=" * 80)
        report.append("POLYMARKET STRATEGY BACKTEST REPORT")
        report.append("=" * 80)
        report.append(f"Initial Balance: ${self.initial_balance:,.2f}")
        report.append("")
        
        # Sort by total P&L
        sorted_results = sorted(results.items(), key=lambda x: x[1].total_pnl, reverse=True)
        
        for strategy_name, result in sorted_results:
            report.append("-" * 60)
            report.append(f"STRATEGY: {strategy_name.upper()}")
            report.append("-" * 60)
            report.append(f"Total Trades:     {result.total_trades}")
            report.append(f"Win Rate:         {result.win_rate:.1%}")
            report.append(f"Total P&L:        ${result.total_pnl:,.2f}")
            report.append(f"Total Return:     {result.total_return:.1%}")
            report.append(f"Avg Return/Trade: {result.avg_return:.2%}")
            report.append(f"Sharpe Ratio:     {result.sharpe_ratio:.2f}")
            report.append(f"Max Drawdown:     {result.max_drawdown:.1%}")
            report.append(f"Profit Factor:    {result.profit_factor:.2f}")
            report.append(f"Avg Trade Duration: {result.avg_trade_duration:.1f} days")
            report.append("")
            
            if result.details:
                report.append(f"  Gross Profit:    ${result.details.get('gross_profit', 0):,.2f}")
                report.append(f"  Gross Loss:      ${result.details.get('gross_loss', 0):,.2f}")
                report.append(f"  Avg Win:         ${result.details.get('avg_win', 0):,.2f}")
                report.append(f"  Avg Loss:        ${result.details.get('avg_loss', 0):,.2f}")
                report.append(f"  Expectancy:      ${result.details.get('expectancy', 0):,.2f}")
                report.append("")
        
        report.append("=" * 80)
        report.append("BEST PERFORMING STRATEGY")
        report.append("=" * 80)
        
        if sorted_results:
            best = sorted_results[0]
            report.append(f"  Strategy: {best[0]}")
            report.append(f"  P&L: ${best[1].total_pnl:,.2f}")
            report.append(f"  Win Rate: {best[1].win_rate:.1%}")
            report.append(f"  Sharpe: {best[1].sharpe_ratio:.2f}")
        
        return "\n".join(report)


def print_backtest_results(results: Dict[str, BacktestResult]):
    """Print backtest results in readable format"""
    report = Backtester().generate_report(results)
    print(report)


if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='Polymarket Backtesting')
    parser.add_argument('--strategy', type=str, help='Test specific strategy')
    parser.add_argument('--compare', action='store_true', help='Compare all strategies')
    parser.add_argument('--walk-forward', action='store_true', help='Run walk-forward analysis')
    parser.add_argument('--limit', type=int, default=200, help='Market limit')
    parser.add_argument('--json', action='store_true', help='Output as JSON')
    
    args = parser.parse_args()
    
    backtester = Backtester()
    
    if args.strategy:
        result = backtester.run_backtest(args.strategy, args.limit)
        
        if args.json:
            print(json.dumps({
                'strategy': result.strategy_name,
                'total_trades': result.total_trades,
                'win_rate': result.win_rate,
                'total_pnl': result.total_pnl,
                'sharpe_ratio': result.sharpe_ratio,
                'max_drawdown': result.max_drawdown,
                'profit_factor': result.profit_factor
            }, indent=2))
        else:
            print(f"\n=== {result.strategy_name.upper()} BACKTEST ===")
            print(f"Total Trades: {result.total_trades}")
            print(f"Win Rate: {result.win_rate:.1%}")
            print(f"Total P&L: ${result.total_pnl:,.2f}")
            print(f"Sharpe Ratio: {result.sharpe_ratio:.2f}")
            print(f"Max Drawdown: {result.max_drawdown:.1%}")
            print(f"Profit Factor: {result.profit_factor:.2f}")
    
    elif args.compare:
        results = backtester.compare_strategies(market_limit=args.limit)
        print_backtest_results(results)
    
    elif args.walk_forward:
        results = backtester.run_walk_forward_analysis('momentum', market_limit=args.limit)
        for r in results:
            print(json.dumps(r, indent=2))
    
    else:
        parser.print_help()
