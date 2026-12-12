"""Core data models shared across the platform."""
from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"

    @property
    def weight(self) -> int:
        return {"critical": 10, "high": 6, "medium": 3, "low": 1, "info": 0}[self.value]


class Category(str, Enum):
    BUG = "bug"
    SECURITY = "security"
    INCOMPLETE = "incomplete"
    MAINTAINABILITY = "maintainability"
    DUPLICATION = "duplication"
    STYLE = "style"
    TEST_FAILURE = "test_failure"


@dataclass
class Finding:
    rule_id: str
    title: str
    message: str
    file: str
    line: int
    severity: Severity
    category: Category
    source: str = "static"          # static | llm | heuristic | test
    end_line: int | None = None
    symbol: str | None = None       # function / class name
    snippet: str | None = None
    recommendation: str | None = None
    confidence: float = 0.9
    cwe: str | None = None

    @property
    def fingerprint(self) -> str:
        raw = f"{self.rule_id}|{self.file}|{self.symbol}|{self.line}"
        return hashlib.sha1(raw.encode()).hexdigest()[:16]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["severity"] = self.severity.value
        d["category"] = self.category.value
        d["fingerprint"] = self.fingerprint
        return d


@dataclass
class FunctionInfo:
    name: str
    qualname: str
    file: str
    module: str
    lineno: int
    end_lineno: int
    args: list[str]
    annotations: dict[str, str]
    defaults: dict[str, str]
    returns: str | None
    docstring: str | None
    is_method: bool
    class_name: str | None
    complexity: int = 1
    loc: int = 0
    max_nesting: int = 0
    source: str = ""

    @property
    def is_public(self) -> bool:
        return not self.name.startswith("_")


@dataclass
class ModuleInfo:
    path: str              # relative path
    module: str            # dotted name
    loc: int
    imports: list[str]
    internal_deps: list[str] = field(default_factory=list)
    functions: list[FunctionInfo] = field(default_factory=list)
    classes: list[str] = field(default_factory=list)
    is_test: bool = False
    parse_error: str | None = None


@dataclass
class TestCaseResult:
    nodeid: str
    file: str
    name: str
    outcome: str           # passed | failed | error | skipped
    duration: float = 0.0
    message: str | None = None
    traceback: str | None = None


@dataclass
class TestRunResult:
    run_id: str
    label: str
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    duration: float = 0.0
    timed_out: bool = False
    sandbox: str = "local"
    exit_code: int | None = None
    cases: list[TestCaseResult] = field(default_factory=list)
    coverage: dict[str, Any] = field(default_factory=dict)
    stdout_tail: str = ""

    @property
    def total(self) -> int:
        return self.passed + self.failed + self.errors + self.skipped

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["total"] = self.total
        return d


@dataclass
class FixSuggestion:
    fix_id: str
    file: str
    symbol: str | None
    description: str
    diff: str
    original: str
    patched: str
    strategy: str            # rule | mutation-search | llm
    related_findings: list[str] = field(default_factory=list)
    related_tests: list[str] = field(default_factory=list)
    before_snippet: str = ""      # exact text replaced by this fix (lets fixes be applied independently)
    after_snippet: str = ""
    imports: list[str] = field(default_factory=list)
    verified: bool | None = None
    verification: dict[str, Any] = field(default_factory=dict)
    status: str = "proposed"  # proposed | approved | applied-to-shadow | rejected

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
