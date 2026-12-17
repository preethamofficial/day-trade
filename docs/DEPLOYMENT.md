# Deployment

1. Set environment variables from .env.example.
2. Install backend dependencies.
3. Build the frontend: cd frontend && npm run build.
4. Run the backend: python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000.
5. The backend serves frontend/dist when it exists.

Notes:
- Use a strong APP_SECRET_KEY and APP_ENCRYPTION_KEY.
- Set COOKIE_SECURE=true behind HTTPS.
- Keep live order submission disabled.
