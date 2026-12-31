<div align="center">
  <h1>OSIPTEL Scraper</h1>
  <p>A resumable, operator-supervised command-line client for OSIPTEL public lookups.</p>
  <p>
    <img src="https://img.shields.io/badge/Python-3.11--3.13-3776AB?logo=python&amp;logoColor=white" alt="Python 3.11 to 3.13">
    <img src="https://img.shields.io/badge/Playwright-Chromium-2EAD33?logo=playwright&amp;logoColor=white" alt="Playwright with Chromium">
    <img src="https://img.shields.io/badge/SQLite-persistence-003B57?logo=sqlite&amp;logoColor=white" alt="SQLite persistence">
    <img src="https://img.shields.io/badge/pytest-tests-0A9EDC?logo=pytest&amp;logoColor=white" alt="pytest">
    <img src="https://img.shields.io/badge/Ruff-lint_and_format-D7FF64?logo=ruff&amp;logoColor=black" alt="Ruff lint and format">
    <img src="https://img.shields.io/badge/mypy-strict_typing-2A6DB2" alt="mypy strict typing">
  </p>
  <p>
    <a href="#features">Features</a> ·
    <a href="#screenshots">Screenshots</a> ·
    <a href="#quick-start">Quick start</a> ·
    <a href="#architecture">Architecture</a> ·
    <a href="#development">Development</a> ·
    <a href="#documentation">Documentation</a>
  </p>
  <p><a href="docs/SHOWCASE.md">Visual showcase</a> · <a href="SECURITY.md">Security</a> · <a href="LICENSE">MIT License</a></p>
</div>

The application validates CSV input, drives Chromium through Playwright, checks result completeness, and stores completed documents in a local SQLite database.

> [!WARNING]
> This project has **not** been validated against the live OSIPTEL service. Its browser and pagination behavior have only been exercised with simulated responses. Confirm that automated use is permitted before using it, and manually compare a small authorized run before relying on its output.

> [!NOTE]
> The previous Git history contained malicious code. If you have a checkout made before the history replacement, read [SECURITY.md](SECURITY.md) before opening or running it.

## Features

| Area | What it provides |
| --- | --- |
| Input | UTF-8 CSV validation, duplicate removal, explicit invalid-row handling, and bounded file and dataset sizes. |
| Browser | Playwright-controlled Chromium; the operator handles any CAPTCHA. No CAPTCHA solving, proxy rotation, or challenge disguise. |
| Collection | Pagination checks, confirmed-empty handling, configurable pacing, bounded concurrency, retries, and a safety limit. |
| Persistence | Transactional SQLite state, resumable work, process locking, and reproducible CSV exports. |
| Operations | Non-interactive CLI, structured exit codes, masked logs, run summaries, and an estimated traffic budget. |

The input file is never modified. The program does not upload output; local sync software may still copy it elsewhere.

## Screenshots

The screenshots show the CLI in PowerShell. Help, status, and export screens display actual command output. The simulated run uses the real CLI orchestration with the test `FakeClient`; all identifiers, responses, and results are synthetic. No request was sent to OSIPTEL.

### Command overview

![OSIPTEL Scraper CLI command overview in PowerShell](https://github.com/user-attachments/assets/1e02327b-4e6d-4eaf-83ee-08be87ab64c0)

### Simulated run

![Simulated OSIPTEL Scraper CLI run with synthetic responses](https://github.com/user-attachments/assets/b5648b40-6a51-4dd4-894f-59c6f65e4175)

### Status and export

![OSIPTEL Scraper status and CSV export commands in PowerShell](https://github.com/user-attachments/assets/3cbc2c4f-6391-4274-9a5c-4670eda7a84b)

<details>
  <summary>Show the full run command options</summary>

  ![Full OSIPTEL Scraper run command help in PowerShell](https://github.com/user-attachments/assets/33844edf-46ee-46ca-b791-46e77d9542f7)
</details>

See the [visual showcase](docs/SHOWCASE.md) for additional captions and verification details. Screenshots are hosted as GitHub Attachments rather than committed to the repository, following the approach used in the [Rubik's Cube visual showcase](https://github.com/HarryLexvb/rubiks-cube-opengl/blob/main/docs/SHOWCASE.md).

## Interface

OSIPTEL Scraper has a **command-line interface (CLI)**. It does not include a desktop GUI, web dashboard, or graphical results viewer. Commands, progress, status, and export paths are shown in the terminal.

For a run, the tool launches a visible Chromium window by default so the operator can interact with the OSIPTEL page and handle a challenge if one appears. Chromium is the browser used by the scraper, not a separate application interface. `--headless` hides that window; an unanswered challenge stops the run.

## Quick start

### Requirements

- Windows 10 or later is the supported operator environment.
- Python 3.11, 3.12, or 3.13.
- Internet access for installing Python packages and Playwright Chromium.
- PowerShell for the commands below.

The CI workflow is configured for Windows and Ubuntu with Python 3.11-3.13. Linux has not been manually validated as an operator environment.

### 1. Install dependencies

From the repository directory, create an isolated environment, install the pinned runtime dependencies, and install Chromium:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
```

Use `py -3.11` or `py -3.13` if that is the Python version you have installed. The repository does not require a separate project installer. For development, see [Development](#development).

### 2. Prepare input

Create a UTF-8 CSV such as `rucs\input.csv`:

```csv
RUC
20123456789
```

### 3. Run a query

```powershell
.\.venv\Scripts\python.exe -m osiptel run .\rucs\input.csv
```

The default output directory is `osiptel_output/<input-name>-<dataset-id>`. To choose a directory explicitly:

```powershell
.\.venv\Scripts\python.exe -m osiptel run .\rucs\input.csv --output C:\data\osiptel-run
```

If a CAPTCHA appears, solve it in the browser window. If the service refuses or blocks a query, the run stops and records the outcome. Do not repeatedly retry a blocked request.

### 4. Inspect and export results

The following examples use the explicit output directory from step 3. If you used the default directory, substitute its actual path.

```powershell
.\.venv\Scripts\python.exe -m osiptel status C:\data\osiptel-run
.\.venv\Scripts\python.exe -m osiptel export C:\data\osiptel-run
```

### 5. Resume an existing run

Repeating `run` with the same input and output directory resumes eligible work. Successful and confirmed-empty documents are retained; the default resume policy retries pending, failed, and incomplete documents.

## Input and output

### Input contract

- File extension: `.csv` (Excel workbooks are not accepted).
- Encoding: UTF-8, with or without a byte-order mark.
- Delimiter: comma, semicolon, or tab.
- Header: exactly one column named `RUC` (case-insensitive; surrounding spaces are ignored).
- Values: exactly 11 digits. Duplicate valid values are queried once.
- Limits: 10 MiB and 200,000 unique valid RUCs.
- Invalid rows fail the input by default. `--skip-invalid` skips them.

### Run directory

| File | Purpose |
| --- | --- |
| `state.db` | SQLite source of truth for input identity, query state, attempts, and lines. |
| `queries.csv` | One row per RUC with status, line count, attempts, and error code. |
| `lines.csv` | One row per phone line. A document is exported only when its full result is confirmed. |
| `summary.json` | Current session outcome and whole-run totals. |
| `run.log` | Operational messages; document identifiers and configured proxy secrets are masked. |

CSV files are UTF-8 with a BOM. When importing into a spreadsheet, set `ruc` and `numero` to **Text**. Values that could be interpreted as formulas are neutralized during export.

### Result statuses

| Status | Meaning |
| --- | --- |
| `pending` | Work remains to be processed. |
| `success` | A complete result has been confirmed. |
| `empty` | The service explicitly reported zero records. |
| `incomplete` | The full result could not be confirmed. |
| `failed` | The query failed. |

A parsing failure is not a confirmed empty result. See [Operations](docs/OPERATIONS.md) for recovery details.

## Command reference

Run `python -m osiptel run --help` for the exact options supported by the installed revision.

| Option | Default | Description |
| --- | --- | --- |
| `--output`, `-o` | `osiptel_output/<name>-<id>` | Run directory. |
| `--workers` | `1` (maximum `4`) | Concurrent browser pages. |
| `--min-interval` | `10` seconds (minimum `2`) | Shared minimum delay between query starts. |
| `--timeout` | `60` seconds | Site operation timeout. |
| `--challenge-timeout` | `180` seconds | Time allowed for an operator to handle a challenge. |
| `--retries` | `2` (maximum `5`) | Additional attempts per document. |
| `--retry-delay` | `5` seconds | Initial retry delay; doubles on each retry. |
| `--budget-mb` | unset | Stop before the estimated traffic exceeds this budget. |
| `--estimated-kb-per-query` | `550` | Assumption used for the estimate; not a measurement. |
| `--resume` | `all` | `all`, `pending`, or `never`. |
| `--headless` | off | Hide the browser; an unanswered challenge stops the run. |
| `--skip-invalid` | off | Skip rows that do not contain a valid RUC. |
| `--shutdown-timeout` | `30` seconds | Grace period for active work after the first Ctrl+C. |
| `--max-consecutive-failures` | `5` | Stop after this many consecutive failed documents. |
| `--max-pages` | `1000` | Safety limit for pages per document. |
| `--ascii` | off | Export without accents or tildes (`run` and `export`). |

The traffic budget multiplies recorded attempts by the configured assumed size. It does not measure actual network traffic; browser assets, pagination, and retries can use more data.

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | All documents are done. |
| `1` | Some work remains. |
| `2` | Invalid input or options. |
| `3` | The site blocked or challenged the run. |
| `4` | Browser or storage error. |
| `130` | Interrupted. |

If CSV export fails, `summary.json` reports `csv_exported: false` when it can be written. Blocked and interrupted exit codes are preserved.

## Configuration

Non-secret settings are command-line options. An optional proxy is configured only through environment variables:

```powershell
$env:OSIPTEL_PROXY_SERVER = "http://proxy.example.invalid:8080"
$env:OSIPTEL_PROXY_USERNAME = "username"
$env:OSIPTEL_PROXY_PASSWORD = "password"
```

The proxy server URL must not include credentials. Set both username and password, or neither. See [Configuration](docs/CONFIGURATION.md) for validation and defaults. Do not put real credentials in shell history, source files, or logs.

## Architecture

### Technology stack

| Concern | Technology |
| --- | --- |
| Runtime | Python 3.11–3.13 |
| Browser automation | Playwright with Chromium |
| Durable state | SQLite |
| Data exchange | UTF-8 CSV and JSON |
| Quality checks | pytest, Ruff, and mypy |
| Dependency management | `uv` lockfile for development; hash-pinned `requirements.txt` for runtime installation |

### Data flow

```mermaid
flowchart TD
    A[CSV input] --> B[CLI and input validation]
    B --> C[Runner: pacing, retries, resume, shutdown]
    C --> D[Playwright client and Chromium]
    D --> E[OSIPTEL page]
    E --> F[Response and pagination validation]
    F -->|complete result| G[SQLite transaction]
    F -->|blocked, failed, incomplete| H[Recorded status]
    G --> I[CSV exports and summary]
    H --> I
```

The source of truth is SQLite. CSVs are derived exports and can be regenerated. Pagination is considered complete only when the announced total is consistent and every expected row has been read without duplicate pages or rows. See [Architecture](docs/ARCHITECTURE.md) for module boundaries and persistence behavior.

### Project layout

```text
osiptel/                 Application code
  cli.py                 CLI, process signals, exit codes, session summary
  config.py              Settings and proxy environment validation
  inputs.py              CSV parsing and dataset identity
  runner.py              Scheduling, retries, pacing, resume, shutdown
  client.py              Playwright browser and site interaction
  pagination.py          Response parsing and completeness checks
  storage.py             SQLite state and CSV export
  console.py             Windows console signal handling
  models.py              Data types, states, and domain errors
tests/                   Unit and browser-DOM tests with simulated pages
docs/                    Architecture, configuration, operations, known limits
examples/simulated-run/  Invented example output; no live query was made
rucs/                    Ignored location for operator-provided CSV inputs
```

## Development

Install `uv`, then use the lockfile to create the development environment:

```powershell
uv sync --locked
uv run python -m playwright install chromium
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

Tests use simulated clients and pages; they do not contact OSIPTEL or a proxy. The GitHub Actions workflow is configured for Python 3.11-3.13 on Windows and Ubuntu, plus a dependency audit. A green remote CI run has not been independently confirmed in this documentation update.

## Security, privacy, and known limits

- Automated access permission has not been confirmed. Check the service's current terms and obtain any required authorization.
- Live response format, CAPTCHA behavior, real pagination, and acceptance of automated Chromium have not been verified.
- A page change should produce an explicit failure or incomplete status; do not interpret that as a confirmed empty result.
- Results may contain personal or business data. Restrict access to the run directory and define a retention period.
- Keep output outside OneDrive or other synchronized folders when possible. Sync tools can copy sensitive data and can interfere with SQLite files.
- The earlier repository history contained malicious code. See [Security](SECURITY.md) for the incident scope and old-checkout guidance.

## Documentation

- [Visual showcase](docs/SHOWCASE.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Configuration](docs/CONFIGURATION.md)
- [Operations and recovery](docs/OPERATIONS.md)
- [Known limitations and verification status](docs/LIMITATIONS.md)
- [Simulated output](examples/README.md)
- [Security incident notes](SECURITY.md)

## License

Distributed under the [MIT License](LICENSE).
