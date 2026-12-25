"""Regression (Phase 9, found on the live Docker stack): a logging ``extra`` key that collides with a
LogRecord attribute (e.g. ``created``) makes the log call raise, so the worker reported "workflow
processing failed" after every successful run. Scan the code for such keys."""

import ast
import logging
import pathlib

RESERVED = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}


def test_no_logging_extra_uses_reserved_keys():
    offenders = []
    for path in pathlib.Path("app").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if kw.arg == "extra" and isinstance(kw.value, ast.Dict):
                    for key in kw.value.keys:
                        if isinstance(key, ast.Constant) and key.value in RESERVED:
                            offenders.append(f"{path}:{node.lineno} {key.value}")
    assert offenders == []
