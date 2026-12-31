# Operations and recovery

[Back to the README](../README.md)

## Prepare an input

Create a UTF-8 CSV with exactly one `RUC` header and 11-digit values. Comma, semicolon, and tab delimiters are accepted. Excel workbooks are not accepted; export them as CSV UTF-8 first. The input is read-only from the program's perspective and is never modified.

Use a small, authorized input for initial validation. No live OSIPTEL run has been verified by this project's simulated test suite. If you do perform an authorized run, compare each returned line and count against the page before trusting a larger batch.

## Start and monitor a run

```powershell
.\.venv\Scripts\python.exe -m osiptel run .\rucs\input.csv --output C:\data\osiptel-run
```

The browser is visible by default. Handle a CAPTCHA yourself if one appears. The tool stops if the service blocks a request or an unanswered challenge is detected. A block is not a signal to increase concurrency or retry aggressively.

The first Ctrl+C stops scheduling new documents and allows active queries to finish up to `--shutdown-timeout`. A second Ctrl+C forces cancellation. Graceful first-interrupt behavior was exercised on Windows; Linux has not been manually checked.

Inspect status or rebuild exports later:

```powershell
.\.venv\Scripts\python.exe -m osiptel status C:\data\osiptel-run
.\.venv\Scripts\python.exe -m osiptel export C:\data\osiptel-run
```

## Resume behavior

Run the same `run` command again with the same input dataset and output directory. The default `--resume all` retries pending, failed, and incomplete documents while retaining `success` and `empty` results. `--resume pending` selects only untouched documents. `--resume never` requires a new output directory.

The run directory is bound to the sorted set of valid RUCs. If that set changes, use another directory. A lock prevents concurrent processes from writing to one run directory.

## Output and recovery

- SQLite is the source of truth. Do not remove `state.db-wal` or `state.db-shm` while a run is active.
- After a forced shutdown or power loss, start the same run again. SQLite recovery and the persisted per-document state allow work to resume.
- If a CSV is open in Excel and export fails, close it and run `export`. Until then, CSV files may not match one another; `summary.json` reports `csv_exported: false` if the summary was written.
- If `summary.json` could not be written, any existing summary is from an earlier operation. The error is logged; use `state.db` and run `status` or `export` to recover.
- To back up a run, stop the program first, then copy the entire run directory, including the database and any SQLite sidecar files.
- There is no automatic retention or deletion. Set a retention policy and restrict access to run directories.

## Error codes

| Error code | Likely meaning | Operator action |
| --- | --- | --- |
| `timeout` | The site did not respond within the configured timeout. | Check connectivity and whether the page changed; resume only when appropriate. |
| `blocked` | The site refused the request or a challenge was not resolved. | Stop. Do not hammer the service; confirm permitted use before retrying. |
| `site_error` | The site reported a processing error or HTTP failure. | Check the site manually and wait before another authorized attempt. |
| `unexpected_response` | The response structure differs from the expected shape. | Treat the run as untrusted and inspect the site or update the parser. |
| `incomplete` | Fewer rows were collected than the site announced, or pagination was inconsistent. | Do not use lines for that document as a complete result; inspect and resume after diagnosis. |
| `browser_error` | Browser startup, browser operation, or network failure. | Check the Playwright installation and browser/network environment. |
| `proxy_error` | The configured proxy rejected or failed the connection. | Check the proxy endpoint and credentials without exposing them in logs. |
| `internal_error` | An unexpected application failure. | Keep the run directory for diagnosis and inspect the masked log. |

Exit codes are documented in the [README](../README.md#command-reference). `summary.json` distinguishes session counts from whole-run counts.

## Data handling

RUCs may identify individuals or businesses, and line numbers are sensitive data. Store output in an access-controlled location. Prefer a directory outside OneDrive or other synchronized folders: sync clients can propagate the data and can interfere with SQLite's database and sidecar files. Securely remove data when it is no longer needed according to your retention requirements.
