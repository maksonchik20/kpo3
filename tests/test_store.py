from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from store.main import MAX_FILE_SIZE, create_app


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "artifacts")) as client:
        yield client


def test_six(client):
    response = client.get("/six")
    assert response.status_code == 200
    assert response.text == "seven"


@pytest.mark.parametrize("content", [b"print('hello')\n", b"\x00\xff\x80", b""])
def test_upload_and_download(client, content):
    response = client.post("/artifacts", files={"file": ("main.py", content)})
    assert response.status_code == 201
    fieldToValue = response.json()
    UUID(fieldToValue["artifact_id"])
    assert fieldToValue["filename"] == "main.py"
    assert fieldToValue["size"] == len(content)
    response = client.get(f"/artifacts/{fieldToValue['artifact_id']}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/octet-stream"
    assert response.content == content


def test_missing_file(client):
    response = client.get(f"/artifacts/{uuid4()}")
    assert response.status_code == 404
    assert response.json()["detail"] == "Файл не найден."


def test_invalid_artifact_id(client):
    assert client.get("/artifacts/not-a-uuid").status_code == 422


def test_missing_upload(client):
    assert client.post("/artifacts").status_code == 422


def test_filename_does_not_control_storage_path(client, tmp_path):
    response = client.post("/artifacts", files={"file": ("../outside.py", b"x = 1")})
    assert response.status_code == 201
    artifact_id = response.json()["artifact_id"]
    assert sorted(p.name for p in (tmp_path / "artifacts").iterdir()) == [artifact_id]
    assert not (tmp_path / "outside.py").exists()


def test_file_survives_restart(tmp_path):
    directory = tmp_path / "artifacts"
    with TestClient(create_app(directory)) as client:
        response = client.post("/artifacts", files={"file": ("main.py", b"x = 1")})
        artifact_id = response.json()["artifact_id"]
    with TestClient(create_app(directory)) as client:
        assert client.get(f"/artifacts/{artifact_id}").content == b"x = 1"


def test_size_limit(client, tmp_path):
    response = client.post("/artifacts", files={"file": ("main.py", b"x" * MAX_FILE_SIZE)})
    assert response.status_code == 201
    response = client.post("/artifacts", files={"file": ("main.py", b"x" * (MAX_FILE_SIZE + 1))})
    assert response.status_code == 413
    assert len(list((tmp_path / "artifacts").iterdir())) == 1


def test_write_error_is_explained(client, monkeypatch):
    def fail_write(path, content):
        raise OSError("disk is full")

    monkeypatch.setattr(Path, "write_bytes", fail_write)
    response = client.post("/artifacts", files={"file": ("main.py", b"x = 1")})
    assert response.status_code == 500
    assert response.json()["detail"] == "Не удалось сохранить файл."


def test_read_error_is_explained(client, monkeypatch):
    def fail_read(path):
        raise OSError("permission denied")

    monkeypatch.setattr(Path, "read_bytes", fail_read)
    response = client.get(f"/artifacts/{uuid4()}")
    assert response.status_code == 500
    assert response.json()["detail"] == "Не удалось прочитать файл."
