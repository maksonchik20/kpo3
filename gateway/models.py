from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class Report(BaseModel):
    submission_id: UUID
    artifact_id: UUID
    success: bool
    details: list[str]


class Submission(BaseModel):
    id: UUID
    student: str
    assignment_id: str
    filename: str
    created_at: datetime
    artifact_id: UUID | None = None
    status: Literal['pending', 'completed', 'error'] = 'pending'
    success: bool | None = None
    error: str | None = None


class SubmissionReport(Submission):
    report: Report | None = None


class AssignmentReports(BaseModel):
    assignment_id: str
    total: int
    passed: int
    failed: int
    errors: int
    pending: int
    submissions: list[Submission]
