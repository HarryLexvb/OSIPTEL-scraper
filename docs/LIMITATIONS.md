# Known limitations and verification status

[Back to the README](../README.md)

This page records current boundaries that affect use and claims. It replaces the earlier G01-G18 checklist, whose one-time audit statuses became stale as code and verification changed.

## Functional limits

| Area | Current behavior or limit | Evidence boundary |
| --- | --- | --- |
| Live OSIPTEL compatibility | Not established. The page, response payload, CAPTCHA flow, and automated-browser acceptance may change or differ from fixtures. | Tests use simulated pages and responses. No live query is part of the test suite. |
| Authorization | Automated or bulk use has not been confirmed as permitted. | The operator must check current OSIPTEL terms and obtain required authorization. |
| Result completeness | All announced pages are traversed, with consistency and duplicate checks. `--max-pages` is a safety stop. | Simulated pagination tests do not prove live-site behavior. |
| Traffic budget | Estimated from attempts and an assumed size; it does not measure network usage. | Actual transfer can exceed the estimate. |
| Platform behavior | CI is configured for Windows and Ubuntu. Windows is the documented operator environment. | Linux operator behavior, including Ctrl+C handling, is not manually verified. |
| Output formats | CSV input and CSV exports plus JSON summary are supported. XLSX input is not supported. | Convert spreadsheet input to UTF-8 CSV first. |
| Legacy state | Older `progress.json` and `resultados.csv` state is not imported. | Start from a supported input and a new output directory. |

## Security and privacy boundaries

- A clean dependency audit does not prove the application is free of vulnerabilities. Dependency advisories, source changes, runtime behavior, and the host environment are separate concerns.
- Output contains sensitive identifiers and phone numbers. The tool masks identifiers in logs, but exported records intentionally contain the result data. Protect and retain those files accordingly.
- Logs redact configured proxy credentials. Environment variables remain accessible to the local process and potentially to privileged software on the host.
- The previous repository history contained malicious code. See [SECURITY.md](../SECURITY.md) for the investigated indicators and guidance for old checkouts.
- Current CI configuration and local test results should not be presented as evidence of a successful remote GitHub Actions run unless that run is inspected directly.

## Suggested follow-up validation

Before relying on a production-sized run:

1. Confirm that the intended automated use is authorized.
2. Use a small, supervised set of documents in a controlled output directory.
3. Compare the page's announced total and every exported line manually.
4. Exercise more than one page where authorized and verify the site continues to paginate.
5. Record the exact OS, Python, dependency lock, and CI run used for validation.

Do not describe the project as production-validated until those live-service checks have been completed and documented.
