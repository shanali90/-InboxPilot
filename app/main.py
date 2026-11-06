import json
import logging
import hmac

from fastapi import FastAPI
from fastapi import Depends, Header, HTTPException

from app.config import Settings, get_settings
from app.db import SessionLocal, connect_with_retry, engine, ensure_schema
from app.diagnostics import deployment_status
from app.whatsapp.webhook import router as whatsapp_router
from app.poll import router as poll_router

app = FastAPI()
app.include_router(whatsapp_router)
app.include_router(poll_router)
logger = logging.getLogger(__name__)


@app.on_event("startup")
def startup() -> None:
    settings = get_settings()
    if not settings.dry_run and not settings.allow_real_send:
        raise RuntimeError("Refusing to start with DRY_RUN=false unless ALLOW_REAL_SEND=true")
    try:
        connect_with_retry()
        ensure_schema()
    except Exception as error:
        logger.error("startup_check_failed exception_class=%s", type(error).__name__)
    logger.info("startup_status %s", json.dumps(deployment_status(settings, engine, SessionLocal), sort_keys=True))


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/cron/ping")
def cron_ping(
    x_cron_secret: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> dict[str, str]:
    expected = settings.cron_secret.get_secret_value()
    if not x_cron_secret or not hmac.compare_digest(x_cron_secret, expected):
        raise HTTPException(status_code=403, detail="invalid cron secret")
    return {"status": "ok"}


@app.get("/cron/status")
def cron_status(
    x_cron_secret: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> dict[str, bool]:
    expected = settings.cron_secret.get_secret_value()
    if not x_cron_secret or not hmac.compare_digest(x_cron_secret, expected):
        raise HTTPException(status_code=403, detail="invalid cron secret")
    return deployment_status(settings, engine, SessionLocal)
