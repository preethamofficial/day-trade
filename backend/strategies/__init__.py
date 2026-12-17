"""Strategy definitions. The current supported strategy is intraday breakout."""

__all__ = ["SUPPORTED_STRATEGY", "STRATEGY_DESCRIPTION"]

SUPPORTED_STRATEGY = "intraday_breakout"
STRATEGY_DESCRIPTION = (
    "Long-only NSE cash-equity intraday breakout: price above the 20-bar average, "
    "9-bar average above 20-bar average, RSI in a momentum range, volume confirmation, "
    "price near the 20-bar high, and a slot size that fits the INR 500 cap including charges."
)
