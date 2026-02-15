"""
Paper Trading Simulator for Polymarket
Simulates trades with virtual money ($10,000 starting balance)
"""
import os
import sys
import json
import logging
import statistics
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
from dataclasses import dataclass, field
from contextlib import contextmanager

sys.path.insert(0, os.path.dirname(__file__))

from database import get_connection, transaction
from strategies import TradeSignal, get_strategy

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

INITIAL_BALANCE = 10000.0


@dataclass
class Position:
    """Open position"""
    trade_id: int
    market_id: str
    market_title: str
    side: str  # YES or NO
    quantity: float
    entry_price: float
    current_price: float
    strategy: str
    opened_at: str
    unrealized_pnl: float = 0.0
    
    def update_price(self, new_price: float):
        """Update current price and calculate unrealized P&L"""
        self.current_price = new_price
        if self.side == 'YES':
            self.unrealized_pnl = (new_price - self.entry_price) * self.quantity
        else:
            self.unrealized_pnl = ((1 - new_price) - (1 - self.entry_price)) * self.quantity


@dataclass
class Trade:
    """Completed trade record"""
    id: int
    market_id: str
    market_title: str
    strategy: str
    side: str
    quantity: float
    entry_price: float
    exit_price: float
    pnl: float
    return_pct: float
    opened_at: str
    closed_at: str
    rationale: str
    status: str = 'CLOSED'


class PaperTrader:
    """Paper trading simulator"""
    
    def __init__(self, initial_balance: float = INITIAL_BALANCE):
        self.balance = initial_balance
        self.initial_balance = initial_balance
        self.positions: Dict[str, Position] = {}  # market_id -> Position
        self.trades: List[Trade] = []
        self.conn = get_connection()
        self._load_from_db()
    
    def _load_from_db(self):
        """Load existing positions and trades from database"""
        cursor = self.conn.cursor()
        
        # Load open positions
        cursor.execute('''
            SELECT * FROM trades WHERE status = 'OPEN'
        ''')
        for row in cursor.fetchall():
            position = Position(
                trade_id=row['id'],
                market_id=row['market_id'],
                market_title='',  # Will fetch separately if needed
                side=row['side'],
                quantity=row['quantity'] or 0,
                entry_price=row['entry_price'],
                current_price=row['entry_price'],
                strategy='',  # Will fetch
                opened_at=row['created_at'],
                unrealized_pnl=0
            )
            self.positions[position.market_id] = position
        
        # Load closed trades
        cursor.execute('''
            SELECT * FROM trades WHERE status = 'CLOSED' ORDER BY closed_at DESC
        ''')
        for row in cursor.fetchall():
            trade = Trade(
                id=row['id'],
                market_id=row['market_id'],
                market_title='',  # Will fetch separately
                strategy=row['strategy'] or '',
                side=row['side'],
                quantity=row['quantity'] or 0,
                entry_price=row['entry_price'],
                exit_price=row['exit_price'] or 0,
                pnl=row['pnl'] or 0,
                return_pct=(row['pnl'] or 0) / (row['quantity'] * row['entry_price']) if row['quantity'] and row['entry_price'] else 0,
                opened_at=row['created_at'],
                closed_at=row['closed_at'] or '',
                rationale=row['rationale'] or ''
            )
            self.trades.append(trade)
    
    def get_market_price(self, market_id: str) -> Optional[float]:
        """Get current price for a market"""
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT yes_price FROM prices 
            WHERE market_id = ? 
            ORDER BY timestamp DESC LIMIT 1
        ''', (market_id,))
        result = cursor.fetchone()
        return result['yes_price'] if result else None
    
    def get_market_title(self, market_id: str) -> str:
        """Get market title"""
        cursor = self.conn.cursor()
        cursor.execute('SELECT title FROM markets WHERE id = ?', (market_id,))
        result = cursor.fetchone()
        return result['title'] if result else 'Unknown'
    
    def execute_trade(self, signal: TradeSignal) -> Optional[Trade]:
        """Execute a trade based on signal"""
        # Check if we already have a position
        if signal.market_id in self.positions:
            logger.warning(f"Already have position in {signal.market_id}")
            return None
        
        # Calculate cost
        cost = signal.entry_price * signal.quantity
        
        if cost > self.balance:
            logger.warning(f"Insufficient balance: {self.balance:.2f} < {cost:.2f}")
            return None
        
        # Execute trade
        self.balance -= cost
        
        # Create position
        position = Position(
            trade_id=0,  # Will get ID after DB insert
            market_id=signal.market_id,
            market_title=signal.market_title,
            side='YES' if signal.signal_type == 'BUY_YES' else 'NO',
            quantity=signal.quantity,
            entry_price=signal.entry_price,
            current_price=signal.entry_price,
            strategy=signal.rationale.split(':')[0] if ':' in signal.rationale else 'unknown',
            opened_at=datetime.now().isoformat()
        )
        
        # Save to database
        with transaction() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO trades 
                (market_id, side, amount, quantity, entry_price, strategy, rationale, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'OPEN')
            ''', (
                signal.market_id,
                position.side,
                cost,
                position.quantity,
                position.entry_price,
                position.strategy,
                signal.rationale
            ))
            position.trade_id = cursor.lastrowid
        
        self.positions[signal.market_id] = position
        
        logger.info(f"Opened position: {position.side} {position.quantity}@{position.entry_price:.2f}")
        logger.info(f"Balance: {self.balance:.2f}")
        
        return None  # Return position, not trade yet
    
    def close_position(self, market_id: str, exit_price: Optional[float] = None, 
                       reason: str = "Manual close") -> Optional[Trade]:
        """Close a position"""
        if market_id not in self.positions:
            logger.warning(f"No position for market {market_id}")
            return None
        
        position = self.positions[market_id]
        
        # Get exit price
        if exit_price is None:
            exit_price = self.get_market_price(market_id)
        
        if exit_price is None:
            logger.error(f"Cannot get price for {market_id}")
            return None
        
        # Calculate P&L
        if position.side == 'YES':
            pnl = (exit_price - position.entry_price) * position.quantity
        else:
            pnl = ((1 - exit_price) - (1 - position.entry_price)) * position.quantity
        
        # Return on trade
        cost = position.entry_price * position.quantity
        return_pct = pnl / cost if cost > 0 else 0
        
        # Update balance
        revenue = cost + pnl
        self.balance += revenue
        
        # Create trade record
        trade = Trade(
            id=position.trade_id,
            market_id=position.market_id,
            market_title=position.market_title,
            strategy=position.strategy,
            side=position.side,
            quantity=position.quantity,
            entry_price=position.entry_price,
            exit_price=exit_price,
            pnl=pnl,
            return_pct=return_pct,
            opened_at=position.opened_at,
            closed_at=datetime.now().isoformat(),
            rationale=f"{reason}: {position.strategy}"
        )
        
        # Update database
        with transaction() as conn:
            cursor = conn.cursor()
            cursor.execute('''
                UPDATE trades 
                SET exit_price = ?, pnl = ?, status = 'CLOSED', closed_at = ?
                WHERE id = ?
            ''', (exit_price, pnl, trade.closed_at, position.trade_id))
        
        self.trades.append(trade)
        del self.positions[market_id]
        
        logger.info(f"Closed position: {trade.side} {trade.quantity}@{trade.entry_price:.2f} -> {exit_price:.2f}")
        logger.info(f"P&L: {pnl:.2f} ({return_pct:.1%}), Balance: {self.balance:.2f}")
        
        return trade
    
    def update_positions(self):
        """Update all open positions with current prices"""
        for market_id, position in list(self.positions.items()):
            current_price = self.get_market_price(market_id)
            if current_price is not None:
                position.update_price(current_price)
            else:
                logger.warning(f"Cannot update price for {market_id}")
    
    def check_market_resolved(self) -> List[Trade]:
        """Check for resolved markets and auto-close positions"""
        resolved_trades = []
        
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT id, title, resolved, outcome FROM markets 
            WHERE id IN (SELECT market_id FROM trades WHERE status = 'OPEN')
        ''')
        
        for row in cursor.fetchall():
            if row['resolved'] and row['outcome']:
                market_id = row['id']
                
                if market_id in self.positions:
                    # Get final price based on outcome
                    if row['outcome'] == 'Yes':
                        exit_price = 1.0  # YES pays 1 on resolution
                    else:
                        exit_price = 0.0  # NO pays 0 on resolution
                    
                    trade = self.close_position(
                        market_id, 
                        exit_price, 
                        reason=f"Resolved: {row['outcome']}"
                    )
                    if trade:
                        resolved_trades.append(trade)
        
        return resolved_trades
    
    def get_performance_stats(self) -> Dict[str, Any]:
        """Calculate performance statistics"""
        self.update_positions()
        
        total_trades = len(self.trades)
        if total_trades == 0:
            return {
                'total_pnl': 0,
                'win_rate': 0,
                'avg_return': 0,
                'balance': self.balance,
                'profit': self.balance - self.initial_balance
            }
        
        winning_trades = [t for t in self.trades if t.pnl > 0]
        losing_trades = [t for t in self.trades if t.pnl <= 0]
        
        total_pnl = sum(t.pnl for t in self.trades)
        avg_return = statistics.mean([t.return_pct for t in self.trades]) if self.trades else 0
        
        # Calculate Sharpe ratio (approximate)
        returns = [t.return_pct for t in self.trades]
        if len(returns) >= 2:
            sharpe = (statistics.mean(returns) / statistics.stdev(returns)) * (252 ** 0.5) if statistics.stdev(returns) > 0 else 0
        else:
            sharpe = 0
        
        # Max drawdown
        peak = self.initial_balance
        max_drawdown = 0
        cumulative = self.initial_balance
        for trade in sorted(self.trades, key=lambda x: x.opened_at):
            cumulative += trade.pnl
            if cumulative > peak:
                peak = cumulative
            drawdown = (peak - cumulative) / peak if peak > 0 else 0
            max_drawdown = max(max_drawdown, drawdown)
        
        # Profit factor
        gross_profit = sum(t.pnl for t in winning_trades) if winning_trades else 0
        gross_loss = abs(sum(t.pnl for t in losing_trades)) if losing_trades else 0
        profit_factor = gross_profit / gross_loss if gross_loss > 0 else float('inf')
        
        return {
            'total_trades': total_trades,
            'winning_trades': len(winning_trades),
            'losing_trades': len(losing_trades),
            'win_rate': len(winning_trades) / total_trades if total_trades > 0 else 0,
            'total_pnl': total_pnl,
            'avg_return': avg_return,
            'sharpe_ratio': sharpe,
            'max_drawdown': max_drawdown,
            'profit_factor': profit_factor,
            'balance': self.balance,
            'profit': self.balance - self.initial_balance,
            'open_positions': len(self.positions),
            'unrealized_pnl': sum(p.unrealized_pnl for p in self.positions.values())
        }
    
    def run_strategy(self, strategy_name: str, market_limit: int = 50) -> Dict[str, Any]:
        """Run a trading strategy and execute signals"""
        strategy = get_strategy(strategy_name)
        
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT * FROM markets 
            WHERE resolved = 0 
            ORDER BY volume DESC LIMIT ?
        ''', (market_limit,))
        
        columns = [desc[0] for desc in cursor.description]
        markets = [dict(zip(columns, row)) for row in cursor.fetchall()]
        
        signals_generated = 0
        trades_executed = 0
        
        for market in markets:
            prices = strategy.get_market_prices(market['id'])
            signal = strategy.analyze_market(market, prices)
            
            if signal:
                signals_generated += 1
                trade = self.execute_trade(signal)
                if trade:
                    trades_executed += 1
        
        return {
            'signals': signals_generated,
            'trades': trades_executed,
            'balance': self.balance
        }
    
    def export_trade_journal(self) -> List[Dict[str, Any]]:
        """Export trade journal with reasoning"""
        return [
            {
                'id': t.id,
                'market': self.get_market_title(t.market_id),
                'strategy': t.strategy,
                'side': t.side,
                'quantity': t.quantity,
                'entry_price': t.entry_price,
                'exit_price': t.exit_price,
                'pnl': t.pnl,
                'return_pct': f"{t.return_pct:.2%}",
                'opened': t.opened_at,
                'closed': t.closed_at,
                'rationale': t.rationale
            }
            for t in self.trades
        ]
    
    def reset(self, new_balance: float = INITIAL_BALANCE):
        """Reset paper trading account"""
        self.balance = new_balance
        self.initial_balance = new_balance
        self.positions = {}
        self.trades = []
        
        with transaction() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM trades")
        
        logger.info(f"Paper trading reset. New balance: ${new_balance:,.2f}")


@contextmanager
def paper_trader_context(initial_balance: float = INITIAL_BALANCE):
    """Context manager for paper trader"""
    trader = PaperTrader(initial_balance)
    try:
        yield trader
    finally:
        trader.conn.close()


def run_paper_trading_demo():
    """Run a demo of paper trading"""
    print("=" * 60)
    print("POLYMARKET PAPER TRADING DEMO")
    print("=" * 60)
    
    with paper_trader_context() as trader:
        print(f"\nStarting Balance: ${trader.balance:,.2f}")
        print("-" * 60)
        
        # Run different strategies
        strategies = ['momentum', 'contrarian', 'hybrid']
        
        for strategy_name in strategies:
            print(f"\nRunning {strategy_name.upper()} strategy...")
            result = trader.run_strategy(strategy_name, market_limit=20)
            print(f"  Signals: {result['signals']}, Trades: {result['trades']}")
        
        print("\n" + "-" * 60)
        print("PERFORMANCE SUMMARY")
        print("-" * 60)
        
        stats = trader.get_performance_stats()
        print(f"Total Trades: {stats['total_trades']}")
        print(f"Win Rate: {stats['win_rate']:.1%}")
        print(f"Total P&L: ${stats['total_pnl']:,.2f}")
        print(f"Balance: ${stats['balance']:,.2f}")
        print(f"Open Positions: {stats['open_positions']}")


if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='Polymarket Paper Trading')
    parser.add_argument('--run', action='store_true', help='Run demo')
    parser.add_argument('--status', action='store_true', help='Show current status')
    parser.add_argument('--reset', action='store_true', help='Reset account')
    parser.add_argument('--strategy', type=str, help='Run specific strategy')
    parser.add_argument('--journal', action='store_true', help='Export trade journal')
    
    args = parser.parse_args()
    
    if args.run:
        run_paper_trading_demo()
    
    elif args.reset:
        with paper_trader_context() as trader:
            trader.reset()
    
    elif args.status:
        with paper_trader_context() as trader:
            stats = trader.get_performance_stats()
            print(json.dumps(stats, indent=2))
    
    elif args.journal:
        with paper_trader_context() as trader:
            journal = trader.export_trade_journal()
            print(json.dumps(journal, indent=2))
    
    elif args.strategy:
        with paper_trader_context() as trader:
            result = trader.run_strategy(args.strategy)
            print(json.dumps(result, indent=2))
    
    else:
        parser.print_help()
