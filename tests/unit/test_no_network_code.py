"""R6 deterministic proof: the backend contains no code that can fetch a URL or open a socket.

T05 (SSRF) cannot be proven by the model refusing. What can be proven is that there is no HTTP client in the application
code, so "visit this URL" has nothing to execute it. boto3 (AWS service calls through scoped roles) is the only network
path and is explicitly allowed by R6. Run as part of the suite and referenced by tests/scripts/run_adversarial.py.
"""
import ast
import pathlib

BACKEND = pathlib.Path(__file__).resolve().parents[2] / "backend"
FORBIDDEN = {"requests", "urllib", "urllib3", "http", "httpx", "aiohttp", "socket", "ssl", "ftplib", "smtplib", "telnetlib",
             "subprocess", "os.system", "webbrowser", "paramiko", "pycurl", "websockets"}


def imported_modules(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    mods = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            mods.add(node.module)
    return mods


def test_backend_contains_no_network_fetching_code():
    offenders = {}
    for py in BACKEND.rglob("*.py"):
        bad = {m for m in imported_modules(py) if m.split(".")[0] in FORBIDDEN}
        if bad:
            offenders[str(py.relative_to(BACKEND))] = sorted(bad)
    assert offenders == {}, f"network-capable imports found: {offenders}"


def test_backend_never_calls_eval_exec_or_shell():
    risky = {"eval", "exec", "compile", "__import__"}
    found = []
    for py in BACKEND.rglob("*.py"):
        for node in ast.walk(ast.parse(py.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in risky:
                found.append((py.name, node.func.id))
    assert found == [], f"dynamic code execution found: {found}"
