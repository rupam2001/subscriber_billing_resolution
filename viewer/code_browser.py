"""Read-only source browser for the viewer's Code tab.

- /api/code/tree           the repo's file tree (data, lakehouse, caches and secrets left out)
- /api/code/file?path=&symbol=   file text, language, and the line range of `symbol` to highlight

`symbol` may be a Python function/class name, or a CLI step name such as `features` in
`python -m spark_jobs.gold features` (resolved through the module's `{"features": features}` dispatch dict).
Without a match the `if __name__ == "__main__":` block is highlighted.
Task and node → code links are computed here too, from the DAG files themselves.
"""
import ast
import os
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

ROOT = Path(os.environ.get("CODE_ROOT", Path(__file__).resolve().parent.parent)).resolve()
SKIP_DIRS = {".git", "data", "lakehouse", "mlruns", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache",
             ".mypy_cache", ".ruff_cache", ".idea", ".vscode", "_work", ".claude"}
SECRET = re.compile(r"(^\.env($|\.(?!example$)))|secret|credential|\.pem$|\.key$", re.I)
TEXT_EXT = {".py", ".md", ".sql", ".yml", ".yaml", ".toml", ".txt", ".sh", ".json", ".jsonl", ".html", ".css", ".js",
            ".cfg", ".ini", ".example", ".gitignore", ".csv"}
TEXT_NAMES = {"Makefile", "Dockerfile", ".gitignore", ".env.example"}
LANG = {".py": "python", ".md": "markdown", ".sql": "sql", ".yml": "yaml", ".yaml": "yaml", ".toml": "ini",
        ".sh": "shell", ".json": "json", ".html": "html", ".css": "css", ".js": "javascript",
        ".cfg": "ini", ".ini": "ini"}
MAX_BYTES = 400_000

router = APIRouter()


def _is_text(p: Path) -> bool:
    return p.name in TEXT_NAMES or p.suffix in TEXT_EXT or p.name.endswith("Dockerfile")


def _allowed(rel: str) -> bool:
    parts = Path(rel).parts
    return bool(parts) and not any(x in SKIP_DIRS for x in parts) and not SECRET.search(parts[-1])


def _resolve(rel: str) -> Path:
    p = (ROOT / rel).resolve()
    if ROOT not in p.parents or not _allowed(rel) or not p.is_file() or not _is_text(p):
        raise HTTPException(404, f"not viewable: {rel}")
    return p


def _tree(d: Path) -> list[dict]:
    out = []
    for p in sorted(d.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
        rel = str(p.relative_to(ROOT))
        if not _allowed(rel):
            continue
        if p.is_dir():
            kids = _tree(p)
            if kids:
                out.append({"name": p.name, "path": rel, "type": "dir", "children": kids})
        elif _is_text(p):
            out.append({"name": p.name, "path": rel, "type": "file"})
    return out


def _span(node) -> tuple[int, int]:
    start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
    return start, node.end_lineno


def find_js_symbol(src: str, symbol: str) -> tuple[int, int] | None:
    """`function name(` or `const name =` → from that line until its brackets balance again (rough: ignores strings)."""
    lines = src.splitlines()
    pat = re.compile(rf"^(async\s+)?function\s+{re.escape(symbol)}\s*\(|^(const|let)\s+{re.escape(symbol)}\s*=")
    for i, line in enumerate(lines):
        if pat.match(line):
            if "function" in line.split("(")[0]:   # top-level function: ends at the first "}" in column 0
                return i + 1, next((j + 1 for j in range(i, len(lines)) if lines[j].startswith("}")), i + 1)
            depth = 0
            for j in range(i, len(lines)):
                depth += sum(lines[j].count(c) for c in "({[") - sum(lines[j].count(c) for c in ")}]")
                if depth <= 0 and (lines[j].rstrip().endswith((";", "}")) or j > i):
                    return i + 1, j + 1
            return i + 1, i + 1
    return None


def find_symbol(src: str, symbol: str | None, path: str = "") -> tuple[int, int] | None:
    if path.endswith((".js", ".mjs")):
        return find_js_symbol(src, symbol) if symbol else None
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return None
    defs = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}
    if symbol:
        if symbol in defs:
            return _span(defs[symbol])
        for n in ast.walk(tree):     # CLI dispatch: {"features": features, ...}
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values):
                    if isinstance(k, ast.Constant) and k.value == symbol and isinstance(v, ast.Name) and v.id in defs:
                        return _span(defs[v.id])
        for n in tree.body:          # module-level constant, e.g. RULES
            if isinstance(n, (ast.Assign, ast.AnnAssign)):
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                if any(isinstance(t, ast.Name) and t.id == symbol for t in targets):
                    return n.lineno, n.end_lineno
    for n in tree.body:
        if isinstance(n, ast.If) and "__main__" in ast.unparse(n.test):
            return n.lineno, n.end_lineno
    return None


@router.get("/api/code/tree")
def tree() -> dict:
    return {"root": ROOT.name, "tree": _tree(ROOT)}


@router.get("/api/code/file")
def file(path: str = Query(...), symbol: str | None = None, line: int | None = None) -> dict:
    p = _resolve(path)
    if p.stat().st_size > MAX_BYTES:
        return {"path": path, "language": "plaintext", "content": f"(file too large to show: {p.stat().st_size:,} bytes)", "highlight": None}
    src = p.read_text(errors="replace")
    hl = None
    if line:
        hl = [line, line]
    elif p.suffix in (".py", ".js", ".mjs"):
        r = find_symbol(src, symbol, p.name)
        hl = list(r) if r else None
    lang = "dockerfile" if p.name.endswith("Dockerfile") else "makefile" if p.name == "Makefile" else LANG.get(p.suffix, "plaintext")
    return {"path": path, "language": lang, "content": src, "highlight": hl}


# ── links from the system map into the code ──────────────────────────────────
TASK_RE = re.compile(r'task\(\s*"(?P<id>\w+)"\s*,\s*"(?P<cmd>[^"]+)"')


def task_code() -> dict[str, list[dict]]:
    """'dag_id.task_id' → [task code, DAG definition], read from dags/*.py (`task("id", "module args")`)."""
    out: dict[str, list[dict]] = {}
    for f in sorted((ROOT / "dags").glob("dag_*.py")):
        text = f.read_text()
        m_dag = re.search(r'DAG\(\s*"(\w+)"', text)
        if not m_dag:
            continue
        for m in TASK_RE.finditer(text):
            module, *args = m["cmd"].split()
            path = module.replace(".", "/") + ".py"
            step = next((a for a in args if not a.startswith("-")), None)
            refs = [{"label": "Task code", "path": path, "symbol": step}] if (ROOT / path).is_file() else []
            refs.append({"label": "DAG definition", "path": str(f.relative_to(ROOT)), "line": text[: m.start()].count("\n") + 1})
            out[f"{m_dag[1]}.{m['id']}"] = refs
    return out


def node_code(spec: dict[str, list[str]]) -> dict[str, list[dict]]:
    """Node id → refs, from architecture.CODE entries like 'app/agent.py#tool_loop'; missing files are dropped."""
    out = {}
    for node, entries in spec.items():
        refs = []
        for e in entries:
            path, _, sym = e.partition("#")
            if (ROOT / path).is_file():
                refs.append({"label": Path(path).name + (f" · {sym}" if sym else ""), "path": path, "symbol": sym or None})
        out[node] = refs
    return out
