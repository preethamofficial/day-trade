# Web trading platform

The web platform adds a FastAPI backend and a React frontend to the day-trader skill.
It keeps the Version 3 risk rules and adds broker adapters, AI stock discovery,
paper execution, approval and bounded automation modes, reports and audit.

## Run locally

Backend:
```
cd day-trader-skill
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Frontend development:
```
cd day-trader-skill/frontend
npm install
npm run dev
```
Open http://127.0.0.1:5173. The Vite dev server proxies /api to the backend.

Production frontend build:
```
cd day-trader-skill/frontend
npm run build
```
The backend serves frontend/dist when it exists.

## Main features
- Login and profile with HTTP-only session cookie.
- Trade planner: choose total trades, money per trade, stop loss, take profit, win rate and daily loss. See best, expected and worst case with estimated charges before saving the plan.
- Practice simulator: optional simulated market data, labeled simulator everywhere, so automatic paper trading can be tested without a broker connection or NSE market hours. The switch is in Plan and test and in Settings.
- Background automation loop: active paper sessions tick about every 15 seconds (`TRADER_AUTOMATION_LOOP_ENABLED`, `TRADER_AUTOMATION_LOOP_INTERVAL_SECONDS`). Still paper only, still time limited and still disarmed on restart.
- Broker connections for Groww and Angel One.
- Configuration panel with server-side validation and audit.
- AI discovery workspace with explanations.
- Three modes: Analysis Only, Approval Required, Bounded Automation.
- Paper portfolio, orders, executions and daily reports.
- Settings and audit views.
- Dark and light themes, responsive layout.
