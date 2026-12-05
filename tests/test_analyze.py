from contextlib import contextmanager
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from analyze.main import create_app, get_client


@contextmanager
def analysis_client(data_dir, handler):
    app = create_app(data_dir, "http://store")
    with httpx.Client(transport=httpx.MockTransport(handler)) as store:
        app.dependency_overrides[get_client] = lambda: store
        with TestClient(app) as client:
            yield client


def test_report_is_saved_and_survives_restart(tmp_path):
    submission_id, artifact_id = str(uuid4()), str(uuid4())
    requests = []

    def store(request):
        requests.append(str(request.url))
        return httpx.Response(200, content=b"print(1)")

    with analysis_client(tmp_path, store) as client:
        assert client.get("/six").text == "seven"
        response = client.post("/reports", json={
            "submission_id": submission_id, "artifact_id": artifact_id, "filename": "main.py",
        })
        assert response.status_code == 201
        fieldToValue = response.json()
        assert fieldToValue["success"] is True
        assert fieldToValue["submission_id"] == submission_id
        assert fieldToValue["artifact_id"] == artifact_id
        assert fieldToValue["details"]
        assert requests == [f"http://store/artifacts/{artifact_id}"]

    with TestClient(create_app(tmp_path)) as restarted:
        assert restarted.get(f"/reports/{submission_id}").json() == fieldToValue


def test_failed_check_is_also_saved(tmp_path):
    submission_id = str(uuid4())
    with analysis_client(tmp_path, lambda request: httpx.Response(200, content=b"def wrong(:")) as client:
        response = client.post("/reports", json={
            "submission_id": submission_id, "artifact_id": str(uuid4()), "filename": "main.py",
        })
        assert response.status_code == 201
        assert response.json()["success"] is False
        assert client.get(f"/reports/{submission_id}").json() == response.json()


def test_missing_report_and_invalid_id(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        assert client.get(f"/reports/{uuid4()}").status_code == 404
        assert client.get("/reports/not-a-uuid").status_code == 422


def test_duplicate_report_preserves_original(tmp_path):
    fieldToValue = {"submission_id": str(uuid4()), "artifact_id": str(uuid4()), "filename": "main.py"}
    with analysis_client(tmp_path, lambda request: httpx.Response(200, content=b"print(1)")) as client:
        original = client.post("/reports", json=fieldToValue).json()
        assert client.post("/reports", json=fieldToValue).status_code == 409
        assert client.get(f"/reports/{fieldToValue['submission_id']}").json() == original


@pytest.mark.parametrize("upstream_status, expected_status", [(404, 404), (500, 502), (422, 502)])
def test_store_http_error_does_not_create_report(tmp_path, upstream_status, expected_status):
    submission_id = str(uuid4())
    with analysis_client(tmp_path, lambda request: httpx.Response(upstream_status)) as client:
        response = client.post("/reports", json={
            "submission_id": submission_id, "artifact_id": str(uuid4()), "filename": "main.py",
        })
        assert response.status_code == expected_status
        assert "Store" in response.json()["detail"]
        assert client.get(f"/reports/{submission_id}").status_code == 404


@pytest.mark.parametrize("error_type, expected_status", [(httpx.ConnectError, 503), (httpx.ReadTimeout, 504)])
def test_store_connection_error(tmp_path, error_type, expected_status):
    def store(request):
        raise error_type("test", request=request)

    with analysis_client(tmp_path, store) as client:
        response = client.post("/reports", json={
            "submission_id": str(uuid4()), "artifact_id": str(uuid4()), "filename": "main.py",
        })
        assert response.status_code == expected_status
        assert "Store" in response.json()["detail"]


def test_api_is_described_in_openapi(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        assert client.get("/docs").status_code == 200
        pathToOperations = client.get("/openapi.json").json()["paths"]
        assert pathToOperations["/six"]["get"]["description"] == "Ручка /six возвращает seven."
        assert "post" in pathToOperations["/reports"]
        assert "get" in pathToOperations["/reports/{submission_id}"]
