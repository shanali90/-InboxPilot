from fastapi import FastAPI

from app.db import ensure_schema
from app.whatsapp.webhook import router as whatsapp_router

app = FastAPI()
app.include_router(whatsapp_router)


@app.on_event("startup")
def startup() -> None:
    ensure_schema()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
