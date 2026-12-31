# Configuration

[Back to the README](../README.md)

## Sources of configuration

The program has two configuration sources:

1. **Command-line options** for operational settings. Run `python -m osiptel run --help` for the current interface and defaults. The [README command reference](../README.md#command-reference) summarizes the options.
2. **Environment variables** for an optional proxy and its credentials.

The application does not load `config.py`, `.env`, or another user configuration file. `.env.example` is a reference only; the program does not read it.

## Proxy environment variables

| Variable | Required | Value |
| --- | --- | --- |
| `OSIPTEL_PROXY_SERVER` | If a proxy is configured | `http://host:port`, `https://host:port`, or `socks5://host:port`. Do not include credentials in the URL. |
| `OSIPTEL_PROXY_USERNAME` | Optional | Proxy username. Must be set together with the password. |
| `OSIPTEL_PROXY_PASSWORD` | Optional | Proxy password. Must be set together with the username. |

PowerShell example:

```powershell
$env:OSIPTEL_PROXY_SERVER = "http://proxy.example.invalid:8080"
$env:OSIPTEL_PROXY_USERNAME = "username"
$env:OSIPTEL_PROXY_PASSWORD = "password"
```

Credentials are redacted from application log messages and stored error details. They remain in the current process environment, so use a trusted machine and avoid writing secrets to shell profiles or command history.

## Validation and fixed limits

Settings are validated before Chromium starts. Non-finite numeric values are rejected. Worker count is limited to 1-4, the shared minimum query interval cannot be lower than 2 seconds, retry count cannot exceed 5, and timeouts and budgets must be positive where applicable. See `Settings` in `osiptel/config.py` for the source of truth.

The following values are currently fixed in code:

- OSIPTEL lookup URL and browser locale (`es-PE`).
- CSV input maximum: 10 MiB and 200,000 unique valid RUCs.
- Maximum page size requested from the site's table: 100 rows when offered by the page.
- `--max-pages` default: 1,000 pages per document. This is a safety limit, not a total result-line limit.

## Estimated traffic budget

`--budget-mb` is based on attempts persisted in the run directory multiplied by `--estimated-kb-per-query`. The assumed per-query size defaults to 550 KiB and is not measured. Browser assets, page count, and retries may cause actual network traffic to differ or exceed the estimate.
