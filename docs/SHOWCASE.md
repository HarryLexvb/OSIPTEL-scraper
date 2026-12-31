# Visual showcase

[Back to the README](../README.md)

OSIPTEL Scraper is a command-line application with no desktop GUI. These images show PowerShell-style terminal output from local CLI commands. They are hosted as GitHub Attachments and are not stored in the Git tree.

## CLI command overview

Actual output from `py -3.12 -m osiptel --help`. This command only prints the available subcommands and exit codes; it does not contact OSIPTEL.

![OSIPTEL Scraper CLI command overview in PowerShell](https://github.com/user-attachments/assets/0a2afc50-11e6-4dba-8db8-df8357845dd0)

## Run command options

Actual output from `py -3.12 -m osiptel run --help`. It lists the run options supported by this checkout.

![Full OSIPTEL Scraper run command help in PowerShell](https://github.com/user-attachments/assets/f489af34-e096-405c-8c0e-18931704faf0)

## Simulated run

The real CLI orchestration ran with the test `FakeClient`. The fixture contains one synthetic success with three fictional lines, one synthetic confirmed-empty response, and one simulated timeout. The nonzero exit code reflects the deliberately failed fixture. No request was sent to OSIPTEL.

![Simulated OSIPTEL Scraper CLI run with synthetic responses](https://github.com/user-attachments/assets/18af1a25-a4da-4350-b130-66bbc588ca3f)

## Status and export

Actual `status` and `export` command output for the local simulated run. The status contains one success, one empty result, and one failed document; the export lists the generated CSV paths.

![OSIPTEL Scraper status and CSV export commands in PowerShell](https://github.com/user-attachments/assets/89c0a635-3032-419b-8ba7-0704ceaecc23)
