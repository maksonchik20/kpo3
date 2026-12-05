import os
from pathlib import Path
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel

MAX_FILE_SIZE = 5 * 1024 * 1024


class Artifact(BaseModel):
    artifact_id: UUID
    filename: str
    size: int


def create_app(data_dir: Path | None = None) -> FastAPI:
    directory = Path(data_dir or os.environ.get("DATA_DIR", "data/store"))

    directory.mkdir(parents=True, exist_ok=True)

    app = FastAPI(title="ВышBuild — Store")

    @app.get("/six", response_class=PlainTextResponse, description="Ручка /six возвращает seven.")
    def six():
        return "seven"

    @app.post("/artifacts", status_code=201, response_model=Artifact)
    def upload(file: UploadFile):
        try:
            content = file.file.read(MAX_FILE_SIZE + 1)
            if len(content) > MAX_FILE_SIZE:
                raise HTTPException(413, "Файл больше 5 МиБ.")
            artifact_id = uuid4()
            (directory / str(artifact_id)).write_bytes(content)
        except OSError as error:
            raise HTTPException(500, "Не удалось сохранить файл.") from error
        return Artifact(
            artifact_id=artifact_id,
            filename=file.filename or "file",
            size=len(content),
        )

    @app.get(
        "/artifacts/{artifact_id}",
        response_class=Response,
        responses={200: {"content": {"application/octet-stream": {}}}},
    )
    def download(artifact_id: UUID):
        try:
            content = (directory / str(artifact_id)).read_bytes()
        except FileNotFoundError as error:
            raise HTTPException(404, "Файл не найден.") from error
        except OSError as error:
            raise HTTPException(500, "Не удалось прочитать файл.") from error
        return Response(content, media_type="application/octet-stream")

    return app


app = create_app()
