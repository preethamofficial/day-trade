# PDF Requirements Traceability

This table maps the PDF guide requirements to the files that implement them.
The upstream repository was used as the reference implementation.

| Requirement | Status | Where |
| --- | --- | --- |
| Keep the original eleven skills and their tools | Done | `trader-*` skill folders, `tests/test_*.py` |
| Standalone skills run on Python 3.8 | Done | `tests/test_repo.py::test_every_tool_runs_on_python_3_8` |
| Preserve MIT license and notices | Done | `LICENSE`, README fine print |
| Shared timezone and market handling | Done | `trader_core/markets.py` |
| Versioned artifact hand-off with provenance | Done | `trader_core/workspace.py` |
| Stale or missing data is rejected, never guessed | Done | `workspace.read_artifact`, `tests/test_core_workspace.py` |
| Validated config with paper default | Done | `trader_core/config.py`, `tests/test_core_markets.py` |
| Local paper simulator with fees, slippage, limits, reports | Done | `trader-simulator/`, `trader_core/simulator.py` |
| Walk-forward split without test tuning | Done | `simulator.walk_forward`, `docs/BACKTEST_METHODOLOGY.md` |
| Order safety: risk PASS, user `yes`, broker approval | Done | `trader_core/workflow.py`, `trader_core/groww.py`, `docs/SECURITY_AND_ORDER_SAFETY.md` |
| Groww read-only connector, no live orders | Done | `trader-groww/`, `trader_core/groww.py` |
| India NSE support: timezone, symbols, rupees | Done | `trader_core/india.py`, patched upstream scripts, `docs/INDIA_MARKET_GUIDE.md` |
| India compliance check before live automation | Done | `docs/INDIA_ALGO_COMPLIANCE_CHECK.md` |
| India Version 2 config kept unchanged | Done | `trader-budget/config.india.example.json` |
| India Version 3 plan and safeguards | Done | `trader-budget/config.india.v3.example.json`, `docs/INDIA_TRADING_PLAN_V3.md`, `trader_core/charges.py`, `trader_core/india_v3.py` |
| Charges and taxes included in allocation | Done | `charges.side_charges`, `india_v3.allocate_slot`, simulator `charge_model` |
| Reconcile actual Groww executions, never assume fills | Done | `india_v3.reconcile_executions`, `india_v3.daily_net_pnl_report` |
| Daily net P&L report | Done | `india_v3.daily_net_pnl_report`, `trader_core/simulator.py` reports |
| Explicit session authorization for real-money automation | Done | `india_v3.SessionAuthorization` |
| No leverage, no F&O, no short, no forced trades | Done | `india_v3.validate_plan`, `config.example.json` |
| Documentation set (guides, audits, troubleshooting) | Done | `docs/`, `reports/TEST_REPORT.md`, `CHANGELOG.md` |
| Offline tests with real test results reported | Done | `tests/`, `reports/TEST_REPORT.md` |

## Notes

- The PDF asks for automation only inside explicit limits. The project keeps
  automation bounded in configuration and keeps live execution disabled by
  default in code.
- Version 2 India configuration is preserved byte for byte. Version 3 lives
  in a new file and a new module.
