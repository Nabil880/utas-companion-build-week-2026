from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class RuleEvaluationResult:
    rule_code: str
    rule_label: str
    category: str
    status: str
    allowed: bool | None
    severity: str
    short_reason: str
    detailed_reason: str
    data_used: dict[str, Any]
    policy_version_id: int | None
    source_rule_reference: str
    recommendation: str
    needs_registrar_review: bool
    evaluated_at: datetime
    target_course_code: str = ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["evaluated_at"] = self.evaluated_at.isoformat()
        return data


@dataclass
class StudentEvaluationResult:
    student_id: str
    policy_version_id: int | None
    overall_status: str
    top_issues: list[str]
    top_recommendations: list[str]
    result_count_by_status: dict[str, int]
    results: list[RuleEvaluationResult] = field(default_factory=list)
    evaluated_at: datetime | None = None
    simulation_mode: bool = False
    target_courses: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "student_id": self.student_id,
            "policy_version_id": self.policy_version_id,
            "overall_status": self.overall_status,
            "top_issues": self.top_issues,
            "top_recommendations": self.top_recommendations,
            "result_count_by_status": self.result_count_by_status,
            "results": [item.to_dict() for item in self.results],
            "evaluated_at": self.evaluated_at.isoformat() if self.evaluated_at else None,
            "simulation_mode": self.simulation_mode,
            "target_courses": self.target_courses,
        }
