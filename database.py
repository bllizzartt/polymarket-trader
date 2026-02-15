"""
Database setup and management for Polymarket Trading System
"""
import sqlite3
import os
from datetime import datetime
from contextlib import contextmanager
from typing import Optional, List, Dict, Any

DATABASE_PATH = os.path.join(os.path.dirname(__file__), 'polymarket.db')


def get_connection() -> sqlite3.Connection:
    """Get database connection"""
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def transaction():
    """Context manager for database transactions"""
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception as e:
        conn.rollback()
        raise e
    finally:
        conn.close()


def init_database():
    """Initialize database schema"""
    conn = get_connection()
    cursor = conn.cursor()
    
    # Markets table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS markets (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            slug TEXT UNIQUE,
            category TEXT,
            start_date TEXT,
            end_date TEXT,
            resolved INTEGER DEFAULT 0,
            outcome TEXT,
            volume REAL DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Prices table - stores price history
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS prices (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            yes_price REAL,
            no_price REAL,
            volume REAL DEFAULT 0,
            FOREIGN KEY (market_id) REFERENCES markets(id),
            UNIQUE(market_id, timestamp)
        )
    ''')
    
    # Trades table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS trades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT NOT NULL,
            strategy_id INTEGER,
            side TEXT NOT NULL CHECK(side IN ('YES', 'NO')),
            amount REAL NOT NULL,
            entry_price REAL NOT NULL,
            exit_price REAL,
            quantity REAL,
            pnl REAL,
            status TEXT DEFAULT 'OPEN' CHECK(status IN ('OPEN', 'CLOSED', 'PENDING')),
            rationale TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            closed_at TEXT,
            FOREIGN KEY (market_id) REFERENCES markets(id),
            FOREIGN KEY (strategy_id) REFERENCES strategies(id)
        )
    ''')
    
    # Strategies table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS strategies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            description TEXT,
            parameters TEXT,
            win_rate REAL DEFAULT 0,
            avg_return REAL DEFAULT 0,
            total_trades INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Performance table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS performance (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            date TEXT NOT NULL,
            strategy_id INTEGER,
            trades INTEGER DEFAULT 0,
            wins INTEGER DEFAULT 0,
            losses INTEGER DEFAULT 0,
            pnl REAL DEFAULT 0,
            balance REAL DEFAULT 10000,
            FOREIGN KEY (strategy_id) REFERENCES strategies(id),
            UNIQUE(date, strategy_id)
        )
    ''')
    
    # Signals table - generated trading signals
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS signals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            market_id TEXT NOT NULL,
            strategy_id INTEGER,
            signal_type TEXT NOT NULL CHECK(signal_type IN ('BUY_YES', 'BUY_NO', 'SELL_YES', 'SELL_NO', 'HOLD')),
            confidence REAL DEFAULT 0.5,
            rationale TEXT,
            executed INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (market_id) REFERENCES markets(id),
            FOREIGN KEY (strategy_id) REFERENCES strategies(id)
        )
    ''')
    
    # Indexes for performance
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_prices_market_time ON prices(market_id, timestamp)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_trades_market ON trades(market_id)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_trades_status ON trades(status)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_performance_date ON performance(date)')
    cursor.execute('CREATE INDEX IF NOT EXISTS idx_signals_executed ON signals(executed)')
    
    conn.commit()
    conn.close()
    print(f"Database initialized at {DATABASE_PATH}")


def drop_all_tables():
    """Drop all tables (for testing/reset)"""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('DROP TABLE IF EXISTS signals')
    cursor.execute('DROP TABLE IF EXISTS performance')
    cursor.execute('DROP TABLE IF EXISTS trades')
    cursor.execute('DROP TABLE IF EXISTS strategies')
    cursor.execute('DROP TABLE IF EXISTS prices')
    cursor.execute('DROP TABLE IF EXISTS markets')
    conn.commit()
    conn.close()


def backup_database(backup_path: Optional[str] = None) -> str:
    """Create a backup of the database"""
    if backup_path is None:
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        backup_path = f"polymarket_backup_{timestamp}.db"
    
    conn = get_connection()
    backup = sqlite3.connect(backup_path)
    conn.backup(backup)
    conn.close()
    backup.close()
    return backup_path


if __name__ == '__main__':
    init_database()
