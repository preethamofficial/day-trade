# AI trading engine

The engine uses deterministic rules on broker candles. It does not use a black box.

## Flow
1. Load broker market data.
2. Compute indicators such as RSI, SMA and ATR.
3. Rank candidates and explain why each passed or failed.
4. Create proposals in Approval Required mode.
5. Auto-execute only inside an authorized bounded session.

## Modes
- Analysis Only: scan and explain. No proposals or orders.
- Approval Required: proposals wait for human approval.
- Bounded Automation: paper orders inside a typed, time-limited, revocable session.

## Safety
- Risk checks run again at approval and order time.
- Emergency stop blocks all new orders.
- Sessions are disarmed on restart.
