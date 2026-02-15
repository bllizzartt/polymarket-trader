"""
Historical Data Collector for Polymarket
Pulls market data from Polymarket Gamma API
"""
import os
import sys
import json
import time
import logging
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any
import requests
from contextlib import contextmanager

from database import get_connection, transaction

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Polymarket Gamma API endpoints
GAMMA_API_BASE = "https://gamma-api.polymarket.com"
MARKETS_ENDPOINT = f"{GAMMA_API_BASE}/markets"
EVENTS_ENDPOINT = f"{GAMMA_API_BASE}/events"
TICKER_ENDPOINT = f"{GAMMA_API_BASE}/ticker"

# Rate limiting
REQUEST_DELAY = 0.5  # seconds between requests


class PolymarketAPIError(Exception):
    """Custom exception for Polymarket API errors"""
    pass


@contextmanager
def api_rate_limiter():
    """Context manager for rate limiting API calls"""
    yield
    time.sleep(REQUEST_DELAY)


def fetch_markets(
    limit: int = 100,
    offset: int = 0,
    active: bool = True,
    archived: bool = False,
    category: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Fetch markets from Polymarket Gamma API"""
    params = {
        'limit': limit,
        'offset': offset,
        'active': active,
        'archived': archived
    }
    if category:
        params['category'] = category
    
    with api_rate_limiter():
        try:
            response = requests.get(MARKETS_ENDPOINT, params=params, timeout=30)
            response.raise_for_status()
            data = response.json()
            
            if 'markets' in data:
                return data['markets']
            elif isinstance(data, list):
                return data
            else:
                logger.warning(f"Unexpected API response format: {data}")
                return []
                
        except requests.exceptions.RequestException as e:
            logger.error(f"API request failed: {e}")
            raise PolymarketAPIError(f"Failed to fetch markets: {e}")


def fetch_market_details(market_id: str) -> Optional[Dict[str, Any]]:
    """Fetch detailed information for a specific market"""
    with api_rate_limiter():
        try:
            response = requests.get(f"{MARKETS_ENDPOINT}/{market_id}", timeout=30)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to fetch market {market_id}: {e}")
            return None


def fetch_market_history(
    market_id: str,
    start_time: Optional[datetime] = None,
    end_time: Optional[datetime] = None,
    interval: str = '1h'
) -> List[Dict[str, Any]]:
    """Fetch price history for a market"""
    params = {
        'market_id': market_id,
        'interval': interval
    }
    if start_time:
        params['start_time'] = int(start_time.timestamp())
    if end_time:
        params['end_time'] = int(end_time.timestamp())
    
    with api_rate_limiter():
        try:
            response = requests.get(f"{MARKETS_ENDPOINT}/{market_id}/history", params=params, timeout=30)
            response.raise_for_status()
            data = response.json()
            return data.get('history', [])
        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to fetch history for market {market_id}: {e}")
            return []


def fetch_events(category: Optional[str] = None) -> List[Dict[str, Any]]:
    """Fetch events (market groups)"""
    params = {}
    if category:
        params['category'] = category
    
    with api_rate_limiter():
        try:
            response = requests.get(EVENTS_ENDPOINT, params=params, timeout=30)
            response.raise_for_status()
            return response.json().get('events', [])
        except requests.exceptions.RequestException as e:
            logger.error(f"Failed to fetch events: {e}")
            return []


def normalize_market_data(market: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize market data from API to database schema"""
    # Handle nested outcome if present
    outcome = None
    if market.get('outcome'):
        if isinstance(market['outcome'], dict):
            outcome = market['outcome'].get('value', market['outcome'].get('name'))
        else:
            outcome = market['outcome']
    
    # Determine resolution status
    resolved = 0
    if market.get('closed', False) or market.get('resolved', False):
        resolved = 1
    
    # Parse dates
    start_date = None
    end_date = None
    if market.get('creationDate'):
        try:
            start_date = datetime.fromtimestamp(market['creationDate'] / 1000).isoformat()
        except:
            pass
    if market.get('endDate') or market.get('expirationDate'):
        try:
            ts = market.get('endDate') or market.get('expirationDate')
            end_date = datetime.fromtimestamp(ts / 1000).isoformat()
        except:
            pass
    
    # Generate slug from title
    title = market.get('question') or market.get('title', '')
    slug = ''.join(c if c.isalnum() or c in ' -_' else '_' for c in title.lower())
    slug = slug.replace(' ', '-')[:100]
    
    return {
        'id': market.get('id') or market.get('clobTokenId'),
        'title': title,
        'slug': slug,
        'category': market.get('category', 'Unknown'),
        'start_date': start_date,
        'end_date': end_date,
        'resolved': resolved,
        'outcome': outcome,
        'volume': market.get('volume', 0) or 0
    }


def normalize_price_data(price_entry: Dict[str, Any], market_id: str) -> Dict[str, Any]:
    """Normalize price data from API to database schema"""
    return {
        'market_id': market_id,
        'timestamp': datetime.fromtimestamp(
            price_entry.get('timestamp', price_entry.get('time', 0)) / 1000
        ).isoformat(),
        'yes_price': price_entry.get('yes_price', price_entry.get('y')),
        'no_price': price_entry.get('no_price', price_entry.get('n')),
        'volume': price_entry.get('volume', 0)
    }


class DataCollector:
    """Main data collector class"""
    
    def __init__(self):
        self.markets_collected = 0
        self.prices_collected = 0
        self.errors = []
    
    def collect_all_markets(
        self,
        limit: int = 200,
        categories: Optional[List[str]] = None,
        include_archived: bool = False
    ) -> Dict[str, Any]:
        """Collect all markets from Polymarket"""
        logger.info(f"Starting market collection (limit={limit}, archived={include_archived})")
        
        markets = fetch_markets(
            limit=limit,
            active=not include_archived,
            archived=include_archived
        )
        
        if not markets:
            logger.warning("No markets returned from API")
            return {'collected': 0, 'errors': []}
        
        saved_count = 0
        with transaction() as conn:
            cursor = conn.cursor()
            
            for market in markets:
                try:
                    normalized = normalize_market_data(market)
                    
                    cursor.execute('''
                        INSERT OR REPLACE INTO markets 
                        (id, title, slug, category, start_date, end_date, resolved, outcome, volume)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ''', (
                        normalized['id'],
                        normalized['title'],
                        normalized['slug'],
                        normalized['category'],
                        normalized['start_date'],
                        normalized['end_date'],
                        normalized['resolved'],
                        normalized['outcome'],
                        normalized['volume']
                    ))
                    saved_count += 1
                except Exception as e:
                    error_msg = f"Error saving market {market.get('id')}: {e}"
                    logger.error(error_msg)
                    self.errors.append(error_msg)
        
        self.markets_collected = saved_count
        logger.info(f"Collected {saved_count} markets")
        return {'collected': saved_count, 'errors': self.errors}
    
    def collect_market_prices(
        self,
        market_id: str,
        days_back: int = 30
    ) -> int:
        """Collect price history for a specific market"""
        end_time = datetime.now()
        start_time = end_time - timedelta(days=days_back)
        
        history = fetch_market_history(market_id, start_time, end_time)
        
        if not history:
            return 0
        
        saved_count = 0
        with transaction() as conn:
            cursor = conn.cursor()
            
            for price_entry in history:
                try:
                    normalized = normalize_price_data(price_entry, market_id)
                    
                    cursor.execute('''
                        INSERT OR IGNORE INTO prices
                        (market_id, timestamp, yes_price, no_price, volume)
                        VALUES (?, ?, ?, ?, ?)
                    ''', (
                        normalized['market_id'],
                        normalized['timestamp'],
                        normalized['yes_price'],
                        normalized['no_price'],
                        normalized['volume']
                    ))
                    if cursor.rowcount > 0:
                        saved_count += 1
                except Exception as e:
                    logger.error(f"Error saving price for {market_id}: {e}")
        
        self.prices_collected += saved_count
        return saved_count
    
    def collect_all_prices(self, days_back: int = 30, batch_size: int = 50) -> Dict[str, Any]:
        """Collect prices for all markets in database"""
        conn = get_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT id, title FROM markets ORDER BY volume DESC LIMIT ?', (batch_size,))
        markets = cursor.fetchall()
        conn.close()
        
        total_prices = 0
        for market in markets:
            market_id = market['id']
            count = self.collect_market_prices(market_id, days_back)
            total_prices += count
            logger.info(f"Collected {count} price points for market {market_id}")
        
        return {'prices_collected': total_prices, 'errors': self.errors}
    
    def update_market_resolutions(self) -> Dict[str, Any]:
        """Update market resolution status"""
        conn = get_connection()
        cursor = conn.cursor()
        
        # Get markets that might be resolved
        cursor.execute('SELECT id FROM markets WHERE resolved = 0')
        markets = cursor.fetchall()
        conn.close()
        
        updated = 0
        for market in markets:
            details = fetch_market_details(market['id'])
            if details and details.get('closed'):
                with transaction() as conn:
                    cursor = conn.cursor()
                    outcome = details.get('outcome')
                    if isinstance(outcome, dict):
                        outcome = outcome.get('value', outcome.get('name'))
                    
                    cursor.execute('''
                        UPDATE markets SET resolved = 1, outcome = ?, volume = ?
                        WHERE id = ?
                    ''', (outcome, details.get('volume', 0), market['id']))
                    updated += 1
        
        return {'markets_resolved': updated}
    
    def get_collection_stats(self) -> Dict[str, Any]:
        """Get statistics about collected data"""
        conn = get_connection()
        cursor = conn.cursor()
        
        cursor.execute('SELECT COUNT(*) FROM markets')
        market_count = cursor.fetchone()[0]
        
        cursor.execute('SELECT COUNT(*) FROM prices')
        price_count = cursor.fetchone()[0]
        
        cursor.execute('SELECT COUNT(*) FROM markets WHERE resolved = 1')
        resolved_count = cursor.fetchone()[0]
        
        cursor.execute('SELECT SUM(volume) FROM markets')
        total_volume = cursor.fetchone()[0] or 0
        
        conn.close()
        
        return {
            'markets': market_count,
            'prices': price_count,
            'resolved_markets': resolved_count,
            'total_volume': total_volume,
            'collection_errors': len(self.errors)
        }


def run_full_collection(
    market_limit: int = 200,
    price_days: int = 90,
    categories: Optional[List[str]] = None
) -> Dict[str, Any]:
    """Run full data collection pipeline"""
    collector = DataCollector()
    
    stats = {
        'start_time': datetime.now().isoformat(),
        'markets': {},
        'prices': {},
        'resolutions': {},
        'end_time': None
    }
    
    # Step 1: Collect markets
    stats['markets'] = collector.collect_all_markets(
        limit=market_limit,
        categories=categories
    )
    
    # Step 2: Collect prices for top markets
    stats['prices'] = collector.collect_all_prices(days_back=price_days)
    
    # Step 3: Update resolutions
    stats['resolutions'] = collector.update_market_resolutions()
    
    stats['end_time'] = datetime.now().isoformat()
    stats['final_stats'] = collector.get_collection_stats()
    
    return stats


if __name__ == '__main__':
    import argparse
    
    parser = argparse.ArgumentParser(description='Polymarket Data Collector')
    parser.add_argument('--markets', type=int, default=200, help='Number of markets to collect')
    parser.add_argument('--prices', action='store_true', help='Collect price history')
    parser.add_argument('--days', type=int, default=90, help='Days of price history')
    parser.add_argument('--full', action='store_true', help='Run full collection')
    parser.add_argument('--stats', action='store_true', help='Show collection statistics')
    
    args = parser.parse_args()
    
    if args.stats:
        collector = DataCollector()
        stats = collector.get_collection_stats()
        print(json.dumps(stats, indent=2))
    elif args.full:
        results = run_full_collection(market_limit=args.markets, price_days=args.days)
        print(json.dumps(results, indent=2))
    elif args.prices:
        collector = DataCollector()
        results = collector.collect_all_prices(days_back=args.days)
        print(json.dumps(results, indent=2))
    else:
        collector = DataCollector()
        results = collector.collect_all_markets(limit=args.markets)
        print(json.dumps(results, indent=2))
