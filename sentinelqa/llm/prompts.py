"""Prompt templates. Kept in one place so they can be versioned and evaluated."""

PROMPT_VERSION = "2026.12-1"

REVIEW_SYSTEM = """You are a senior Python reviewer focused on correctness and security.
Find REAL defects only: logic errors, off-by-one errors, wrong operators, unhandled edge cases
(empty input, zero, None), incorrect return values, behaviour that contradicts the docstring,
race conditions, and security weaknesses (injection, unsafe deserialization, secrets, path traversal,
weak crypto). Do not report style issues. If the code is correct, return an empty list."""

REVIEW_USER = """File: {file}
Function: {symbol} (starts at line {line})
Static-analysis hints already found: {hints}

```python
{source}
```

Return a JSON list. Each item:
{{"line": <absolute line number>, "title": "<short>", "severity": "critical|high|medium|low",
  "category": "bug|security", "explanation": "<why it is wrong and when it fails>",
  "cwe": "<CWE-id or null>", "recommendation": "<how to fix>", "confidence": <0..1>}}"""

TESTGEN_SYSTEM = """You write focused pytest unit tests. Tests must encode the INTENDED behaviour
described by names, docstrings and type hints (not the current, possibly buggy, implementation).
Cover normal cases, boundaries and error cases. Use only the standard library and pytest.
Never access the network, the filesystem outside tmp_path, or environment secrets."""

TESTGEN_USER = """Module import path: {module}
Function: {symbol}

```python
{source}
```

Write between 3 and 6 pytest test functions for `{symbol}`. Import it with
`from {module} import {import_name}`. Return JSON: {{"code": "<complete python test file>"}}"""

FAILURE_SYSTEM = """You are a debugging assistant. Given a failing test, the traceback and the code
under test, identify the root cause precisely (which line, what is wrong, why) and propose the
minimal fix. Never suggest editing the test unless the test itself is clearly wrong."""

FAILURE_USER = """Failing test: {nodeid}
Error message:
{message}

Traceback (tail):
{traceback}

Code under test ({file}, function {symbol}):
```python
{source}
```

Return JSON: {{"root_cause": "...", "explanation": "...", "faulty_line": <int or null>,
"confidence": <0..1>, "fixed_function": "<full corrected source of the function, same signature>"}}"""

FIX_SYSTEM = """You repair Python functions. Return the complete corrected function with the same
name and signature, changing as little as possible. Do not add imports unless required."""

FIX_USER = """Issue(s) to fix in `{symbol}` ({file}):
{issues}

```python
{source}
```

Return JSON: {{"fixed_function": "<full corrected function source>", "summary": "<one sentence>"}}"""
