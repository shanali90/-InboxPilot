import json
import logging
import hmac
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI, Request
from fastapi import Depends, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.config import Settings, get_settings
from app.db import SessionLocal, connect_with_retry, engine, ensure_schema
from app.diagnostics import deployment_status, recent_events, requests_received
from app.whatsapp.webhook import router as whatsapp_router
from app.whatsapp.client import WhatsAppClient, WhatsAppSendError
from app.poll import router as poll_router

app = FastAPI(debug=False)
settings_for_middleware = get_settings()
cors_origins = [
    origin
    for origin in settings_for_middleware.cors_allowed_origins.split(",")
    if origin
]
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=()"
    )
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    )
    return response


app.include_router(whatsapp_router)
app.include_router(poll_router)
logger = logging.getLogger(__name__)
APP_STARTED_AT: datetime | None = None
_SELFTEST_LAST_AT: datetime | None = None


@app.on_event("startup")
def startup() -> None:
    global APP_STARTED_AT
    APP_STARTED_AT = datetime.now(timezone.utc)
    settings = get_settings()
    if not settings.dry_run and not settings.allow_real_send:
        raise RuntimeError("Refusing to start with DRY_RUN=false unless ALLOW_REAL_SEND=true")
    try:
        connect_with_retry()
        ensure_schema()
    except Exception as error:
        logger.error("startup_check_failed exception_class=%s", type(error).__name__)
    logger.info(
        "startup_status %s",
        json.dumps(
            deployment_status(
                settings,
                engine,
                SessionLocal,
                app_started_at=APP_STARTED_AT,
            ),
            sort_keys=True,
        ),
    )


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
) -> dict[str, object]:
    expected = settings.cron_secret.get_secret_value()
    if not x_cron_secret or not hmac.compare_digest(x_cron_secret, expected):
        raise HTTPException(status_code=403, detail="invalid cron secret")
    result: dict[str, object] = deployment_status(
        settings,
        engine,
        SessionLocal,
        app_started_at=APP_STARTED_AT,
    )
    try:
        with SessionLocal() as db:
            result["recent_events"] = recent_events(db)
    except Exception:
        result["recent_events"] = []
    result["current_utc"] = datetime.now(timezone.utc).isoformat()
    result["requests_received"] = requests_received()
    return result


@app.post("/cron/selftest/whatsapp")
async def whatsapp_selftest(
    x_cron_secret: str | None = Header(default=None),
    settings: Settings = Depends(get_settings),
) -> dict[str, object]:
    global _SELFTEST_LAST_AT
    expected = settings.cron_secret.get_secret_value()
    if not x_cron_secret or not hmac.compare_digest(x_cron_secret, expected):
        raise HTTPException(status_code=403, detail="invalid cron secret")
    now = datetime.now(timezone.utc)
    if _SELFTEST_LAST_AT and now - _SELFTEST_LAST_AT < timedelta(minutes=2):
        raise HTTPException(status_code=429, detail="self-test rate limited")
    _SELFTEST_LAST_AT = now
    client = WhatsAppClient(settings)
    try:
        response = await client.send_text(
            settings.owner_whatsapp_number, "InboxPilot self-test OK"
        )
        result = {
            "attempted_mode": "text",
            "http_status": 200,
            "meta_error_code": None,
            "ok": True,
        }
    except WhatsAppSendError as error:
        if str(error.error_code) != "131047":
            result = {
                "attempted_mode": "text",
                "http_status": error.status_code,
                "meta_error_code": error.error_code,
                "ok": False,
            }
        else:
            template_name = (settings.whatsapp_template_name or "").strip() or "hello_world"
            template_lang = (settings.whatsapp_template_lang or "").strip() or "en_US"
            try:
                await client.send_template(
                    settings.owner_whatsapp_number,
                    name=template_name,
                    language=template_lang,
                )
                result = {
                    "attempted_mode": "template",
                    "http_status": 200,
                    "meta_error_code": None,
                    "ok": True,
                }
            except WhatsAppSendError as template_error:
                result = {
                    "attempted_mode": "template",
                    "http_status": template_error.status_code,
                    "meta_error_code": template_error.error_code,
                    "ok": False,
                }
            except Exception:
                logger.warning("selftest_send_failed exception_class=send_error")
                result = {
                    "attempted_mode": "template",
                    "http_status": None,
                    "meta_error_code": None,
                    "ok": False,
                }
    except Exception:
        logger.warning("selftest_send_failed exception_class=send_error")
        result = {
            "attempted_mode": "text",
            "http_status": None,
            "meta_error_code": None,
            "ok": False,
        }
    from app.diagnostics import record_recent_event

    try:
        with SessionLocal() as db:
            record_recent_event(
                "selftest",
                "selftest_reply_sent" if result["ok"] else "selftest_reply_failed",
                db=db,
                status_code=result["http_status"]
                if isinstance(result["http_status"], int)
                else None,
                meta_error_code=result["meta_error_code"]
                if isinstance(result["meta_error_code"], int)
                else None,
            )
            db.commit()
    except Exception:
        logger.warning("selftest_event_store_failed exception_class=database_error")
    return result
