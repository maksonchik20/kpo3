import os
import sqlite3
from pathlib import Path
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import Depends, FastAPI, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import StringConstraints

from gateway.models import AssignmentReports, Report, SubmissionReport
from gateway.repository import SubmissionRepository

MAX_FILE_SIZE = 5 * 1024 * 1024
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


def get_client():
    with httpx.Client(timeout=10) as client:
        yield client


def call_service(client: httpx.Client, service: str, method: str, url: str, **kwargs):
    try:
        response = client.request(method, url, **kwargs)
        response.raise_for_status()
        return response
    except httpx.TimeoutException as error:
        raise HTTPException(504, f'{service} не ответил вовремя') from error
    except httpx.RequestError as error:
        raise HTTPException(503, f'{service} недоступен') from error
    except httpx.HTTPStatusError as error:
        status = error.response.status_code
        if status in (404, 413):
            raise HTTPException(status, f'{service}: ресурс не найден' if status == 404
                                else f'{service}: файл слишком большой') from error
        raise HTTPException(502, f'{service} вернул ошибку HTTP {status}') from error


def create_app(data_dir: Path | None = None, store_url: str | None = None,
               analyze_url: str | None = None) -> FastAPI:
    data_dir = Path(data_dir or os.getenv('DATA_DIR', 'data/gateway'))
    store_url = store_url or os.getenv('STORE_URL', 'http://localhost:8001')
    analyze_url = analyze_url or os.getenv('ANALYZE_URL', 'http://localhost:8002')
    repository = SubmissionRepository(data_dir / 'submissions.db')
    repository.initialize()
    directory = Path(__file__).parent
    templates = Jinja2Templates(directory=directory / 'templates')

    app = FastAPI(title='ВышBuild — Gateway')
    app.mount('/static', StaticFiles(directory=directory / 'static'), name='static')

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, error: HTTPException):
        if request.url.path in ('/', '/submit') or request.url.path.startswith('/reports/'):
            message = error.detail if isinstance(error.detail, str) else error.detail['message']
            return templates.TemplateResponse(
                request=request, name='error.html', context={'message': message},
                status_code=error.status_code,
            )
        return JSONResponse({'detail': error.detail}, status_code=error.status_code)

    @app.exception_handler(sqlite3.Error)
    async def database_error(request: Request, error: sqlite3.Error):
        return await http_error(request, HTTPException(500, 'Не удалось сохранить или прочитать сдачу'))

    def submit_work(student: str, assignment_id: str, file: UploadFile, client: httpx.Client):
        content = file.file.read(MAX_FILE_SIZE + 1)
        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(413, 'Максимальный размер файла — 5 МиБ')
        submission = repository.create(student, assignment_id, file.filename or 'submission')
        try:
            fieldToArtifactValue = call_service(
                client, 'Store', 'POST', f'{store_url}/artifacts',
                files={'file': (submission.filename, content)},
            ).json()
            submission.artifact_id = UUID(fieldToArtifactValue['artifact_id'])
            repository.save(submission)
            report = Report.model_validate(call_service(
                client, 'Analyze', 'POST', f'{analyze_url}/reports',
                json={'submission_id': str(submission.id),
                      'artifact_id': str(submission.artifact_id), 'filename': submission.filename},
            ).json())
        except HTTPException as error:
            submission.status = 'error'
            submission.error = str(error.detail)
            repository.save(submission)
            raise HTTPException(error.status_code, {
                'message': error.detail, 'submission_id': str(submission.id),
            }) from error
        submission.status = 'completed'
        submission.success = report.success
        repository.save(submission)
        return SubmissionReport(**submission.model_dump(), report=report)

    def submission_report(submission_id: UUID, client: httpx.Client):
        submission = repository.get(str(submission_id))
        if submission is None:
            raise HTTPException(404, 'Сдача не найдена')
        report = None
        if submission.status == 'completed':
            report = Report.model_validate(call_service(
                client, 'Analyze', 'GET', f'{analyze_url}/reports/{submission_id}',
            ).json())
        return SubmissionReport(**submission.model_dump(), report=report)

    def assignment_reports(assignment_id: str):
        submissions = repository.for_assignment(assignment_id)
        return AssignmentReports(
            assignment_id=assignment_id, total=len(submissions),
            passed=sum(item.success is True for item in submissions),
            failed=sum(item.success is False for item in submissions),
            errors=sum(item.status == 'error' for item in submissions),
            pending=sum(item.status == 'pending' for item in submissions),
            submissions=submissions,
        )

    @app.get('/six', response_class=PlainTextResponse, description='Ручка /six возвращает seven.')
    def six():
        return 'seven'

    @app.post('/submissions', response_model=SubmissionReport, status_code=201)
    def submit(student: Annotated[Text, Form()], assignment_id: Annotated[Text, Form()],
               file: UploadFile, client: Annotated[httpx.Client, Depends(get_client)]):
        return submit_work(student, assignment_id, file, client)

    @app.get('/submissions/{submission_id}', response_model=SubmissionReport)
    def get_submission(submission_id: UUID, client: Annotated[httpx.Client, Depends(get_client)]):
        return submission_report(submission_id, client)

    @app.get('/assignments/{assignment_id}/reports', response_model=AssignmentReports)
    def get_assignment_reports(assignment_id: str):
        return assignment_reports(assignment_id)

    @app.get('/', response_class=HTMLResponse, include_in_schema=False)
    def index(request: Request, assignment_id: str = ''):
        summary = assignment_reports(assignment_id) if assignment_id else None
        return templates.TemplateResponse(request=request, name='index.html', context={
            'summary': summary, 'assignment_id': assignment_id,
        })

    @app.post('/submit', include_in_schema=False)
    def submit_form(student: Annotated[Text, Form()], assignment_id: Annotated[Text, Form()],
                    file: UploadFile, client: Annotated[httpx.Client, Depends(get_client)]):
        result = submit_work(student, assignment_id, file, client)
        return RedirectResponse(f'/reports/{result.id}', status_code=303)

    @app.get('/reports/{submission_id}', response_class=HTMLResponse, include_in_schema=False)
    def report_page(request: Request, submission_id: UUID,
                    client: Annotated[httpx.Client, Depends(get_client)]):
        result = submission_report(submission_id, client)
        return templates.TemplateResponse(request=request, name='report.html', context={'result': result})

    return app


app = create_app()
