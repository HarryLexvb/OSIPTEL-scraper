"""Static guards against what has been planted in this repository before.

Nothing here imports or runs the files it inspects.
"""

import ast
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CODE = {".py", ".js", ".cjs", ".mjs", ".ts", ".json", ".bat", ".cmd", ".ps1", ".sh", ".yml"}
FONT_HEADERS = {".woff2": b"wOF2", ".woff": b"wOFF"}
SHIPPED = sorted([*(ROOT / "osiptel").rglob("*.py"), ROOT / "run_auto.py"])
# The package talks to the network only through the browser and never starts programs.
FORBIDDEN_IMPORTS = {"subprocess", "urllib.request", "http.client", "socket", "ctypes", "marshal"}
FORBIDDEN_CALLS = {"eval", "exec", "compile", "__import__"}


def candidate_files() -> list[Path]:
    """Tracked files plus untracked ones that are not ignored."""
    done = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True
    )
    if done.returncode:
        pytest.skip("not a git checkout")
    return [ROOT / name for name in done.stdout.splitlines() if (ROOT / name).is_file()]


def test_no_editor_folder_at_all() -> None:
    """Checked on disk, so that ignored or untracked files are found too."""
    for name in (".vscode", ".cursor"):
        assert not (ROOT / name).exists(), f"{name}/ can run tasks when the folder is opened"
    assert not list(ROOT.glob("*.code-workspace"))


def test_no_hidden_payloads() -> None:
    for path in candidate_files():
        if path.suffix not in CODE:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            assert len(line) < 1000, f"{path}:{number} is suspiciously long"
            assert " " * 120 not in line and "\t" * 30 not in line, f"{path}:{number} is padded"


def test_no_files_disguised_as_assets_or_known_droppers() -> None:
    for path in candidate_files():
        assert path.name.lower() not in {"config.bat", "temp_auto_push.bat", "ink"}, path
        header = FONT_HEADERS.get(path.suffix.lower())
        if header:
            assert path.read_bytes()[:4] == header, f"{path} is not really a font"


def test_gitignore_does_not_hide_scripts() -> None:
    rules = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    for rule in (r.strip() for r in rules if r.strip() and not r.startswith(("#", "!"))):
        assert not rule.endswith((".bat", ".cmd", ".ps1", ".sh", ".js")), rule
        assert rule.strip("/") not in {".vscode", ".cursor"}, rule


@pytest.mark.parametrize("path", SHIPPED, ids=lambda p: p.name)
def test_importing_a_module_runs_nothing(path: Path) -> None:
    """Module level may only define things; the main guard is the one exception."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.If) and "__name__" in ast.dump(node.test):
            continue
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            continue
        if isinstance(node, ast.Import | ast.ImportFrom):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue  # docstring
        assert isinstance(node, ast.Assign | ast.AnnAssign), f"{path.name}:{node.lineno}"
        calls = [ast.unparse(c.func) for c in ast.walk(node) if isinstance(c, ast.Call)]
        assert set(calls) <= {"re.compile"}, f"{path.name}:{node.lineno} calls {calls}"


@pytest.mark.parametrize("path", SHIPPED, ids=lambda p: p.name)
def test_shipped_code_cannot_download_and_execute(path: Path) -> None:
    forbidden = FORBIDDEN_IMPORTS - ({"ctypes"} if path.name == "console.py" else set())
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            assert not {alias.name for alias in node.names} & forbidden, path.name
        elif isinstance(node, ast.ImportFrom):
            assert node.module not in forbidden, path.name
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            assert node.func.id not in FORBIDDEN_CALLS, f"{path.name}:{node.lineno}"


def test_no_secrets_or_operational_data() -> None:
    forbidden = {".db", ".xlsx", ".xls", ".log", ".pem", ".key"}
    for path in candidate_files():
        relative = path.relative_to(ROOT)
        assert path.suffix not in forbidden and path.name != ".env", relative
        if path.suffix == ".csv":
            assert relative.parts[0] == "examples", relative
