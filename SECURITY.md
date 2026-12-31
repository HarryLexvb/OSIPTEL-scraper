# Security

## Incident: malicious code in earlier versions of this repository

Investigated on 2026-12-26. Two separate commits added code that runs without being asked. Both
belong to the previous history, which started at commit `[omitido]` and was publicly visible before
the history was replaced. The current clean-history checkout does not contain the listed files.
**Do not check out, open in an editor, or run anything from the old history.**

| Commit (date written in the commit) | File | How it was triggered | SHA-256 |
|---|---|---|---|
| `[omitido]` (2025-11-25) | `.vscode/tasks.json` | Task with `runOn: folderOpen` | `f5c6be4753d6613c97f1b10c4d93a5d97a8f4fb21eb13da0ed04b23a8a61c2f6` |
| `[omitido]` | `public/fonts/fa-solid-400.woff2` | Run with Node by that task; it is script, not a font | `9fbb31129c04e8eb1a50519fc864c74d1b20d57c07d4099348f8fbc9a1a1eae6` |
| `[omitido]` (2026-11-16) | `.vscode/tasks.json` | Task with `runOn: folderOpen` | `a9e241660b045d1ceaefe1412a0ad7681661441d329249fc1c8acb9e001694f5` |
| `[omitido]` | `.vscode/ink` | Obfuscated JavaScript run with Node by that task | `01664c7d348b830bb5f4a946dce0784ed40aea538f725ef4ac78bde629267035` |
| `[omitido]` | `utils/session.py` | On import: reads an Ethereum transaction and runs its content with Node | `70d455ff8fdecf2265c4251f7ccc50b46d6387c5547eb16cdd1e36a70275d12d` |

`download_geoip.py` imported `utils/session.py`, after importing `camoufox`. So the loader ran when
that script was run or imported **and** `camoufox` was installed. `start.bat` did not call it.

`[omitido]` also removed `.env` and `.vscode/` from `.gitignore` and added `config.bat`. No
`config.bat` exists in any commit.

Commits `5c5e835` and `dd353be` contain none of these indicators, but they descend from
`[omitido]`, so they must not be republished either.

### Impact and limits

- A folder-open task runs only if the editor allows workspace tasks, and needs Node installed.
- Whether these particular loaders ran on any computer is **not determined**.
- Author names and dates in Git can be forged. They do not show who made a commit or where.
- The loaders were not executed, decoded or downloaded during the investigation, so what they
  would do next is unknown. Assume credential theft is possible.
- Indicator searches cannot prove that nothing else is present.

### If you have a copy made before the clean history

1. Do not open it in an editor and never push from it. Delete it and clone the clean-history
   repository into a new directory.
2. If it was opened or run, treat the computer as potentially compromised. Review the incident
   with a qualified security professional and use a trusted environment to revoke GitHub tokens,
   sessions and SSH keys; cloud and database keys; proxy and API keys; and passwords saved in the
   browser. If a wallet seed or private key was on that computer, get specialised advice before
   acting. A malware scan is useful evidence but cannot prove that a host is clean.
3. Check other repositories for `folderOpen` tasks, lines padded far to the right in
   configuration files, font files that are really text, and `config.bat` in `.gitignore`.

## Secrets

A pattern search of the investigated history found no real proxy credentials, only empty values
and placeholders. A pattern search cannot prove that there is none.

## Reporting

Write to the author listed in the README. Do not include real documents or phone numbers.
