#!/bin/bash
# Start Polymarket Trading Dashboard

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# Check if virtual environment exists
if [ -d "venv" ]; then
    source venv/bin/activate
fi

# Install dependencies if needed
if ! python -c "import flask" 2>/dev/null; then
    echo "Installing dependencies..."
    pip install -r requirements.txt
fi

# Initialize database
echo "Initializing database..."
python database.py

# Collect initial data (optional)
read -p "Collect market data? (y/n) " -n 1 -r
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
    echo "Collecting market data..."
    python data_collector.py --full
fi

# Start dashboard
echo "Starting dashboard..."
python dashboard.py --host 0.0.0.0 --port 5000
