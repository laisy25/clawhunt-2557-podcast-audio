"""FastAPI 应用装配。"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api import router
from app.config import Settings
from app.errors import ApiError, api_error_handler
from app.storage import S3Storage


def create_app(
    settings: Settings,
    *,
    session_factory=None,
    storage: S3Storage | None = None,
) -> FastAPI:
    """构造应用。session_factory / storage 可注入，便于测试。"""
    if session_factory is None:
        from app.db import make_engine, make_session_factory

        engine = make_engine(settings.database_url)
        session_factory = make_session_factory(engine)
        app_state_engine = engine
    else:
        app_state_engine = None

    app = FastAPI(
        title="会员空间平台 · 播客音频资产",
        version="0.1.0",
        docs_url="/docs",
        openapi_url="/openapi.json",
    )
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.engine = app_state_engine
    app.state.storage = storage or S3Storage(settings)

    app.add_exception_handler(ApiError, api_error_handler)

    @app.exception_handler(RequestValidationError)
    async def _validation_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "error": {
                    "code": "invalid_request_body",
                    "message": "请求体字段缺失或类型不正确",
                    "detail": str(exc.errors())[:500],
                }
            },
        )

    app.include_router(router)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return app
