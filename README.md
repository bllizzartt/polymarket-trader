# Polymarket Trading System

A comprehensive Polymarket trading system with historical analysis, pattern recognition, paper trading, and backtesting capabilities.

## Features

### Phase 1: Data Collection & Analysis
- **Data Collector** (`data_collector.py`) - Pull market data from Polymarket Gamma API
- **Pattern Analyzer** (`pattern_analyzer.py`) - Analyze historical patterns and generate signals

### Phase 2: Paper Trading Engine
- **Paper Trader** (`paper_trader.py`) - Simulate trades with $10,000 virtual balance
- **Strategies** (`strategies.py`) - Multiple trading strategies:
  - Momentum - Follow price trends
  - Contrarian - Bet against crowd
  - Volume Spike - Trade on unusual volume
  - Time Decay - Exploit resolution timing
  - Mean Reversion - Buy at extremes
  - Hybrid - Combine multiple signals
- **Backtester** (`backtester.py`) - Test strategies on historical data

### Phase 3: Performance & Dashboard
- **Performance Tracker** (`performance.py`) - Daily/weekly/monthly reports
- **Dashboard** (`dashboard.py`) - Flask web dashboard

## Quick Start

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Initialize Database
```bash
python database.py
```

### 3. Collect Market Data
```bash
# Collect markets
python data_collector.py --markets 200

# Collect price history
python data_collector.py --prices --days 90

# Run full collection
python data_collector.py --full
```

### 4. Start Paper Trading
```bash
python paper_trader.py --run
```

### 5. Start Dashboard
```bash
python dashboard.py --host 0.0.0.0 --port 5000
```

## Usage

### Data Collection
```bash
# Collect specific number of markets
python data_collector.py --markets 100

# Collect with price history
python data_collector.py --prices --days 30

# View collection stats
python data_collector.py --stats
```

### Pattern Analysis
```bash
# Run full analysis
python pattern_analyzer.py --analyze

# View category performance
python pattern_analyzer.py --categories

# Get signals for a market
python pattern_analyzer.py --market <market_id>
```

### Paper Trading
```bash
# Run demo
python paper_trader.py --run

# Check status
python paper_trader.py --status

# Reset account
python paper_trader.py --reset

# Run specific strategy
python paper_trader.py --strategy momentum
```

### Backtesting
```bash
# Backtest a strategy
python backtester.py --strategy momentum

# Compare all strategies
python backtester.py --compare

# Walk-forward analysis
python backtester.py --walk-forward
```

### Performance Tracking
```bash
# Record daily performance
python performance.py --daily

# Weekly report
python performance.py --weekly

# Monthly report
python performance.py --monthly

# Trade journal
python performance.py --journal --limit 50

# Summary dashboard
python performance.py --dashboard
```

## Database Schema

```sql
markets (id, title, slug, category, start_date, end_date, resolved, outcome, volume)
prices (id, market_id, timestamp, yes_price, no_price, volume)
trades (id, market_id, side, amount, entry_price, exit_price, pnl, strategy, rationale, status)
strategies (id, name, description, parameters, win_rate, avg_return, total_trades)
performance (date, strategy, trades, wins, losses, pnl, balance)
signals (id, market_id, strategy_id, signal_type, confidence, rationale, executed)
```

## API Endpoints

The dashboard provides REST API endpoints:

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/status` | GET | System status |
| `/api/markets` | GET | List markets |
| `/api/market/<id>` | GET | Market details |
| `/api/positions` | GET | Open positions |
| `/api/trades` | GET | Trade history |
| `/api/performance` | GET | Performance metrics |
| `/api/strategies` | GET | Strategy performance |
| `/api/signals` | GET | Trading signals |
| `/api/collect` | POST | Trigger data collection |
| `/api/run_strategy` | POST | Run trading strategy |
| `/api/reset` | POST | Reset account |

## Strategies

### Momentum Strategy
Buys YES when prices are trending up, NO when trending down.

### Contrarian Strategy
Bets against the crowd - buys YES when prices drop significantly.

### Volume Spike Strategy
Trades on unusual volume spikes that often precede big moves.

### Time Decay Strategy
Exploits time decay - bets closer to resolution when information is clearer.

### Mean Reversion Strategy
Buys at extremes expecting reversion to 50% probability.

### Hybrid Strategy
Combines multiple signals for more robust trading decisions.

## Performance Metrics

- **Win Rate** - Percentage of winning trades
- **Total P&L** - Gross profit/loss
- **Sharpe Ratio** - Risk-adjusted return
- **Max Drawdown** - Largest peak-to-trough decline
- **Profit Factor** - Gross profit / gross loss
- **Expectancy** - Average return per trade

## Project Structure

```
polymarket-trader/
├── database.py          # Database setup
├── data_collector.py    # Market data collection
├── pattern_analyzer.py # Pattern analysis
├── paper_trader.py     # Paper trading engine
├── strategies.py       # Trading strategies
├── backtester.py       # Backtesting framework
├── performance.py      # Performance tracking
├── dashboard.py        # Web dashboard
├── requirements.txt   # Dependencies
├── README.md          # Documentation
└── polymarket.db      # SQLite database
```

## Notes

- Paper trading starts with $10,000 virtual balance
- All trades are recorded with rationale for analysis
- Historical backtesting uses resolved markets only
- Dashboard auto-refreshes every 30 seconds

## License

MIT License
