import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from gateway.models import Submission


class SubmissionRepository:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connection(self):
        with closing(sqlite3.connect(self.path)) as connection:
            connection.row_factory = sqlite3.Row
            with connection:
                yield connection

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as connection:
            connection.execute('''
                CREATE TABLE IF NOT EXISTS submissions (
                    id TEXT PRIMARY KEY, student TEXT NOT NULL,
                    assignment_id TEXT NOT NULL, filename TEXT NOT NULL,
                    created_at TEXT NOT NULL, artifact_id TEXT,
                    status TEXT NOT NULL, success INTEGER, error TEXT
                )
            ''')

    def create(self, student: str, assignment_id: str, filename: str) -> Submission:
        submission = Submission(
            id=uuid4(), student=student, assignment_id=assignment_id,
            filename=filename, created_at=datetime.now(timezone.utc),
        )
        with self.connection() as connection:
            connection.execute(
                'INSERT INTO submissions VALUES (:id, :student, :assignment_id, '
                ':filename, :created_at, :artifact_id, :status, :success, :error)',
                submission.model_dump(mode='json'),
            )
        return submission

    def save(self, submission: Submission):
        with self.connection() as connection:
            connection.execute(
                'UPDATE submissions SET artifact_id=:artifact_id, status=:status, '
                'success=:success, error=:error WHERE id=:id',
                submission.model_dump(mode='json'),
            )

    def get(self, submission_id: str) -> Submission | None:
        with self.connection() as connection:
            row = connection.execute(
                'SELECT * FROM submissions WHERE id=?', (submission_id,),
            ).fetchone()
        return Submission(**dict(row)) if row else None

    def for_assignment(self, assignment_id: str) -> list[Submission]:
        with self.connection() as connection:
            rows = connection.execute(
                'SELECT * FROM submissions WHERE assignment_id=? ORDER BY created_at',
                (assignment_id,),
            ).fetchall()
        return [Submission(**dict(row)) for row in rows]
