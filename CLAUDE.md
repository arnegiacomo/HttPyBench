# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

HttPyBench is a CLI tool for benchmarking HTTP endpoint response times. It takes a file containing a cURL command (or reads one from the clipboard), parses it with [uncurl](https://github.com/spulec/uncurl), and replays it as `requests` calls across one or more worker threads. Results are printed as a summary table (average/median/percentile response times, success rate) and optionally appended to a JSON file.

Single-module Python project: all code lives in `httpybench.py`, with Typer for the CLI and uv for tooling. The `httpybench` command maps to `httpybench:cli` via `[project.scripts]` in `pyproject.toml`.

## Commands

```bash
uv run pytest                                       # run all tests (creates .venv automatically)
uv run pytest tests/test_httpybench.py::test_name   # run a single test
uv run httpybench example_curl.txt                  # run the tool locally
```

## Architecture

Everything happens in `httpybench.py`. `main()` reads the cURL command from the file argument or the clipboard, parses it into a request context, then `run_threads()` spawns worker threads. Each `benchmark_worker()` fires the request N times and pushes its stats onto the module-level `RESULT_QUEUE`. When all threads finish, `print_results()` aggregates and tabulates, and `save_results()` appends to the JSON savefile if one was given.

`RESULT_QUEUE` is module-level shared state - tests clear it with an autouse fixture and mock `httpybench.r.request` instead of hitting the network, except the end-to-end test which spins up a local `HTTPServer`.

## Workflow

- Commit straight to `main` with conventional commits: `type: description` (e.g. `fix: add timeout option`); no issue refs
- CI (GitHub Actions) runs pytest on every push to `main` and on PRs
- After changing the code, refresh the globally installed tool with `uv tool install . --reinstall` so the `httpybench` command picks up the changes
