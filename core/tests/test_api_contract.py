"""核对桌面端接口契约和 FastAPI 实际注册的路由。"""

import re
from pathlib import Path

from app.main import create_app


def test_documented_rest_operations_match_openapi() -> None:
    """每个 REST 方法与路径都应有对应的契约条目，已移除的接口也应同步移除。"""
    contract = Path(__file__).resolve().parents[2] / "docs" / "api-contract.md"
    documented = set(re.findall(
        r"^(?:- |\| )`([A-Z]+) (/api/[^?`\s]+)(?:\?[^`\n]*)?`",
        contract.read_text(encoding="utf-8"), re.MULTILINE,
    ))
    routes = create_app().openapi()["paths"]
    actual = {
        (method.upper(), path) for path, operations in routes.items() for method in operations
        if method in {"get", "put", "post", "delete", "patch", "head", "options", "trace"}
    }
    assert documented == actual
