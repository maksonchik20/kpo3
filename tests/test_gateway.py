import json
from datetime import datetime
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from gateway.main import MAX_FILE_SIZE, create_app, get_client


class Services:
    def __init__(self):
        self.requests = []
        self.failed_service = None
        self.failure = 'connection'
        self.success = True
        self.artifact_id = str(uuid4())
        self.submissionIdToReport = {}
        self.source = b'print("hello")\n'

    def __call__(self, request):
        self.requests.append(request)
        if request.url.host == self.failed_service:
            if self.failure == 'timeout':
                raise httpx.ReadTimeout('Timed out', request=request)
            if self.failure == 'http':
                return httpx.Response(500, json={'detail': 'Unavailable'})
            raise httpx.ConnectError('Connection refused', request=request)

        if request.url.host == 'store':
            return httpx.Response(201, json={
                'artifact_id': self.artifact_id, 'filename': 'main.py',
                'size': len(self.source),
            })

        if request.method == 'POST':
            fieldToRequestValue = json.loads(request.content)
            fieldToReportValue = {
                'submission_id': fieldToRequestValue['submission_id'],
                'artifact_id': fieldToRequestValue['artifact_id'],
                'success': self.success,
                'details': ['Синтаксис проверен' if self.success else 'Ошибка синтаксиса'],
            }
            self.submissionIdToReport[fieldToRequestValue['submission_id']] = fieldToReportValue
            return httpx.Response(201, json=fieldToReportValue)

        submission_id = request.url.path.rsplit('/', 1)[-1]
        return httpx.Response(200, json=self.submissionIdToReport[submission_id])


@pytest.fixture
def gateway(tmp_path):
    services = Services()
    app = create_app(tmp_path, 'http://store', 'http://analyze')
    with httpx.Client(transport=httpx.MockTransport(services)) as service_client:
        app.dependency_overrides[get_client] = lambda: service_client
        with TestClient(app) as client:
            yield client, services


def submit(client, student='Анна', assignment_id='hw3', path='/submissions'):
    return client.post(path, data={'student': student, 'assignment_id': assignment_id},
                       files={'file': ('main.py', b'print("hello")\n')}, follow_redirects=False)


def test_submission_stores_then_analyzes_and_returns_report(gateway):
    client, services = gateway
    response = submit(client)
    assert response.status_code == 201
    fieldToSubmission = response.json()
    assert UUID(fieldToSubmission['id'])
    assert fieldToSubmission['student'] == 'Анна'
    assert fieldToSubmission['assignment_id'] == 'hw3'
    assert fieldToSubmission['filename'] == 'main.py'
    assert datetime.fromisoformat(fieldToSubmission['created_at']).tzinfo is not None
    assert fieldToSubmission['status'] == 'completed'
    assert fieldToSubmission['success'] is True
    assert fieldToSubmission['error'] is None
    assert fieldToSubmission['artifact_id'] == services.artifact_id
    assert fieldToSubmission['report']['submission_id'] == fieldToSubmission['id']
    assert [(request.url.host, request.method, request.url.path) for request in services.requests] == [
        ('store', 'POST', '/artifacts'), ('analyze', 'POST', '/reports'),
    ]
    assert services.source in services.requests[0].content
    assert client.get('/submissions/' + fieldToSubmission['id']).json() == fieldToSubmission


def test_failed_check_is_a_saved_report_not_a_service_error(gateway):
    client, services = gateway
    services.success = False
    response = submit(client)
    assert response.status_code == 201
    fieldToSubmission = response.json()
    assert fieldToSubmission['status'] == 'completed'
    assert fieldToSubmission['success'] is False
    assert fieldToSubmission['report']['details'] == ['Ошибка синтаксиса']


def test_summary_counts_results_and_filters_assignment(gateway):
    client, services = gateway
    submit(client)
    submit(client, assignment_id='another')
    services.success = False
    submit(client)
    services.failed_service = 'analyze'
    submit(client)
    fieldToSummary = client.get('/assignments/hw3/reports').json()
    assert {key: fieldToSummary[key] for key in ('total', 'passed', 'failed', 'errors', 'pending')} == {
        'total': 3, 'passed': 1, 'failed': 1, 'errors': 1, 'pending': 0,
    }
    assert [item['success'] for item in fieldToSummary['submissions']] == [True, False, None]
    assert all(item['assignment_id'] == 'hw3' for item in fieldToSummary['submissions'])
    assert client.get('/assignments/missing/reports').json()['total'] == 0


def test_missing_submission_is_404(gateway):
    client, services = gateway
    assert client.get(f'/submissions/{uuid4()}').status_code == 404
    assert services.requests == []


@pytest.mark.parametrize('field', ['student', 'assignment_id'])
@pytest.mark.parametrize('value', ['', '   '])
def test_blank_metadata_is_rejected(gateway, field, value):
    client, services = gateway
    fieldToValue = {'student': 'Анна', 'assignment_id': 'hw3'}
    fieldToValue[field] = value
    response = client.post('/submissions', data=fieldToValue,
                           files={'file': ('main.py', b'pass')})
    assert response.status_code == 422
    assert services.requests == []


def test_metadata_is_trimmed(gateway):
    client, _ = gateway
    fieldToSubmission = submit(client, student=' Анна ', assignment_id=' hw3 ').json()
    assert fieldToSubmission['student'] == 'Анна'
    assert fieldToSubmission['assignment_id'] == 'hw3'


def test_oversized_file_does_not_call_services(gateway):
    client, services = gateway
    response = client.post('/submissions', data={'student': 'Анна', 'assignment_id': 'hw3'},
                           files={'file': ('main.py', b'x' * (MAX_FILE_SIZE + 1))})
    assert response.status_code == 413
    assert services.requests == []


@pytest.mark.parametrize('service', ['store', 'analyze'])
@pytest.mark.parametrize(('failure', 'status'), [
    ('connection', 503), ('timeout', 504), ('http', 502),
])
def test_unavailable_service_returns_error_and_preserves_submission(gateway, service, failure, status):
    client, services = gateway
    services.failed_service = service
    services.failure = failure
    response = submit(client)
    assert response.status_code == status
    fieldToDetail = response.json()['detail']
    assert service.capitalize() in fieldToDetail['message']
    submission_id = fieldToDetail['submission_id']
    fieldToSubmission = client.get(f'/submissions/{submission_id}').json()
    assert fieldToSubmission['status'] == 'error'
    assert fieldToSubmission['success'] is None
    assert fieldToSubmission['report'] is None
    if service == 'store':
        assert all(request.url.host == 'store' for request in services.requests)
        assert fieldToSubmission['artifact_id'] is None
    else:
        assert fieldToSubmission['artifact_id'] == services.artifact_id


def test_submission_survives_app_restart(tmp_path):
    services = Services()
    with httpx.Client(transport=httpx.MockTransport(services)) as service_client:
        first_app = create_app(tmp_path, 'http://store', 'http://analyze')
        first_app.dependency_overrides[get_client] = lambda: service_client
        with TestClient(first_app) as client:
            fieldToSubmission = submit(client).json()
        second_app = create_app(tmp_path, 'http://store', 'http://analyze')
        second_app.dependency_overrides[get_client] = lambda: service_client
        with TestClient(second_app) as client:
            assert client.get('/submissions/' + fieldToSubmission['id']).json() == fieldToSubmission


def test_swagger_describes_all_public_api(gateway):
    client, _ = gateway
    assert client.get('/docs').status_code == 200
    pathToOperations = client.get('/openapi.json').json()['paths']
    assert client.get('/six').text == 'seven'
    assert pathToOperations['/six']['get']['description'] == 'Ручка /six возвращает seven.'
    assert 'post' in pathToOperations['/submissions']
    assert 'get' in pathToOperations['/submissions/{submission_id}']
    assert 'get' in pathToOperations['/assignments/{assignment_id}/reports']
    assert 'multipart/form-data' in pathToOperations['/submissions']['post']['requestBody']['content']


def test_html_form_redirects_to_report_and_escapes_input(gateway):
    client, _ = gateway
    assert client.get('/').status_code == 200
    response = submit(client, student='<script>alert(1)</script>', path='/submit')
    assert response.status_code == 303
    assert response.headers['location'].startswith('/reports/')
    report = client.get(response.headers['location'])
    assert report.status_code == 200
    assert 'Синтаксис проверен' in report.text
    assert '<script>alert(1)</script>' not in report.text
    assert '&lt;script&gt;' in report.text
    assert client.get('/?assignment_id=hw3').status_code == 200


def test_html_service_error_is_readable(gateway):
    client, services = gateway
    services.failed_service = 'store'
    response = submit(client, path='/submit')
    assert response.status_code == 503
    assert 'text/html' in response.headers['content-type']
    assert 'Store недоступен' in response.text
