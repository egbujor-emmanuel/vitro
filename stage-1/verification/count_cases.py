import ast
from collections import Counter
from pathlib import Path

counts = Counter()
for path in Path(__file__).parent.glob("test_*.py"):
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            items = []
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Name) and decorator.func.id == "covers":
                    items.extend(ast.literal_eval(arg) for arg in decorator.args)
            if not items:
                raise SystemExit(f"uncounted case: {path.name}:{node.name}")
            counts.update(items)
for number in range(1, 24):
    item = f"L{number}"
    print(f"{item} {counts[item]}")
missing = [f"L{n}" for n in range(1, 24) if not counts[f"L{n}"]]
if missing:
    raise SystemExit("missing ledger coverage: " + ", ".join(missing))
