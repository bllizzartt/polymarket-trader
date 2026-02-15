"""
Pattern Analyzer for Polymarket Trading
Analyzes historical market patterns and generates trading signals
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

# Add parent directory to path
sys.path.insert(0, os.path.dirname(__file__))

from database import get_connection

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


@dataclass
class PatternResult:
    """Result of pattern analysis"""
    pattern_name: str
    win_rate: float
    avg_return: float
    sample_size: int
    confidence: float
    details: Dict[str, Any]


class PatternAnalyzer:
    """Analyzes historical market patterns"""
    
    def __init__(self):
        self.conn = get_connection()
    
    def __del__(self):
        if self.conn:
            self.conn.close()
    
    def get_resolved_markets(self, limit: int = 1000) -> List[Dict[str, Any]]:
        """Get resolved markets for analysis"""
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT m.*, 
                   (SELECT COUNT(*) FROM prices p WHERE p.market_id = m.id) as price_count
            FROM markets m 
            WHERE m.resolved = 1
            ORDER BY m.volume DESC
            LIMIT ?
        ''', (limit,))
        
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    
    def get_market_prices(self, market_id: str) -> List[Dict[str, Any]]:
        """Get all prices for a market"""
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT * FROM prices 
            WHERE market_id = ? 
            ORDER BY timestamp ASC
        ''', (market_id,))
        
        columns = [desc[0] for desc in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]
    
    def analyze_volume_spike_pattern(self) -> PatternResult:
        """Analyze volume spike patterns before resolution"""
        markets = self.get_resolved_markets(500)
        
        spike_wins = 0
        spike_returns = []
        spike_samples = 0
        
        normal_wins = 0
        normal_returns = []
        normal_samples = 0
        
        for market in markets:
            if market['price_count'] < 10:
                continue
            
            prices = self.get_market_prices(market['id'])
            if len(prices) < 5:
                continue
            
            # Calculate volume spike in last 20% of period
            cutoff_idx = int(len(prices) * 0.8)
            early_prices = prices[:cutoff_idx]
            late_prices = prices[cutoff_idx:]
            
            early_avg_volume = statistics.mean(p['volume'] for p in early_prices if p['volume'])
            late_avg_volume = statistics.mean(p['volume'] for p in late_prices if p['volume'])
            
            if early_avg_volume > 0 and late_avg_volume > early_avg_volume * 2:
                # Volume spike detected
                spike_samples += 1
                final_price = late_prices[-1]['yes_price'] if late_prices else 0.5
                
                if market['outcome'] == 'Yes':
                    spike_wins += 1
                    spike_returns.append(final_price - 0.5)
                else:
                    spike_returns.append(0.5 - final_price)
            else:
                normal_samples += 1
                final_price = prices[-1]['yes_price'] if prices else 0.5
                
                if market['outcome'] == 'Yes':
                    normal_wins += 1
                    normal_returns.append(final_price - 0.5)
                else:
                    normal_returns.append(0.5 - final_price)
        
        spike_win_rate = spike_wins / spike_samples if spike_samples > 0 else 0
        normal_win_rate = normal_wins / normal_samples if normal_samples > 0 else 0
        spike_avg_return = statistics.mean(spike_returns) if spike_returns else 0
        normal_avg_return = statistics.mean(normal_returns) if normal_returns else 0
        
        return PatternResult(
            pattern_name="volume_spike",
            win_rate=spike_win_rate,
            avg_return=spike_avg_return,
            sample_size=spike_samples,
            confidence=min(spike_samples / 50, 1.0),
            details={
                'spike_win_rate': spike_win_rate,
                'normal_win_rate': normal_win_rate,
                'spike_avg_return': spike_avg_return,
                'normal_avg_return': normal_avg_return,
                'spike_samples': spike_samples,
                'normal_samples': normal_samples
            }
        )
    
    def analyze_momentum_pattern(self) -> PatternResult:
        """Analyze price momentum patterns"""
        markets = self.get_resolved_markets(500)
        
        momentum_wins = 0
        momentum_returns = []
        samples = 0
        
        for market in markets:
            prices = self.get_market_prices(market['id'])
            if len(prices) < 10:
                continue
            
            # Check if price was trending up in last 30%
            cutoff = int(len(prices) * 0.7)
            recent = prices[cutoff:]
            
            if len(recent) < 3:
                continue
            
            # Calculate simple moving average trend
            early_price = recent[0]['yes_price']
            late_price = recent[-1]['yes_price']
            price_change = late_price - early_price
            
            samples += 1
            
            if market['outcome'] == 'Yes':
                if price_change > 0.1:  # Trending up correctly
                    momentum_wins += 1
                    momentum_returns.append(late_price - 0.5)
                else:
                    momentum_returns.append(0.5 - late_price)
            else:
                if price_change < -0.1:  # Trending down correctly
                    momentum_wins += 1
                    momentum_returns.append((1 - late_price) - 0.5)
                else:
                    momentum_returns.append(late_price - 0.5)
        
        win_rate = momentum_wins / samples if samples > 0 else 0
        avg_return = statistics.mean(momentum_returns) if momentum_returns else 0
        
        return PatternResult(
            pattern_name="momentum",
            win_rate=win_rate,
            avg_return=avg_return,
            sample_size=samples,
            confidence=min(samples / 100, 1.0),
            details={
                'win_rate': win_rate,
                'avg_return': avg_return,
                'samples': samples
            }
        )
    
    def analyze_time_to_resolution(self) -> PatternResult:
        """Analyze how time to resolution affects outcomes"""
        markets = self.get_resolved_markets(500)
        
        early_results = []  # Resolved within 7 days
        mid_results = []     # 7-30 days
        late_results = []   # 30+ days
        
        for market in markets:
            prices = self.get_market_prices(market['id'])
            if not prices:
                continue
            
            try:
                start = datetime.fromisoformat(prices[0]['timestamp'])
                end = datetime.fromisoformat(prices[-1]['timestamp'])
                days_to_resolve = (end - start).days
            except:
                continue
            
            final_price = prices[-1]['yes_price']
            
            if market['outcome'] == 'Yes':
                ret = final_price - 0.5
            else:
                ret = 0.5 - final_price
            
            if days_to_resolve <= 7:
                early_results.append(ret)
            elif days_to_resolve <= 30:
                mid_results.append(ret)
            else:
                late_results.append(ret)
        
        return PatternResult(
            pattern_name="time_to_resolution",
            win_rate=0,  # Not applicable
            avg_return=0,
            sample_size=len(markets),
            confidence=0.7,
            details={
                'early_7d': {
                    'count': len(early_results),
                    'avg_return': statistics.mean(early_results) if early_results else 0,
                    'win_rate': sum(1 for r in early_results if r > 0) / len(early_results) if early_results else 0
                },
                '7_30d': {
                    'count': len(mid_results),
                    'avg_return': statistics.mean(mid_results) if mid_results else 0,
                    'win_rate': sum(1 for r in mid_results if r > 0) / len(mid_results) if mid_results else 0
                },
                '30d_plus': {
                    'count': len(late_results),
                    'avg_return': statistics.mean(late_results) if late_results else 0,
                    'win_rate': sum(1 for r in late_results if r > 0) / len(late_results) if late_results else 0
                }
            }
        )
    
    def analyze_category_performance(self) -> Dict[str, PatternResult]:
        """Analyze performance by market category"""
        cursor = self.conn.cursor()
        cursor.execute('''
            SELECT m.category, m.outcome, m.volume,
                   (SELECT yes_price FROM prices p WHERE p.market_id = m.id 
                    ORDER BY p.timestamp DESC LIMIT 1) as final_price
            FROM markets m
            WHERE m.resolved = 1
        ''')
        
        category_data = defaultdict(lambda: {'wins': 0, 'returns': [], 'count': 0})
        
        for row in cursor.fetchall():
            cat = row['category'] or 'Unknown'
            outcome = row['outcome']
            final_price = row['final_price'] or 0.5
            
            category_data[cat]['count'] += 1
            
            if outcome == 'Yes':
                ret = final_price - 0.5
                if final_price > 0.5:
                    category_data[cat]['wins'] += 1
            else:
                ret = 0.5 - final_price
                if final_price < 0.5:
                    category_data[cat]['wins'] += 1
            
            category_data[cat]['returns'].append(ret)
        
        results = {}
        for cat, data in category_data.items():
            if data['count'] >= 5:
                results[cat] = PatternResult(
                    pattern_name=f"category_{cat}",
                    win_rate=data['wins'] / data['count'],
                    avg_return=statistics.mean(data['returns']),
                    sample_size=data['count'],
                    confidence=min(data['count'] / 30, 1.0),
                    details={
                        'category': cat,
                        'win_rate': data['wins'] / data['count'],
                        'avg_return': statistics.mean(data['returns']),
                        'count': data['count']
                    }
                )
        
        return results
    
    def analyze_contrarian_pattern(self) -> PatternResult:
        """Analyze contrarian betting patterns (betting against trends)"""
        markets = self.get_resolved_markets(500)
        
        contrarian_wins = 0
        contrarian_returns = []
        samples = 0
        
        for market in markets:
            prices = self.get_market_prices(market['id'])
            if len(prices) < 10:
                continue
            
            # Find extreme price movements
            price_changes = []
            for i in range(1, len(prices)):
                if prices[i-1]['yes_price'] > 0:
                    change = (prices[i]['yes_price'] - prices[i-1]['yes_price']) / prices[i-1]['yes_price']
                    price_changes.append(change)
            
            if not price_changes:
                continue
            
            # Check for overreaction (big moves that reverse)
            max_gain = max(price_changes)
            max_loss = min(price_changes)
            
            samples += 1
            
            # Simple contrarian: bet against extreme moves
            if market['outcome'] == 'Yes':
                if max_loss < -0.2:  # Big drop - should have recovered
                    contrarian_wins += 1
                    final_price = prices[-1]['yes_price']
                    contrarian_returns.append(final_price - 0.5)
                else:
                    final_price = prices[-1]['yes_price']
                    contrarian_returns.append(0.5 - final_price)
            else:
                if max_gain > 0.2:  # Big rise - should have dropped
                    contrarian_wins += 1
                    contrarian_returns.append((1 - prices[-1]['yes_price']) - 0.5)
                else:
                    contrarian_returns.append(prices[-1]['yes_price'] - 0.5)
        
        win_rate = contrarian_wins / samples if samples > 0 else 0
        avg_return = statistics.mean(contrarian_returns) if contrarian_returns else 0
        
        return PatternResult(
            pattern_name="contrarian",
            win_rate=win_rate,
            avg_return=avg_return,
            sample_size=samples,
            confidence=min(samples / 100, 1.0),
            details={
                'win_rate': win_rate,
                'avg_return': avg_return,
                'samples': samples
            }
        )
    
    def calculate_strategy_win_rates(self) -> Dict[str, Dict[str, float]]:
        """Calculate historical win rates for different strategies"""
        patterns = {
            'momentum': self.analyze_momentum_pattern(),
            'contrarian': self.analyze_contrarian_pattern(),
            'volume_spike': self.analyze_volume_spike_pattern(),
            'time_decay': self.analyze_time_to_resolution()
        }
        
        return {
            name: {
                'win_rate': p.win_rate,
                'avg_return': p.avg_return,
                'confidence': p.confidence,
                'sample_size': p.sample_size
            }
            for name, p in patterns.items()
        }
    
    def generate_signal(
        self,
        market_id: str,
        prices: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Generate trading signal for a market based on patterns"""
        if len(prices) < 5:
            return {'signal': 'HOLD', 'confidence': 0, 'reasons': ['Insufficient data']}
        
        signals = []
        confidence_scores = []
        
        # Check momentum
        if len(prices) >= 10:
            recent = prices[-10:]
            early = recent[0]['yes_price']
            late = recent[-1]['yes_price']
            momentum = late - early
            
            if momentum > 0.15:
                signals.append(('BUY_YES', 0.6))
            elif momentum < -0.15:
                signals.append(('BUY_NO', 0.6))
            
            # Contrarian signal
            if momentum > 0.3:
                signals.append(('BUY_NO', 0.4))  # Bet against
            elif momentum < -0.3:
                signals.append(('BUY_YES', 0.4))
        
        # Check volume spike
        if len(prices) >= 5:
            recent_volumes = [p['volume'] for p in prices[-5:]]
            avg_volume = statistics.mean(recent_volumes)
            latest_volume = prices[-1]['volume']
            
            if latest_volume > avg_volume * 3:
                # Volume spike - check price direction
                price_direction = prices[-1]['yes_price'] - prices[-2]['yes_price']
                if price_direction > 0:
                    signals.append(('BUY_YES', 0.7))
                else:
                    signals.append(('BUY_NO', 0.7))
        
        # Check for extreme prices (mean reversion opportunity)
        current_price = prices[-1]['yes_price']
        if current_price > 0.9:
            signals.append(('BUY_NO', 0.5))  # Likely to drop
        elif current_price < 0.1:
            signals.append(('BUY_YES', 0.5))  # Likely to rise
        
        # Aggregate signals
        if not signals:
            return {'signal': 'HOLD', 'confidence': 0.3, 'reasons': ['No clear signal']}
        
        # Count votes
        yes_votes = sum(conf for sig, conf in signals if sig == 'BUY_YES')
        no_votes = sum(conf for sig, conf in signals if sig == 'BUY_NO')
        
        if yes_votes > no_votes:
            final_signal = 'BUY_YES'
            confidence = min(yes_votes / (yes_votes + no_votes + 0.1), 0.95)
        elif no_votes > yes_votes:
            final_signal = 'BUY_NO'
            confidence = min(no_votes / (yes_votes + no_votes + 0.1), 0.95)
        else:
            final_signal = 'HOLD'
            confidence = 0.3
        
        return {
            'signal': final_signal,
            'confidence': confidence,
            'reasons': [sig for sig, _ in signals],
            'current_price': current_price
        }
    
    def analyze_all_patterns(self) -> Dict[str, Any]:
        """Run complete pattern analysis"""
        return {
            'momentum': self.analyze_momentum_pattern(),
            'contrarian': self.analyze_contrarian_pattern(),
            'volume_spike': self.analyze_volume_spike_pattern(),
            'time_to_resolution': self.analyze_time_to_resolution(),
            'category_performance': self.analyze_category_performance()
        }


def get_trading_signals(market_id: str) -> Dict[str, Any]:
    """Get trading signals for a specific market"""
    analyzer = PatternAnalyzer()
    prices = analyzer.get_market_prices(market_id)
    return analyzer.generate_signal(market_id, prices)


if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='Polymarket Pattern Analyzer')
    parser.add_argument('--analyze', action='store_true', help='Run full analysis')
    parser.add_argument('--market', type=str, help='Analyze specific market')
    parser.add_argument('--categories', action='store_true', help='Show category performance')
    
    args = parser.parse_args()
    
    analyzer = PatternAnalyzer()
    
    if args.analyze:
        results = analyzer.analyze_all_patterns()
        for name, result in results.items():
            print(f"\n=== {name.upper()} ===")
            print(f"Win Rate: {result.win_rate:.2%}")
            print(f"Avg Return: {result.avg_return:.4f}")
            print(f"Sample Size: {result.sample_size}")
            print(f"Confidence: {result.confidence:.2f}")
    
    elif args.categories:
        results = analyzer.analyze_category_performance()
        for cat, result in sorted(results.items(), key=lambda x: x[1].win_rate, reverse=True):
            print(f"{cat}: Win Rate={result.win_rate:.2%}, Avg Return={result.avg_return:.4f}, N={result.sample_size}")
    
    elif args.market:
        signal = get_trading_signals(args.market)
        print(json.dumps(signal, indent=2))
    
    else:
        print("Strategy win rates:")
        rates = analyzer.calculate_strategy_win_rates()
        for strategy, data in rates.items():
            print(f"  {strategy}: {data['win_rate']:.2%} win rate, {data['avg_return']:.4f} avg return")
