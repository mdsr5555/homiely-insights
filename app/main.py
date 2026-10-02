"""FastAPI app. Pages arrive in v0.2; for now only a health check."""
from fastapi import FastAPI
from sqlalchemy import text

from app.db import get_engine

app = FastAPI(title="Homiely Insights")


@app.get("/health")
def health() -> dict[str, str]:
    with get_engine().connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}
