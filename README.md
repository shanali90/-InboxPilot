# InboxPilot

InboxPilot is a Python backend starter focused on secure environment setup, dependency management, and health-check validation so development can begin from a clean, reproducible baseline.

## Setup steps performed

1. Verified local prerequisites with `python --version` and `git --version`.
2. Created `.gitignore` first with environment, credential, cache, venv, and log exclusions.
3. Initialized Git and set the default branch to `main`.
4. Created a virtual environment with `python -m venv .venv`.
5. Installed the required packages into `.venv` only and generated pinned dependencies in `requirements.txt`.
6. Created the initial project structure, including:
   - `app/main.py` with a FastAPI app and `/health` endpoint.
   - `tests/test_health.py` with a health endpoint test.
   - `.env.example` with documented variable placeholders.
7. Verified setup by running tests and checking that `/health` responds when running Uvicorn.
8. Confirmed ignored sensitive/runtime paths remain untracked and prepared the initial commit.
