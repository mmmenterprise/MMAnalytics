# MMA Server
FastAPI backend for M&M RPro Analytics.

## Run locally
```bash
cd mma_server
pip install -r requirements.txt
uvicorn main:app --reload
```

## Endpoints
- `POST /onboard`                → create/update account (Authorization: Bearer <ONBOARD_TOKEN>); returns the account's upload token, replacing any earlier one
- `POST /upload`                 → all data uploads (Authorization: Bearer <token>)
- `POST /ask`                    → Ask AI: answers questions about the user's data with Claude (uses the user's stored Claude key)
- `GET  /health`

## Environment
Set `DATABASE_URL`, `SECRET_KEY`, `ENCRYPTION_KEY` and `ONBOARD_TOKEN` in production (Render).
Password emails use `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` and `FRONTEND_URL`.
