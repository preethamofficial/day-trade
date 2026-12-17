"""Configured NSE cash-equity discovery universe.

This is a static watch list of liquid NSE cash equities, not a live index
membership list. Market prices, volumes and indicators are always fetched from
the connected broker API. Edit this list to cover other NSE cash equities.
"""

from __future__ import annotations

from typing import Any, Dict, List

NSE_UNIVERSE: List[Dict[str, str]] = [
    {"symbol": "RELIANCE", "name": "Reliance Industries", "sector": "Energy"},
    {"symbol": "TCS", "name": "Tata Consultancy Services", "sector": "IT"},
    {"symbol": "HDFCBANK", "name": "HDFC Bank", "sector": "Banking"},
    {"symbol": "ICICIBANK", "name": "ICICI Bank", "sector": "Banking"},
    {"symbol": "INFY", "name": "Infosys", "sector": "IT"},
    {"symbol": "ITC", "name": "ITC", "sector": "Consumer"},
    {"symbol": "SBIN", "name": "State Bank of India", "sector": "Banking"},
    {"symbol": "BHARTIARTL", "name": "Bharti Airtel", "sector": "Telecom"},
    {"symbol": "LT", "name": "Larsen and Toubro", "sector": "Industrials"},
    {"symbol": "KOTAKBANK", "name": "Kotak Mahindra Bank", "sector": "Banking"},
    {"symbol": "AXISBANK", "name": "Axis Bank", "sector": "Banking"},
    {"symbol": "HINDUNILVR", "name": "Hindustan Unilever", "sector": "Consumer"},
    {"symbol": "MARUTI", "name": "Maruti Suzuki", "sector": "Auto"},
    {"symbol": "SUNPHARMA", "name": "Sun Pharmaceutical", "sector": "Pharma"},
    {"symbol": "TATAMOTORS", "name": "Tata Motors", "sector": "Auto"},
    {"symbol": "TITAN", "name": "Titan Company", "sector": "Consumer"},
    {"symbol": "BAJFINANCE", "name": "Bajaj Finance", "sector": "Financials"},
    {"symbol": "WIPRO", "name": "Wipro", "sector": "IT"},
    {"symbol": "POWERGRID", "name": "Power Grid Corporation", "sector": "Utilities"},
    {"symbol": "NTPC", "name": "NTPC", "sector": "Utilities"},
    {"symbol": "ONGC", "name": "Oil and Natural Gas Corporation", "sector": "Energy"},
    {"symbol": "COALINDIA", "name": "Coal India", "sector": "Mining"},
    {"symbol": "JSWSTEEL", "name": "JSW Steel", "sector": "Metals"},
    {"symbol": "TATASTEEL", "name": "Tata Steel", "sector": "Metals"},
    {"symbol": "ADANIPORTS", "name": "Adani Ports", "sector": "Infrastructure"},
    {"symbol": "ULTRACEMCO", "name": "UltraTech Cement", "sector": "Cement"},
    {"symbol": "HCLTECH", "name": "HCL Technologies", "sector": "IT"},
    {"symbol": "TECHM", "name": "Tech Mahindra", "sector": "IT"},
    {"symbol": "EICHERMOT", "name": "Eicher Motors", "sector": "Auto"},
    {"symbol": "DRREDDY", "name": "Dr Reddy's Laboratories", "sector": "Pharma"},
    {"symbol": "CIPLA", "name": "Cipla", "sector": "Pharma"},
    {"symbol": "NESTLEIND", "name": "Nestle India", "sector": "Consumer"},
    {"symbol": "HINDALCO", "name": "Hindalco Industries", "sector": "Metals"},
    {"symbol": "BPCL", "name": "Bharat Petroleum", "sector": "Energy"},
    {"symbol": "INDUSINDBK", "name": "IndusInd Bank", "sector": "Banking"},
    {"symbol": "HEROMOTOCO", "name": "Hero MotoCorp", "sector": "Auto"},
]

_BY_SYMBOL = {row["symbol"]: row for row in NSE_UNIVERSE}


def universe(limit: int = 20) -> List[Dict[str, str]]:
    limit = max(1, min(int(limit or 20), len(NSE_UNIVERSE)))
    return [dict(row) for row in NSE_UNIVERSE[:limit]]


def lookup(symbol: str) -> Dict[str, str]:
    return _BY_SYMBOL.get(str(symbol or "").upper(), {"symbol": str(symbol or "").upper(),
                                                       "name": str(symbol or "").upper(),
                                                       "sector": "Unknown"})
