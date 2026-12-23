# Deployment

## Vercel

The live demo runs as two Vercel projects, one rooted at `backend` and one at `frontend`.

| Project | Environment variables |
| :--- | :--- |
| Backend | `JWT_SECRET`, `LLM_PROVIDER` and the provider's key and model |
| Frontend | `NEXT_PUBLIC_API_URL`, the backend URL followed by `/api/v1` |

By default the backend uses SQLite in `/tmp`. Each instance has its own copy, and it is lost on restart. Set `DATABASE_URL` to a PostgreSQL database to keep data.

## Containers

Run the API and the Celery worker from the same image, scaled separately, with managed PostgreSQL, Redis and Qdrant. `docker-compose.yml` shows the wiring.

## Before opening it to other people

- Set a long random `JWT_SECRET`. The default is public.
- Remove the demo account. `demo@example.com` accepts any password of at least 10 characters and resets to it.
- Restrict cross-origin requests. `backend/app/main.py` allows every origin and does not read `CORS_ORIGINS` yet.
- Serve everything over HTTPS.
