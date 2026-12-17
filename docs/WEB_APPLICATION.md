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
- Broker connections for Groww and Angel One.
- Configuration panel with server-side validation and audit.
- AI discovery workspace with explanations.
- Three modes: Analysis Only, Approval Required, Bounded Automation.
- Paper portfolio, orders, executions and daily reports.
- Settings and audit views.
- Dark and light themes, responsive layout.
