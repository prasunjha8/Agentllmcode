"""
AgentVerify — LLM-powered code generation with automated correctness verification.

Flow:
  Problem statement
      ↓
  LLM generates code
      ↓
  Sandbox execution + test cases
      ↓  (if fail)
  Error feedback → LLM self-correction
      ↓  (loop up to max_retries)
  Optional: Z3 formal property verification
      ↓
  Final verified output
"""

import subprocess
import sys
import textwrap
import time
import json
import re
import os
import tempfile
from dataclasses import dataclass, field
from typing import Optional
from google import genai


# ── Config ───────────────────────────────────────────────────────────────────

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
DEFAULT_MODEL   = "gemini-2.5-flash"
MAX_RETRIES     = 5
TIMEOUT_SECONDS = 10


# ── Data Structures ──────────────────────────────────────────────────────────

@dataclass
class TestCase:
    """A single test case with inputs and expected output."""
    inputs: list          # positional args passed to the function
    expected: object      # expected return value
    description: str = ""


@dataclass
class VerificationResult:
    """Result of running one test case."""
    test: TestCase
    passed: bool
    actual_output: object = None
    error: Optional[str] = None
    execution_time_ms: float = 0.0


@dataclass
class AgentRun:
    """Complete record of one agent run."""
    problem: str
    attempts: list = field(default_factory=list)   # list of (code, [VerificationResult])
    final_code: Optional[str] = None
    success: bool = False
    z3_result: Optional[str] = None
    total_time_s: float = 0.0


# ── LLM Interface ────────────────────────────────────────────────────────────

def _init_gemini(api_key: str):
    return genai.Client(api_key=api_key)


def _build_system_prompt() -> str:
    return textwrap.dedent("""
        You are an expert Python programmer. When given a problem statement, you:
        1. Write a clean, correct Python function that solves it.
        2. The function MUST be named `solution`.
        3. Return ONLY the raw Python code — no markdown fences, no explanation.
        4. Handle edge cases carefully.
        5. Do not include any test code or `if __name__ == "__main__"` blocks.
    """).strip()


def _build_correction_prompt(problem: str, code: str, failures: list[VerificationResult]) -> str:
    failure_details = []
    for i, r in enumerate(failures, 1):
        failure_details.append(
            f"Test {i}: inputs={r.test.inputs!r}, expected={r.test.expected!r}, "
            f"got={r.actual_output!r}, error={r.error!r}"
        )
    failures_str = "\n".join(failure_details)

    return textwrap.dedent(f"""
        Problem: {problem}

        Your previous solution was INCORRECT:
        ```python
        {code}
        ```

        Failed test cases:
        {failures_str}

        Please fix the code. Return ONLY the corrected Python function named `solution`. No markdown, no explanation.
    """).strip()


def generate_code(client, problem: str, previous_code: str = None, failures: list = None) -> str:
    """Call Gemini to generate or fix code."""
    if previous_code and failures:
        prompt = _build_correction_prompt(problem, previous_code, failures)
    else:
        prompt = f"{_build_system_prompt()}\n\nProblem: {problem}"

    response = client.models.generate_content(
        model=DEFAULT_MODEL,
        contents=prompt
    )
    raw = response.text.strip()

    # Strip markdown fences if the model ignores instructions
    raw = re.sub(r"^```(?:python)?\n?", "", raw)
    raw = re.sub(r"\n?```$", "", raw)
    return raw.strip()


# ── Code Execution ────────────────────────────────────────────────────────────

_RUNNER_TEMPLATE = """
import json, sys, traceback

{code}

inputs = json.loads(sys.argv[1])
try:
    result = solution(*inputs)
    print(json.dumps({{"ok": True, "result": result}}))
except Exception as e:
    print(json.dumps({{"ok": False, "error": traceback.format_exc()}}))
"""


def run_test(code: str, test: TestCase) -> VerificationResult:
    """Execute generated code against a single test case in a subprocess sandbox."""
    runner_code = _RUNNER_TEMPLATE.format(code=code)

    with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
        f.write(runner_code)
        tmp_path = f.name

    try:
        t0 = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, tmp_path, json.dumps(test.inputs)],
            capture_output=True,
            text=True,
            timeout=TIMEOUT_SECONDS,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000

        raw_out = proc.stdout.strip()
        if not raw_out:
            return VerificationResult(
                test=test,
                passed=False,
                error=proc.stderr.strip() or "No output produced",
                execution_time_ms=elapsed_ms,
            )

        data = json.loads(raw_out)
        if not data["ok"]:
            return VerificationResult(
                test=test,
                passed=False,
                error=data["error"],
                execution_time_ms=elapsed_ms,
            )

        actual = data["result"]
        passed = actual == test.expected
        return VerificationResult(
            test=test,
            passed=passed,
            actual_output=actual,
            error=None if passed else f"Expected {test.expected!r}, got {actual!r}",
            execution_time_ms=elapsed_ms,
        )

    except subprocess.TimeoutExpired:
        return VerificationResult(test=test, passed=False, error="Execution timed out")
    except json.JSONDecodeError as e:
        return VerificationResult(test=test, passed=False, error=f"JSON parse error: {e}\nOutput: {raw_out}")
    finally:
        os.unlink(tmp_path)


def run_all_tests(code: str, tests: list[TestCase]) -> list[VerificationResult]:
    return [run_test(code, t) for t in tests]


# ── Z3 Formal Verification (optional) ───────────────────────────────────────

def z3_verify(properties: list[str]) -> str:
    """
    Run Z3 SMT solver to verify formal properties.
    `properties` is a list of Python strings that set up Z3 assertions.
    Returns a human-readable verdict.
    """
    try:
        import z3  # noqa: F401
    except ImportError:
        return "Z3 not installed — skipping formal verification. Run: pip install z3-solver"

    results = []
    for prop_code in properties:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False) as f:
            f.write("from z3 import *\n")
            f.write(prop_code)
            tmp = f.name

        try:
            proc = subprocess.run(
                [sys.executable, tmp],
                capture_output=True, text=True, timeout=30
            )
            out = (proc.stdout + proc.stderr).strip()
            results.append(f"Property check:\n{prop_code}\nResult: {out}")
        except subprocess.TimeoutExpired:
            results.append(f"Property check timed out:\n{prop_code}")
        finally:
            os.unlink(tmp)

    return "\n\n".join(results)


# ── Main Agent Loop ──────────────────────────────────────────────────────────

def run_agent(
    problem: str,
    tests: list[TestCase],
    api_key: str = None,
    max_retries: int = MAX_RETRIES,
    z3_properties: list[str] = None,
    callback=None,          # optional fn(event_type, data) for streaming UI updates
) -> AgentRun:
    """
    Core agent loop.
    callback(event, data) events: 'generate', 'test_result', 'retry', 'success', 'failure', 'z3'
    """
    key = api_key or GEMINI_API_KEY
    if not key:
        raise ValueError("Gemini API key required. Set GEMINI_API_KEY env var or pass api_key=...")

    model = _init_gemini(key)
    run = AgentRun(problem=problem)
    t_start = time.perf_counter()

    code = None
    failures = []

    for attempt in range(1, max_retries + 1):
        if callback:
            callback("generate", {"attempt": attempt})

        code = generate_code(model, problem, code, failures if attempt > 1 else None)
        results = run_all_tests(code, tests)
        run.attempts.append((code, results))

        failures = [r for r in results if not r.passed]
        passed   = [r for r in results if r.passed]

        if callback:
            callback("test_result", {
                "attempt": attempt,
                "code": code,
                "results": results,
                "passed": len(passed),
                "failed": len(failures),
            })

        if not failures:
            run.success = True
            run.final_code = code
            if callback:
                callback("success", {"attempt": attempt, "code": code})
            break

        if attempt < max_retries:
            if callback:
                callback("retry", {"attempt": attempt, "failures": failures})
        else:
            if callback:
                callback("failure", {"attempts": max_retries})

    if not run.final_code:
        # Best we could do — return last attempt's code
        run.final_code = code

    # Optional Z3 formal verification
    if z3_properties and run.success:
        z3_out = z3_verify(z3_properties)
        run.z3_result = z3_out
        if callback:
            callback("z3", {"result": z3_out})

    run.total_time_s = time.perf_counter() - t_start
    return run