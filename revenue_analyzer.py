#!/usr/bin/env python3
"""
Blockchain Revenue Analyzer
Analyzes transfer events to a treasury address and calculates revenue
with special handling for Yearn vault tokens
"""

import json
import csv
import time
import os
from datetime import datetime, timezone
from typing import Dict, List, Tuple, Optional
from dataclasses import dataclass
import requests
from web3 import Web3
from web3.exceptions import ContractLogicError
import matplotlib.pyplot as plt
from collections import defaultdict

# Configuration
DEFAULT_RPC = os.getenv("ETH_RPC_URL", "https://eth.llamarpc.com")  
TRANSFER_EVENT_SIGNATURE = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
TRANSFER_EVENT_ABI = json.dumps([{
    "anonymous": False,
    "inputs": [
        {"indexed": True, "name": "from", "type": "address"},
        {"indexed": True, "name": "to", "type": "address"},
        {"indexed": False, "name": "value", "type": "uint256"}
    ],
    "name": "Transfer",
    "type": "event"
}])

# Minimal ERC20 ABI
ERC20_ABI = json.dumps([
    {"constant": True, "inputs": [], "name": "decimals", "outputs": [{"type": "uint8"}], "type": "function"},
    {"constant": True, "inputs": [], "name": "symbol", "outputs": [{"type": "string"}], "type": "function"},
    {"constant": True, "inputs": [], "name": "name", "outputs": [{"type": "string"}], "type": "function"},
])

# Yearn Vault ABI (minimal)
YEARN_VAULT_ABI = json.dumps([
    {"constant": True, "inputs": [], "name": "token", "outputs": [{"type": "address"}], "type": "function"},
    {"constant": True, "inputs": [], "name": "asset", "outputs": [{"type": "address"}], "type": "function"},
    {"constant": True, "inputs": [], "name": "pricePerShare", "outputs": [{"type": "uint256"}], "type": "function"},
    {"constant": True, "inputs": [], "name": "decimals", "outputs": [{"type": "uint8"}], "type": "function"},
])


@dataclass
class Transfer:
    """Represents a token transfer"""
    block_number: int
    timestamp: int
    tx_hash: str
    token_address: str
    token_symbol: str
    from_address: str
    to_address: str
    amount_raw: int
    amount_decimal: float
    is_yearn_vault: bool
    underlying_token: Optional[str] = None
    price_per_share: Optional[float] = None
    usd_value: Optional[float] = None


class RevenueAnalyzer:
    def __init__(self, rpc_url: str = DEFAULT_RPC):
        """Initialize the revenue analyzer"""
        self.w3 = Web3(Web3.HTTPProvider(rpc_url))
        if not self.w3.is_connected():
            raise ConnectionError(f"Failed to connect to RPC at {rpc_url}")
        print(f"Connected to blockchain, latest block: {self.w3.eth.block_number}")
        
        self.token_cache = {}  # Cache token info
        self.yearn_vault_cache = {}  # Cache vault detection
        self.price_cache = {}  # Cache price data
        
    def get_transfers(self, address: str, from_block: int, to_block: int = None, batch_size: int = 10000) -> List[Transfer]:
        """Get all transfer events to the specified address with batching to avoid rate limits"""
        address = Web3.to_checksum_address(address)
        if to_block is None:
            to_block = self.w3.eth.block_number
            
        print(f"Fetching transfers to {address} from block {from_block} to {to_block}")
        total_blocks = to_block - from_block
        print(f"Total blocks to scan: {total_blocks:,} (using batch size of {batch_size:,})")
        
        all_transfers = []
        current_block = from_block
        batch_num = 0
        
        while current_block < to_block:
            batch_num += 1
            batch_end = min(current_block + batch_size - 1, to_block)
            
            print(f"Batch {batch_num}: Fetching blocks {current_block:,} to {batch_end:,} ({batch_end - current_block + 1:,} blocks)")
            
            # Create filter for Transfer events TO the address
            transfer_filter = {
                'fromBlock': current_block,
                'toBlock': batch_end,
                'topics': [
                    TRANSFER_EVENT_SIGNATURE,
                    None,  # from address (any)
                    '0x' + address[2:].lower().rjust(64, '0')  # to address (our treasury)
                ]
            }
            
            try:
                logs = self.w3.eth.get_logs(transfer_filter)
                print(f"  Found {len(logs)} transfer events in this batch")
                
                for log in logs:
                    try:
                        transfer = self._parse_transfer_log(log, address)
                        if transfer:
                            all_transfers.append(transfer)
                    except Exception as e:
                        print(f"  Error parsing log {log['transactionHash'].hex()}: {e}")
                        
            except Exception as e:
                print(f"  Error fetching batch {batch_num}: {e}")
                print(f"  Retrying with smaller batch size...")
                # If batch fails, try with half the batch size
                if batch_size > 1000:
                    smaller_transfers = self.get_transfers(address, current_block, batch_end, batch_size // 2)
                    all_transfers.extend(smaller_transfers)
                else:
                    print(f"  Skipping batch due to persistent errors")
                    
            current_block = batch_end + 1
            
            # Small delay to avoid rate limiting
            if batch_num % 5 == 0:
                time.sleep(0.5)
                
        print(f"\nTotal transfers found: {len(all_transfers)}")
        return all_transfers
    
    def _parse_transfer_log(self, log, treasury_address: str) -> Optional[Transfer]:
        """Parse a transfer log into a Transfer object"""
        token_address = log['address']
        tx_hash = log['transactionHash'].hex()
        block_number = log['blockNumber']
        
        # Decode the transfer amount
        amount_raw = int(log['data'].hex(), 16) if log['data'] else 0
        if amount_raw == 0:
            return None
            
        # Get block timestamp
        block = self.w3.eth.get_block(block_number)
        timestamp = block['timestamp']
        
        # Get token info
        token_info = self._get_token_info(token_address)
        if not token_info:
            return None
            
        # Calculate decimal amount
        amount_decimal = amount_raw / (10 ** token_info['decimals'])
        
        # Check if it's a Yearn vault
        is_yearn, underlying, pps = self._check_yearn_vault(token_address, block_number)
        
        # Decode from address
        from_address = '0x' + log['topics'][1].hex()[26:] if len(log['topics']) > 1 else '0x0'
        
        return Transfer(
            block_number=block_number,
            timestamp=timestamp,
            tx_hash=tx_hash,
            token_address=token_address,
            token_symbol=token_info['symbol'],
            from_address=from_address,
            to_address=treasury_address,
            amount_raw=amount_raw,
            amount_decimal=amount_decimal,
            is_yearn_vault=is_yearn,
            underlying_token=underlying,
            price_per_share=pps
        )
    
    def _get_token_info(self, token_address: str) -> Optional[Dict]:
        """Get token information (symbol, decimals)"""
        if token_address in self.token_cache:
            return self.token_cache[token_address]
            
        try:
            contract = self.w3.eth.contract(address=token_address, abi=ERC20_ABI)
            info = {
                'decimals': contract.functions.decimals().call(),
                'symbol': contract.functions.symbol().call(),
            }
            try:
                info['name'] = contract.functions.name().call()
            except:
                info['name'] = info['symbol']
                
            self.token_cache[token_address] = info
            return info
        except Exception as e:
            print(f"Error getting token info for {token_address}: {e}")
            return None
    
    def _check_yearn_vault(self, token_address: str, block_number: int) -> Tuple[bool, Optional[str], Optional[float]]:
        """Check if token is a Yearn vault and get underlying info"""
        if token_address in self.yearn_vault_cache:
            cached = self.yearn_vault_cache[token_address]
            if cached['is_vault']:
                # Get pricePerShare at specific block
                try:
                    contract = self.w3.eth.contract(address=token_address, abi=YEARN_VAULT_ABI)
                    pps = contract.functions.pricePerShare().call(block_identifier=block_number)
                    decimals = contract.functions.decimals().call()
                    pps_decimal = pps / (10 ** decimals)
                    return True, cached['underlying'], pps_decimal
                except:
                    return True, cached['underlying'], cached.get('pps', 1.0)
            return False, None, None
            
        try:
            contract = self.w3.eth.contract(address=token_address, abi=YEARN_VAULT_ABI)
            
            # Try to get underlying token (v3 uses asset, v2 uses token)
            underlying = None
            try:
                underlying = contract.functions.asset().call()
            except:
                try:
                    underlying = contract.functions.token().call()
                except:
                    pass
                    
            if underlying and underlying != '0x0000000000000000000000000000000000000000':
                # Get pricePerShare
                try:
                    pps = contract.functions.pricePerShare().call(block_identifier=block_number)
                    decimals = contract.functions.decimals().call()
                    pps_decimal = pps / (10 ** decimals)
                except:
                    pps_decimal = 1.0
                    
                self.yearn_vault_cache[token_address] = {
                    'is_vault': True,
                    'underlying': underlying,
                    'pps': pps_decimal
                }
                return True, underlying, pps_decimal
                
        except:
            pass
            
        self.yearn_vault_cache[token_address] = {'is_vault': False}
        return False, None, None
    
    def price_tokens(self, transfers: List[Transfer]) -> List[Transfer]:
        """Add USD pricing to transfers using DeFi Llama"""
        print("Fetching token prices from DeFi Llama...")
        
        for transfer in transfers:
            # Determine which token to price
            token_to_price = transfer.underlying_token if transfer.is_yearn_vault else transfer.token_address
            
            # Get price from DeFi Llama
            price = self._get_defi_llama_price(token_to_price, transfer.timestamp)
            
            if price:
                # Calculate USD value
                if transfer.is_yearn_vault and transfer.price_per_share:
                    # For Yearn vaults: amount * pricePerShare * underlying_price
                    transfer.usd_value = transfer.amount_decimal * transfer.price_per_share * price
                else:
                    # For regular tokens: amount * price
                    transfer.usd_value = transfer.amount_decimal * price
            else:
                print(f"Could not get price for {transfer.token_symbol} at block {transfer.block_number}")
                
        return transfers
    
    def _get_defi_llama_price(self, token_address: str, timestamp: int) -> Optional[float]:
        """Get historical price from DeFi Llama"""
        cache_key = f"{token_address}_{timestamp}"
        if cache_key in self.price_cache:
            return self.price_cache[cache_key]
            
        try:
            # DeFi Llama expects ethereum: prefix for Ethereum tokens
            token_id = f"ethereum:{token_address.lower()}"
            url = f"https://coins.llama.fi/prices/historical/{timestamp}/{token_id}"
            
            response = requests.get(url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                if 'coins' in data and token_id in data['coins']:
                    price = data['coins'][token_id]['price']
                    self.price_cache[cache_key] = price
                    return price
        except Exception as e:
            print(f"Error fetching price for {token_address}: {e}")
            
        return None
    
    def generate_report(self, transfers: List[Transfer], output_prefix: str = "revenue_report"):
        """Generate reports and visualizations"""
        print("\n=== REVENUE ANALYSIS REPORT ===\n")
        
        # Calculate totals
        total_usd = sum(t.usd_value for t in transfers if t.usd_value)
        priced_transfers = [t for t in transfers if t.usd_value]
        unpriced_transfers = [t for t in transfers if not t.usd_value]
        
        print(f"Total Revenue: ${total_usd:,.2f}")
        print(f"Total Transfers: {len(transfers)}")
        print(f"Priced Transfers: {len(priced_transfers)}")
        print(f"Unpriced Transfers: {len(unpriced_transfers)}")
        
        # Group by token
        token_totals = defaultdict(lambda: {'amount': 0, 'usd': 0, 'count': 0, 'is_vault': False})
        for t in transfers:
            key = t.token_symbol
            token_totals[key]['amount'] += t.amount_decimal
            token_totals[key]['usd'] += t.usd_value or 0
            token_totals[key]['count'] += 1
            token_totals[key]['is_vault'] = t.is_yearn_vault
            
        # Sort by USD value
        sorted_tokens = sorted(token_totals.items(), key=lambda x: x[1]['usd'], reverse=True)
        
        print("\n=== TOP TOKENS BY REVENUE ===\n")
        for symbol, data in sorted_tokens[:10]:
            vault_tag = " (Yearn Vault)" if data['is_vault'] else ""
            print(f"{symbol}{vault_tag}: ${data['usd']:,.2f} ({data['count']} transfers)")
            
        # Save to CSV
        csv_file = f"{output_prefix}.csv"
        with open(csv_file, 'w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['Timestamp', 'Block', 'Token', 'Amount', 'USD Value', 'Is Vault', 'TX Hash'])
            for t in transfers:
                writer.writerow([
                    datetime.fromtimestamp(t.timestamp, tz=timezone.utc).isoformat(),
                    t.block_number,
                    t.token_symbol,
                    t.amount_decimal,
                    t.usd_value or 0,
                    t.is_yearn_vault,
                    t.tx_hash
                ])
        print(f"\nDetailed transfers saved to {csv_file}")
        
        # Create visualizations
        self._create_charts(transfers, sorted_tokens[:10], output_prefix)
        
    def _create_charts(self, transfers: List[Transfer], top_tokens, output_prefix: str):
        """Create visualization charts"""
        # Prepare data
        priced_transfers = [t for t in transfers if t.usd_value]
        if not priced_transfers:
            print("No priced transfers to visualize")
            return
            
        # Sort by timestamp
        priced_transfers.sort(key=lambda x: x.timestamp)
        
        # Create figure with subplots
        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15, 6))
        
        # Chart 1: Revenue by Token (Bar chart)
        tokens = [t[0] for t in top_tokens]
        values = [t[1]['usd'] for t in top_tokens]
        
        ax1.bar(range(len(tokens)), values)
        ax1.set_xticks(range(len(tokens)))
        ax1.set_xticklabels(tokens, rotation=45, ha='right')
        ax1.set_ylabel('USD Value')
        ax1.set_title('Top 10 Tokens by Revenue')
        ax1.grid(axis='y', alpha=0.3)
        
        # Format y-axis as currency
        ax1.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, p: f'${x:,.0f}'))
        
        # Chart 2: Cumulative Revenue Over Time
        timestamps = [datetime.fromtimestamp(t.timestamp, tz=timezone.utc) for t in priced_transfers]
        cumulative = []
        total = 0
        for t in priced_transfers:
            total += t.usd_value
            cumulative.append(total)
            
        ax2.plot(timestamps, cumulative, linewidth=2)
        ax2.set_xlabel('Date')
        ax2.set_ylabel('Cumulative Revenue (USD)')
        ax2.set_title('Cumulative Revenue Over Time')
        ax2.grid(True, alpha=0.3)
        ax2.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, p: f'${x:,.0f}'))
        
        # Rotate x-axis labels
        plt.setp(ax2.xaxis.get_majorticklabels(), rotation=45, ha='right')
        
        plt.tight_layout()
        chart_file = f"{output_prefix}_charts.png"
        plt.savefig(chart_file, dpi=150, bbox_inches='tight')
        print(f"Charts saved to {chart_file}")
        plt.show()


def main():
    """Example usage"""
    # Configuration
    TREASURY_ADDRESS = "0x93A62dA5a14C80f265DAbC077fCEE437B1a0Efde"  # Example: Yearn Treasury
    # Approximate blocks for last 3 months (assuming ~12 sec per block, ~7200 blocks per day)
    # 3 months = ~90 days = ~648,000 blocks
    # Current block ~21,360,000 (as of late 2024)
    FROM_BLOCK = 22679439  # Approximately 3 months ago from current
    TO_BLOCK = None        # Latest block
    
    print("=" * 60)
    print("BLOCKCHAIN REVENUE ANALYZER")
    print("=" * 60)
    print(f"Treasury Address: {TREASURY_ADDRESS}")
    print(f"Block Range: {FROM_BLOCK} to {TO_BLOCK or 'latest'}")
    print("=" * 60)
    
    # Initialize analyzer
    analyzer = RevenueAnalyzer()
    
    # Get transfers
    transfers = analyzer.get_transfers(TREASURY_ADDRESS, FROM_BLOCK, TO_BLOCK)
    
    if not transfers:
        print("No transfers found in the specified range")
        return
        
    # Price tokens
    transfers = analyzer.price_tokens(transfers)
    
    # Generate report
    analyzer.generate_report(transfers)
    
    print("\n✅ Analysis complete!")


if __name__ == "__main__":
    main()