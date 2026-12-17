"""Shared foundation for the day-trader-skill project.

The eleven original skills stay standalone, standard-library Python 3.8 tools.
This package adds the shared pieces requested by the recreation brief:

  markets    market profiles (US, India, crypto, forex) and time handling
  workspace  versioned hand-off artifacts, atomic writes, staleness checks
  config     validated configuration with safe paper default
  simulator  local paper broker, strategy engine and daily reports
  groww      Groww read-only connector and order preview (no live orders)
  india      India market CLI (quote, daily scan, NSE opening-range scan)
  charges    NSE cash-equity brokerage and tax estimates
  india_v3   Version 3 India plan: slot allocation, guards, session
             authorization, execution reconciliation, daily net P&L report

New modules need Python 3.9 or newer for the standard-library zoneinfo module.
"""

__version__ = "1.1.0"
SCHEMA_VERSION = "1.0"
