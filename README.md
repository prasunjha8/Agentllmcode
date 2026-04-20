# AgentVerify

**AgentVerify** is an LLM-powered code generation agent with automated correctness verification.

## Research Motivation: ProjCode-003

The core research question of **ProjCode-003** asks: *Can we actually trust AI-generated code?* 

While many tools treat LLM outputs as absolute truth, AgentVerify operates on the assumption that AI-generated code is inherently unreliable until it is formally and empirically verified. This project directly addresses the ProjCode-003 question by building a strict, automated verification loop around the LLM. It demonstrates a tangible, practical approach to achieving trustworthy AI code generation rather than just discussing it theoretically.

## Architecture & Feedback Loop

1. **Prompt & Generate**: Given a problem statement, AgentVerify calls the Google Gemini API to generate a raw Python solution.
2. **Empirical Verification**: The generated code is instantly executed in a subprocess sandbox against a suite of predefined test cases.
3. **Self-Correction**: If the code fails any tests or crashes, the exact error traces and failing inputs are fed directly back into the LLM as a correction prompt. This autonomous loop repeats until the code passes or hits a retry limit.
4. **Formal Verification (Z3)**: Once the empirical tests pass, the agent can optionally run the code through the **Z3 Theorem Prover** to guarantee formal mathematical properties (e.g., domain validity, structural invariants).

##  Technology Stack

- **Python**: Core logic and CLI orchestration.
- **Google GenAI (Gemini)**: The underlying LLM brain powering the code generation.
- **Subprocess / JSON**: For isolated sandbox execution of untrusted generated code.
- **Z3-Solver**: Formal verification of code properties.

##  Quickstart

1. Ensure you have the requirements installed:
   ```bash
   pip install google-genai z3-solver
   ```

2. Export your Gemini API key:
   ```bash
   export GEMINI_API_KEY="your-gemini-api-key"
   ```

3. Run the CLI with one of the built-in examples (`fibonacci`, `sort`, `palindrome`, `two_sum`):
   ```bash
   python run.py --example fibonacci
   ```

4. You can also provide custom problems and tests via JSON:
   ```bash
   python run.py --problem "Write a function..." --tests tests.json
   ```
