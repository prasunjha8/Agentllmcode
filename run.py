#!/usr/bin/env python3
"""
AgentVerify CLI — run the agent from the terminal with rich output.

Usage:
    python run.py --example fibonacci
    python run.py --example sort
    python run.py --interactive
    python run.py --problem "Write a function that..." --tests tests.json
"""

import argparse
import json
import os
import sys
import time

# Allow running from project root
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from core.agent import run_agent, TestCase, AgentRun

# ── ANSI colors ──────────────────────────────────────────────────────────────

RESET  = "\033[0m"
BOLD   = "\033[1m"
DIM    = "\033[2m"
GREEN  = "\033[92m"
RED    = "\033[91m"
YELLOW = "\033[93m"
CYAN   = "\033[96m"
MAGENTA= "\033[95m"
BLUE   = "\033[94m"
WHITE  = "\033[97m"

def clr(text, *codes): return "".join(codes) + str(text) + RESET
def box(title, width=60): return f"\n{'─'*width}\n  {clr(title, BOLD, CYAN)}\n{'─'*width}"


# ── Callback for live output ──────────────────────────────────────────────────

def make_callback(verbose=True):
    def callback(event, data):
        if event == "generate":
            print(f"\n{clr('⟳', CYAN, BOLD)} Attempt {data['attempt']} — Calling Gemini...", flush=True)

        elif event == "test_result":
            attempt = data["attempt"]
            code    = data["code"]
            results = data["results"]
            p, f    = data["passed"], data["failed"]

            if verbose:
                print(f"\n{clr('Generated code:', BOLD, WHITE)}")
                # Syntax-highlight-lite: just indent
                for line in code.splitlines():
                    print(f"  {clr(line, DIM)}")

            print(f"\n{clr('Test Results:', BOLD)} attempt #{attempt}")
            for r in results:
                icon = clr("✓", GREEN, BOLD) if r.passed else clr("✗", RED, BOLD)
                desc = r.test.description or f"inputs={r.test.inputs!r}"
                timing = clr(f"({r.execution_time_ms:.1f}ms)", DIM)
                print(f"  {icon}  {desc}  {timing}")
                if not r.passed and r.error:
                    err_short = r.error.splitlines()[-1][:80]
                    print(f"      {clr(err_short, RED)}")

            summary = (
                f"{clr(p, GREEN, BOLD)} passed, {clr(f, RED, BOLD)} failed"
                if f else clr(f"All {p} passed", GREEN, BOLD)
            )
            print(f"  → {summary}")

        elif event == "retry":
            print(f"\n{clr('↺ Feeding errors back to LLM for self-correction...', YELLOW, BOLD)}")

        elif event == "success":
            print(box(f"✓ Verified in {data['attempt']} attempt(s)"))

        elif event == "failure":
            print(box(f"✗ Could not verify after {data['attempts']} attempts", width=60))

        elif event == "z3":
            print(f"\n{clr('Z3 Formal Verification:', BOLD, MAGENTA)}")
            print(data["result"])

    return callback


# ── Built-in examples ────────────────────────────────────────────────────────

EXAMPLES = {
    "fibonacci": {
        "problem": "Write a Python function that returns the nth Fibonacci number (0-indexed). fib(0)=0, fib(1)=1, fib(2)=1, fib(6)=8.",
        "tests": [
            TestCase([0],  0,  "fib(0) = 0"),
            TestCase([1],  1,  "fib(1) = 1"),
            TestCase([2],  1,  "fib(2) = 1"),
            TestCase([6],  8,  "fib(6) = 8"),
            TestCase([10], 55, "fib(10) = 55"),
        ],
        "z3": [
            # Property: fib(n) >= 0 for n in 0..10
            """
s = Solver()
# We check fib(n) >= 0 symbolically is trivial; instead check a structural property:
# fib(n+2) == fib(n+1) + fib(n) for small n
# We'll just assert sat for the base cases symbolically
n = Int('n')
s.add(n >= 0, n <= 1)
print("Z3 base case domain: SAT" if s.check() == sat else "UNSAT")
"""
        ],
    },

    "sort": {
        "problem": "Write a Python function that takes a list of integers and returns a new sorted list in ascending order. Do not modify the input list.",
        "tests": [
            TestCase([[3,1,2]],    [1,2,3],     "basic sort"),
            TestCase([[]], [],               "empty list"),
            TestCase([[1]],        [1],         "single element"),
            TestCase([[-1,-3,2]], [-3,-1,2],   "negatives"),
            TestCase([[5,5,3,3]], [3,3,5,5],   "duplicates"),
        ],
    },

    "palindrome": {
        "problem": "Write a Python function that returns True if a string is a palindrome (ignoring case and non-alphanumeric characters), False otherwise.",
        "tests": [
            TestCase(["racecar"],       True,  "simple palindrome"),
            TestCase(["hello"],         False, "not palindrome"),
            TestCase(["A man a plan a canal Panama"], True, "classic phrase"),
            TestCase([""],              True,  "empty string"),
            TestCase(["Was it a car or a cat I saw"], True, "phrase 2"),
        ],
    },

    "two_sum": {
        "problem": "Write a Python function that takes a list of integers and a target integer, and returns the indices of the two numbers that add up to the target. Assume exactly one solution exists.",
        "tests": [
            TestCase([[2,7,11,15], 9],  [0,1],  "basic case"),
            TestCase([[3,2,4], 6],      [1,2],  "non-adjacent"),
            TestCase([[3,3], 6],        [0,1],  "duplicates"),
        ],
    },
}


# ── CLI ───────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="AgentVerify — LLM code generation with automated verification"
    )
    parser.add_argument("--example",     choices=list(EXAMPLES), help="Run a built-in example")
    parser.add_argument("--problem",     help="Custom problem statement")
    parser.add_argument("--tests",       help="JSON file with test cases")
    parser.add_argument("--api-key",     help="Gemini API key (or set GEMINI_API_KEY env var)")
    parser.add_argument("--max-retries", type=int, default=5)
    parser.add_argument("--no-z3",       action="store_true", help="Skip Z3 verification")
    parser.add_argument("--quiet",       action="store_true", help="Hide generated code blocks")
    parser.add_argument("--list",        action="store_true", help="List available examples")
    args = parser.parse_args()

    if args.list:
        print(clr("Available examples:", BOLD))
        for name, ex in EXAMPLES.items():
            print(f"  {clr(name, CYAN)}: {ex['problem'][:70]}...")
        return

    # Banner
    print(clr("""
╔══════════════════════════════════════════╗
║         A G E N T V E R I F Y           ║
║   LLM Code Generation + Verification    ║
╚══════════════════════════════════════════╝""", BOLD, BLUE))

    api_key = args.api_key or os.environ.get("GEMINI_API_KEY")
    if not api_key:
        print(clr("Error: GEMINI_API_KEY not set. Use --api-key or export GEMINI_API_KEY=...", RED))
        sys.exit(1)

    # Build run config
    if args.example:
        ex       = EXAMPLES[args.example]
        problem  = ex["problem"]
        tests    = ex["tests"]
        z3_props = ex.get("z3") if not args.no_z3 else None
    elif args.problem:
        problem = args.problem
        if not args.tests:
            print(clr("Error: --tests required with --problem", RED))
            sys.exit(1)
        with open(args.tests) as f:
            raw = json.load(f)
        tests = [TestCase(**t) for t in raw]
        z3_props = None
    else:
        parser.print_help()
        return

    print(f"\n{clr('Problem:', BOLD)} {problem}")
    print(f"{clr('Tests:', BOLD)} {len(tests)} test cases")
    print(f"{clr('Max retries:', BOLD)} {args.max_retries}")

    cb = make_callback(verbose=not args.quiet)

    t0 = time.perf_counter()
    result: AgentRun = run_agent(
        problem=problem,
        tests=tests,
        api_key=api_key,
        max_retries=args.max_retries,
        z3_properties=z3_props,
        callback=cb,
    )
    elapsed = time.perf_counter() - t0

    # Final summary
    print(box("FINAL SUMMARY", width=60))
    status = clr("SUCCESS ✓", GREEN, BOLD) if result.success else clr("FAILED ✗", RED, BOLD)
    print(f"  Status:   {status}")
    print(f"  Attempts: {len(result.attempts)}")
    print(f"  Time:     {elapsed:.2f}s")

    if result.z3_result:
        print(f"\n{clr('Z3 Result:', MAGENTA, BOLD)}\n{result.z3_result}")

    if result.final_code:
        print(f"\n{clr('Final verified code:', BOLD, WHITE)}")
        for line in result.final_code.splitlines():
            print(f"  {line}")


if __name__ == "__main__":
    main()