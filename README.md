# Blockchain Revenue Analyzer

A simple Web3.py script that analyzes token transfers to a treasury address and calculates revenue with special handling for Yearn vault tokens.

## Features

- Fetches all ERC20 transfer events to a specified address
- Automatically detects Yearn v2/v3 vault tokens
- For vault tokens, calculates value based on underlying asset and pricePerShare
- Prices all tokens using DeFi Llama historical price API
- Generates revenue reports with:
  - Total revenue summary
  - Top tokens by revenue
  - CSV export of all transfers
  - Bar chart of revenue by token
  - Time-series chart of cumulative revenue

## Installation

```bash
pip install -r requirements.txt
```

## Usage

### Quick Start

Edit the configuration in `revenue_analyzer.py`:

```python
TREASURY_ADDRESS = "0xYourTreasuryAddress"
FROM_BLOCK = 18500000  # Starting block
TO_BLOCK = 18510000    # Ending block (or None for latest)
```

Then run:

```bash
python revenue_analyzer.py
```

### Programmatic Usage

```python
from revenue_analyzer import RevenueAnalyzer

# Initialize
analyzer = RevenueAnalyzer(rpc_url="https://eth.llamarpc.com")

# Get transfers
transfers = analyzer.get_transfers(
    address="0x93A62dA5a14C80f265DAbC077fCEE437B1a0Efde",
    from_block=18500000,
    to_block=18510000
)

# Add pricing
transfers = analyzer.price_tokens(transfers)

# Generate report
analyzer.generate_report(transfers, output_prefix="my_report")
```

## Configuration Options

### RPC Endpoint
By default uses the free public RPC at `https://eth.llamarpc.com`. You can specify your own:

```python
analyzer = RevenueAnalyzer(rpc_url="https://your-rpc-endpoint.com")
```

### Time Frames
You can specify blocks or use timestamps:
- `from_block`: Starting block number
- `to_block`: Ending block number (None for latest)

## Output Files

The script generates:
- `revenue_report.csv` - Detailed transfer data
- `revenue_report_charts.png` - Visualization charts
- Console output with summary statistics

## How It Works

1. **Transfer Detection**: Uses Web3 event filters to find all ERC20 Transfer events to the treasury
2. **Yearn Vault Handling**: 
   - Detects vaults by checking for `asset()` (v3) or `token()` (v2) methods
   - Gets `pricePerShare` at the transfer block
   - Calculates: `vault_tokens * pricePerShare * underlying_price`
3. **Pricing**: Uses DeFi Llama's historical price API with caching
4. **Reporting**: Aggregates data and creates visualizations

## Limitations

- Requires tokens to be listed on DeFi Llama for pricing
- Public RPC may have rate limits for large block ranges
- Only tracks incoming transfers (revenue), not outgoing (expenses)

## Example Output

```
=== REVENUE ANALYSIS REPORT ===

Total Revenue: $1,234,567.89
Total Transfers: 145
Priced Transfers: 142
Unpriced Transfers: 3

=== TOP TOKENS BY REVENUE ===

yvUSDC (Yearn Vault): $456,789.12 (23 transfers)
yvWETH (Yearn Vault): $234,567.89 (15 transfers)
USDC: $123,456.78 (45 transfers)
```