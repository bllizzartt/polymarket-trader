"""
Trading Dashboard for Polymarket
Flask web dashboard for live monitoring
"""
import os
import sys
import json
import logging
from datetime import datetime, timedelta
from typing import Dict, Any, List

from flask import Flask, render_template, jsonify, request, redirect, url_for

# Add parent directory to path
sys.path.insert(0, os.path.dirname(__file__))

from database import get_connection
from paper_trader import PaperTrader
from performance import PerformanceTracker
from data_collector import DataCollector
from strategies import get_strategy, get_all_strategies

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__,
    template_folder=os.path.join(os.path.dirname(__file__), 'templates'),
    static_folder=os.path.join(os.path.dirname(__file__), 'static')
)


def get_db_connection():
    """Get database connection for Flask"""
    conn = sqlite3.connect(os.path.join(os.path.dirname(__file__), 'polymarket.db'))
    conn.row_factory = sqlite3.Row
    return conn


import sqlite3


@app.route('/')
def index():
    """Main dashboard page"""
    return render_template('dashboard.html')


@app.route('/api/status')
def api_status():
    """Get system status"""
    collector = DataCollector()
    stats = collector.get_collection_stats()
    
    trader = PaperTrader()
    perf = trader.get_performance_stats()
    
    return jsonify({
        'database': {
            'markets': stats['markets'],
            'prices': stats['prices'],
            'resolved': stats['resolved_markets']
        },
        'trading': {
            'balance': perf['balance'],
            'open_positions': perf['open_positions'],
            'total_pnl': perf['total_pnl'],
            'unrealized_pnl': perf['unrealized_pnl']
        },
        'timestamp': datetime.now().isoformat()
    })


@app.route('/api/markets')
def api_markets():
    """Get markets list"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    active_only = request.args.get('active', 'true').lower() == 'true'
    limit = int(request.args.get('limit', 50))
    
    query = 'SELECT * FROM markets'
    if active_only:
        query += ' WHERE resolved = 0'
    query += ' ORDER BY volume DESC LIMIT ?'
    
    cursor.execute(query, (limit,))
    markets = [dict(row) for row in cursor.fetchall()]
    conn.close()
    
    return jsonify(markets)


@app.route('/api/market/<market_id>')
def api_market_detail(market_id: str):
    """Get market details and prices"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute('SELECT * FROM markets WHERE id = ?', (market_id,))
    market = dict(cursor.fetchone()) if cursor.fetchone() else None
    
    if market:
        cursor.execute('''
            SELECT * FROM prices 
            WHERE market_id = ? 
            ORDER BY timestamp DESC 
            LIMIT 100
        ''', (market_id,))
        prices = [dict(row) for row in cursor.fetchall()]
        
        # Calculate price history stats
        if prices:
            yes_prices = [p['yes_price'] for p in prices if p['yes_price']]
            if yes_prices:
                market['price_stats'] = {
                    'current': yes_prices[0],
                    'high': max(yes_prices),
                    'low': min(yes_prices),
                    'avg': sum(yes_prices) / len(yes_prices)
                }
        market['price_history'] = prices
    
    conn.close()
    return jsonify(market or {'error': 'Market not found'})


@app.route('/api/positions')
def api_positions():
    """Get open positions"""
    trader = PaperTrader()
    
    positions = []
    for market_id, pos in trader.positions.items():
        current_price = trader.get_market_price(market_id)
        pos_dict = {
            'id': pos.trade_id,
            'market_id': pos.market_id,
            'market_title': pos.market_title,
            'side': pos.side,
            'quantity': pos.quantity,
            'entry_price': pos.entry_price,
            'current_price': current_price,
            'unrealized_pnl': pos.unrealized_pnl,
            'opened_at': pos.opened_at,
            'strategy': pos.strategy
        }
        positions.append(pos_dict)
    
    return jsonify(positions)


@app.route('/api/trades')
def api_trades():
    """Get trade history"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    limit = int(request.args.get('limit', 50))
    
    cursor.execute('''
        SELECT t.*, m.title as market_title, m.category
        FROM trades t
        LEFT JOIN markets m ON t.market_id = m.id
        WHERE t.status = 'CLOSED'
        ORDER BY t.closed_at DESC
        LIMIT ?
    ''', (limit,))
    
    trades = []
    for row in cursor.fetchall():
        trades.append({
            'id': row['id'],
            'market_id': row['market_id'],
            'market_title': row['market_title'],
            'category': row['category'],
            'strategy': row['strategy'],
            'side': row['side'],
            'quantity': row['quantity'],
            'entry_price': row['entry_price'],
            'exit_price': row['exit_price'],
            'pnl': row['pnl'],
            'return_pct': (row['pnl'] or 0) / (row['quantity'] * row['entry_price']) * 100 if row['quantity'] and row['entry_price'] else 0,
            'opened_at': row['created_at'],
            'closed_at': row['closed_at'],
            'rationale': row['rationale']
        })
    
    conn.close()
    return jsonify(trades)


@app.route('/api/performance')
def api_performance():
    """Get performance metrics"""
    trader = PaperTrader()
    stats = trader.get_performance_stats()
    
    return jsonify(stats)


@app.route('/api/strategies')
def api_strategies():
    """Get strategy performance"""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute('''
        SELECT strategy, 
               COUNT(*) as trades,
               SUM(CASE WHEN pnl > 0 THEN 1 ELSE 0 END) as wins,
               SUM(pnl) as total_pnl
        FROM trades 
        WHERE status = 'CLOSED'
        GROUP BY strategy
    ''')
    
    strategies = []
    for row in cursor.fetchall():
        wins = row['wins'] or 0
        total = row['trades'] or 0
        strategies.append({
            'name': row['strategy'] or 'Unknown',
            'trades': total,
            'wins': wins,
            'win_rate': wins / total * 100 if total > 0 else 0,
            'total_pnl': row['total_pnl'] or 0
        })
    
    conn.close()
    return jsonify(strategies)


@app.route('/api/signals')
def api_signals():
    """Generate and return trading signals"""
    strategy_name = request.args.get('strategy', 'hybrid')
    limit = int(request.args.get('limit', 20))
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT * FROM markets 
        WHERE resolved = 0 
        ORDER BY volume DESC 
        LIMIT ?
    ''', (limit,))
    
    markets = [dict(row) for row in cursor.fetchall()]
    conn.close()
    
    strategy = get_strategy(strategy_name)
    signals = []
    
    for market in markets:
        prices = strategy.get_market_prices(market['id'])
        signal = strategy.analyze_market(market, prices)
        
        if signal:
            signals.append({
                'market_id': market['id'],
                'market_title': market['title'],
                'category': market['category'],
                'signal': signal.signal_type,
                'confidence': signal.confidence,
                'price': signal.entry_price,
                'rationale': signal.rationale
            })
    
    return jsonify(signals)


@app.route('/api/collect', methods=['POST'])
def api_collect():
    """Trigger data collection"""
    collector = DataCollector()
    result = collector.collect_all_markets(limit=200)
    
    return jsonify({
        'status': 'success',
        'markets_collected': result['collected'],
        'errors': len(result['errors'])
    })


@app.route('/api/run_strategy', methods=['POST'])
def api_run_strategy():
    """Run a trading strategy"""
    data = request.get_json()
    strategy_name = data.get('strategy', 'hybrid')
    market_limit = data.get('limit', 50)
    
    trader = PaperTrader()
    result = trader.run_strategy(strategy_name, market_limit)
    
    return jsonify({
        'status': 'success',
        'signals_generated': result['signals'],
        'trades_executed': result['trades'],
        'current_balance': result['balance']
    })


@app.route('/api/close_position/<int:position_id>', methods=['POST'])
def api_close_position(position_id: int):
    """Close a specific position"""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT market_id FROM trades WHERE id = ?', (position_id,))
    result = cursor.fetchone()
    conn.close()
    
    if not result:
        return jsonify({'error': 'Position not found'}), 404
    
    trader = PaperTrader()
    trade = trader.close_position(result['market_id'])
    
    if trade:
        return jsonify({
            'status': 'success',
            'pnl': trade.pnl,
            'return_pct': trade.return_pct
        })
    else:
        return jsonify({'error': 'Failed to close position'}), 500


@app.route('/api/reset', methods=['POST'])
def api_reset():
    """Reset paper trading account"""
    trader = PaperTrader()
    trader.reset()
    
    return jsonify({
        'status': 'success',
        'new_balance': trader.balance
    })


@app.route('/api/backtest', methods=['GET'])
def api_backtest():
    """Run backtest comparison"""
    from backtester import Backtester
    
    strategies = request.args.get('strategies', 'momentum,contrarian,hybrid').split(',')
    backtester = Backtester()
    results = backtester.compare_strategies(strategies)
    
    output = {}
    for name, result in results.items():
        output[name] = {
            'total_trades': result.total_trades,
            'win_rate': result.win_rate,
            'total_pnl': result.total_pnl,
            'sharpe_ratio': result.sharpe_ratio,
            'max_drawdown': result.max_drawdown,
            'profit_factor': result.profit_factor
        }
    
    return jsonify(output)


@app.route('/api/dashboard')
def api_dashboard():
    """Get dashboard summary data"""
    tracker = PerformanceTracker()
    summary = tracker.generate_summary_dashboard()
    
    trader = PaperTrader()
    perf = trader.get_performance_stats()
    
    return jsonify({
        'performance': perf,
        'summary': summary,
        'timestamp': datetime.now().isoformat()
    })


# Create templates directory and dashboard template
def create_templates():
    """Create dashboard templates"""
    template_dir = os.path.join(os.path.dirname(__file__), 'templates')
    os.makedirs(template_dir, exist_ok=True)
    
    dashboard_html = '''<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Polymarket Trading Dashboard</title>
    <script src="https://cdn.tailwindcss.com"></script>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <style>
        .positive { color: #22c55e; }
        .negative { color: #ef4444; }
        .signal-buy { background-color: #22c55e; color: white; padding: 2px 8px; border-radius: 4px; }
        .signal-sell { background-color: #ef4444; color: white; padding: 2px 8px; border-radius: 4px; }
    </style>
</head>
<body class="bg-gray-900 text-white min-h-screen">
    <nav class="bg-gray-800 border-b border-gray-700 p-4">
        <div class="container mx-auto flex justify-between items-center">
            <h1 class="text-xl font-bold text-blue-400">Polymarket Trader</h1>
            <div class="flex space-x-4">
                <a href="/" class="hover:text-blue-300">Dashboard</a>
                <a href="/markets" class="hover:text-blue-300">Markets</a>
                <a href="/signals" class="hover:text-blue-300">Signals</a>
                <a href="/trades" class="hover:text-blue-300">Trades</a>
                <a href="/backtest" class="hover:text-blue-300">Backtest</a>
            </div>
        </div>
    </nav>

    <div class="container mx-auto p-6">
        <!-- Status Bar -->
        <div class="grid grid-cols-1 md:grid-cols-4 gap-4 mb-6">
            <div class="bg-gray-800 rounded-lg p-4">
                <div class="text-gray-400 text-sm">Balance</div>
                <div class="text-2xl font-bold" id="balance">$10,000.00</div>
            </div>
            <div class="bg-gray-800 rounded-lg p-4">
                <div class="text-gray-400 text-sm">Total P&L</div>
                <div class="text-2xl font-bold" id="total-pnl">$0.00</div>
            </div>
            <div class="bg-gray-800 rounded-lg p-4">
                <div class="text-gray-400 text-sm">Win Rate</div>
                <div class="text-2xl font-bold" id="win-rate">0%</div>
            </div>
            <div class="bg-gray-800 rounded-lg p-4">
                <div class="text-gray-400 text-sm">Open Positions</div>
                <div class="text-2xl font-bold" id="open-positions">0</div>
            </div>
        </div>

        <!-- Charts Row -->
        <div class="grid grid-cols-1 md:grid-cols-2 gap-6 mb-6">
            <div class="bg-gray-800 rounded-lg p-4">
                <h3 class="text-lg font-semibold mb-4">Performance Overview</h3>
                <canvas id="performanceChart" height="200"></canvas>
            </div>
            <div class="bg-gray-800 rounded-lg p-4">
                <h3 class="text-lg font-semibold mb-4">Strategy Performance</h3>
                <canvas id="strategyChart" height="200"></canvas>
            </div>
        </div>

        <!-- Positions and Signals -->
        <div class="grid grid-cols-1 md:grid-cols-2 gap-6">
            <div class="bg-gray-800 rounded-lg p-4">
                <h3 class="text-lg font-semibold mb-4">Open Positions</h3>
                <div id="positions-list" class="space-y-2">
                    <p class="text-gray-400">Loading...</p>
                </div>
            </div>
            <div class="bg-gray-800 rounded-lg p-4">
                <h3 class="text-lg font-semibold mb-4">Trading Signals</h3>
                <div id="signals-list" class="space-y-2">
                    <p class="text-gray-400">Loading...</p>
                </div>
            </div>
        </div>

        <!-- Recent Trades -->
        <div class="mt-6 bg-gray-800 rounded-lg p-4">
            <h3 class="text-lg font-semibold mb-4">Recent Trades</h3>
            <div class="overflow-x-auto">
                <table class="w-full text-sm">
                    <thead>
                        <tr class="text-left text-gray-400 border-b border-gray-700">
                            <th class="pb-2">Date</th>
                            <th class="pb-2">Market</th>
                            <th class="pb-2">Side</th>
                            <th class="pb-2">Qty</th>
                            <th class="pb-2">Entry</th>
                            <th class="pb-2">Exit</th>
                            <th class="pb-2">P&L</th>
                        </tr>
                    </thead>
                    <tbody id="trades-table">
                        <tr><td colspan="7" class="text-center py-4">Loading...</td></tr>
                    </tbody>
                </table>
            </div>
        </div>
    </div>

    <script>
        const API_BASE = '/api';
        
        async function fetchJSON(url) {
            const response = await fetch(url);
            return response.json();
        }
        
        async function updateDashboard() {
            try {
                const [status, perf, signals, positions, trades] = await Promise.all([
                    fetchJSON(API_BASE + '/status'),
                    fetchJSON(API_BASE + '/performance'),
                    fetchJSON(API_BASE + '/signals?limit=10'),
                    fetchJSON(API_BASE + '/positions'),
                    fetchJSON(API_BASE + '/trades?limit=10')
                ]);
                
                // Update stats
                document.getElementById('balance').textContent = '$' + perf.balance.toLocaleString('en-US', {minimumFractionDigits: 2});
                document.getElementById('total-pnl').textContent = (perf.total_pnl >= 0 ? '+' : '') + '$' + perf.total_pnl.toLocaleString('en-US', {minimumFractionDigits: 2});
                document.getElementById('total-pnl').className = 'text-2xl font-bold ' + (perf.total_pnl >= 0 ? 'positive' : 'negative');
                document.getElementById('win-rate').textContent = (perf.win_rate * 100).toFixed(1) + '%';
                document.getElementById('open-positions').textContent = perf.open_positions;
                
                // Update positions
                const positionsDiv = document.getElementById('positions-list');
                if (positions.length === 0) {
                    positionsDiv.innerHTML = '<p class="text-gray-400">No open positions</p>';
                } else {
                    positionsDiv.innerHTML = positions.map(p => `
                        <div class="flex justify-between items-center bg-gray-700 p-2 rounded">
                            <div>
                                <span class="${p.side === 'YES' ? 'signal-buy' : 'signal-sell'}">${p.side}</span>
                                <span class="ml-2">${p.market_title.substring(0, 30)}...</span>
                            </div>
                            <div class="text-right">
                                <div class="${p.unrealized_pnl >= 0 ? 'positive' : 'negative'}">
                                    ${p.unrealized_pnl >= 0 ? '+' : ''}$${p.unrealized_pnl.toFixed(2)}
                                </div>
                            </div>
                        </div>
                    `).join('');
                }
                
                // Update signals
                const signalsDiv = document.getElementById('signals-list');
                if (signals.length === 0) {
                    signalsDiv.innerHTML = '<p class="text-gray-400">No signals generated</p>';
                } else {
                    signalsDiv.innerHTML = signals.map(s => `
                        <div class="flex justify-between items-center bg-gray-700 p-2 rounded">
                            <div>
                                <span class="${s.signal.includes('YES') ? 'signal-buy' : 'signal-sell'}">${s.signal}</span>
                                <span class="ml-2 text-sm text-gray-300">${s.market_title.substring(0, 25)}...</span>
                            </div>
                            <div class="text-right">
                                <div class="text-sm">${(s.confidence * 100).toFixed(0)}%</div>
                            </div>
                        </div>
                    `).join('');
                }
                
                // Update trades table
                const tradesTable = document.getElementById('trades-table');
                tradesTable.innerHTML = trades.map(t => `
                    <tr class="border-b border-gray-700">
                        <td class="py-2">${t.closed_at ? t.closed_at.substring(0, 10) : '-'}</td>
                        <td class="py-2">${t.market_title ? t.market_title.substring(0, 25) : '-'}...</td>
                        <td class="py-2"><span class="${t.side === 'YES' ? 'signal-buy' : 'signal-sell'}">${t.side}</span></td>
                        <td class="py-2">${t.quantity}</td>
                        <td class="py-2">$${t.entry_price.toFixed(2)}</td>
                        <td class="py-2">$${t.exit_price.toFixed(2)}</td>
                        <td class="py-2 ${t.pnl >= 0 ? 'positive' : 'negative'}">${t.pnl >= 0 ? '+' : ''}$${t.pnl.toFixed(2)}</td>
                    </tr>
                `).join('');
                
                // Update charts
                updateCharts(perf, status);
                
            } catch (error) {
                console.error('Dashboard update error:', error);
            }
        }
        
        let perfChart, stratChart;
        
        function updateCharts(perf, status) {
            // Performance chart
            const perfCtx = document.getElementById('performanceChart').getContext('2d');
            if (perfChart) perfChart.destroy();
            
            perfChart = new Chart(perfCtx, {
                type: 'doughnut',
                data: {
                    labels: ['Wins', 'Losses'],
                    datasets: [{
                        data: [perf.winning_trades || 1, perf.losing_trades || 0],
                        backgroundColor: ['#22c55e', '#ef4444']
                    }]
                },
                options: {
                    responsive: true,
                    plugins: {
                        legend: { position: 'bottom' }
                    }
                }
            });
        }
        
        // Auto-refresh every 30 seconds
        updateDashboard();
        setInterval(updateDashboard, 30000);
    </script>
</body>
</html>
'''
    
    with open(os.path.join(template_dir, 'dashboard.html'), 'w') as f:
        f.write(dashboard_html)


@app.route('/templates/<path:filename>')
def serve_template(filename):
    """Serve static files"""
    from flask import send_from_directory
    return send_from_directory(os.path.join(os.path.dirname(__file__), 'templates'), filename)


def run_dashboard(host: str = '0.0.0.0', port: int = 5000, debug: bool = False):
    """Run the dashboard server"""
    create_templates()
    logger.info(f"Starting Polymarket Dashboard on http://{host}:{port}")
    app.run(host=host, port=port, debug=debug)


if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='Polymarket Trading Dashboard')
    parser.add_argument('--host', type=str, default='0.0.0.0')
    parser.add_argument('--port', type=int, default=5000)
    parser.add_argument('--debug', action='store_true')
    
    args = parser.parse_args()
    
    run_dashboard(args.host, args.port, args.debug)
