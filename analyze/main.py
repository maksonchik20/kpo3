import json
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel

from analyze.checker import check


class AnalysisRequest(BaseModel):
    submission_id: UUID
    artifact_id: UUID
    filename: str


class BuildReport(BaseModel):
    submission_id: UUID
    artifact_id: UUID
    success: bool
    details: list[str]


def get_client():
    with httpx.Client(timeout=10) as client:
        yield client


def create_app(data_dir: Path | None = None, store_url: str | None = None) -> FastAPI:
    data_dir = data_dir or Path(os.getenv("DATA_DIR", "data/analyze"))
    store_url = (store_url or os.getenv("STORE_URL", "http://localhost:8001")).rstrip("/")

    @contextmanager
    def database():
        with closing(sqlite3.connect(data_dir / "reports.db")) as connection:
            with connection:
                yield connection

    data_dir.mkdir(parents=True, exist_ok=True)
    with database() as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS reports (
                submission_id TEXT PRIMARY KEY,
                artifact_id TEXT NOT NULL,
                success INTEGER NOT NULL,
                details TEXT NOT NULL
            )
        """)

    app = FastAPI(title="ВышBuild — Analyze")

    @app.exception_handler(sqlite3.Error)
    async def database_error(request, error):
        return JSONResponse(status_code=500, content={"detail": "Не удалось сохранить или прочитать отчёт."})

    @app.get("/six", response_class=PlainTextResponse, description="Ручка /six возвращает seven.")
    def six():
        return "seven"

    @app.post("/reports", response_model=BuildReport, status_code=201)
    def create_report(request: AnalysisRequest, client: httpx.Client = Depends(get_client)):
        try:
            response = client.get(f"{store_url}/artifacts/{request.artifact_id}")
            response.raise_for_status()
        except httpx.TimeoutException as error:
            raise HTTPException(504, "Store не ответил вовремя.") from error
        except httpx.RequestError as error:
            raise HTTPException(503, "Store недоступен.") from error
        except httpx.HTTPStatusError as error:
            if error.response.status_code == 404:
                raise HTTPException(404, "Артефакт не найден в Store.") from error
            raise HTTPException(502, "Store вернул ошибку.") from error

        success, details = check(request.filename, response.content)
        report = BuildReport(
            submission_id=request.submission_id,
            artifact_id=request.artifact_id,
            success=success,
            details=details,
        )
        try:
            with database() as connection:
                connection.execute(
                    "INSERT INTO reports VALUES (?, ?, ?, ?)",
                    (str(report.submission_id), str(report.artifact_id), report.success, json.dumps(report.details)),
                )
        except sqlite3.IntegrityError as error:
            raise HTTPException(409, "Отчёт для этой сдачи уже существует.") from error
        return report

    @app.get("/reports/{submission_id}", response_model=BuildReport)
    def get_report(submission_id: UUID):
        with database() as connection:
            row = connection.execute(
                "SELECT submission_id, artifact_id, success, details FROM reports WHERE submission_id = ?",
                (str(submission_id),),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "Отчёт не найден.")
        return BuildReport(submission_id=row[0], artifact_id=row[1], success=bool(row[2]), details=json.loads(row[3]))

    return app


app = create_app()
