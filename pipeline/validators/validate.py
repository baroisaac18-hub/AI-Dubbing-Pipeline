"""validate.py — 轻量 JSON Schema 校验（不引入 jsonschema 依赖）。

支持子集：type / enum / required / properties / items / minItems /
minLength / minimum / maximum / exclusiveMinimum / pattern / 联合类型 ["object","null"]。

设计取舍：仓库只有 5 个固定 schema，用 80 行自实现比拉一个依赖更划算，
且能在无网环境运行。需要完整 draft 支持时再切 jsonschema。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

SCHEMA_DIR = Path(__file__).resolve().parent.parent / "schemas"


class SchemaError(ValueError):
    pass


def _type_ok(value, t) -> bool:
    if isinstance(t, list):
        return any(_type_ok(value, x) for x in t)
    if t == "object":
        return isinstance(value, dict)
    if t == "array":
        return isinstance(value, list)
    if t == "string":
        return isinstance(value, str)
    if t == "boolean":
        return isinstance(value, bool)
    if t == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if t == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if t == "null":
        return value is None
    raise SchemaError(f"未知类型: {t}")


def validate(value, schema: dict, path: str = "$") -> list[str]:
    """返回错误列表；空列表表示通过。"""
    errs: list[str] = []

    t = schema.get("type")
    if t is not None and not _type_ok(value, t):
        errs.append(f"{path}: 类型应为 {t}，实际 {type(value).__name__}")
        return errs

    if "enum" in schema and value not in schema["enum"]:
        errs.append(f"{path}: 取值 {value!r} 不在 {schema['enum']}")

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errs.append(f"{path}: 长度 {len(value)} < {schema['minLength']}")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errs.append(f"{path}: 不符合 pattern {schema['pattern']}")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errs.append(f"{path}: {value} < minimum {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errs.append(f"{path}: {value} > maximum {schema['maximum']}")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            errs.append(f"{path}: {value} <= exclusiveMinimum {schema['exclusiveMinimum']}")

    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errs.append(f"{path}: 缺少必填字段 '{key}'")
        for key, sub in schema.get("properties", {}).items():
            if key in value:
                errs += validate(value[key], sub, f"{path}.{key}")

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errs.append(f"{path}: 元素数 {len(value)} < {schema['minItems']}")
        item_schema = schema.get("items")
        if item_schema:
            for i, item in enumerate(value):
                errs += validate(item, item_schema, f"{path}[{i}]")

    return errs


def load_schema(name: str) -> dict:
    p = SCHEMA_DIR / name
    if not p.exists():
        raise SchemaError(f"schema 不存在: {p}")
    return json.loads(p.read_text(encoding="utf-8"))


def check_file(data_path, schema_name: str) -> list[str]:
    p = Path(data_path)
    if not p.exists():
        return [f"数据文件不存在: {p}"]
    return validate(json.loads(p.read_text(encoding="utf-8")), load_schema(schema_name))


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 3:
        print("用法: python validate.py <data.json> <schema.json>", file=sys.stderr)
        raise SystemExit(1)
    errs = check_file(sys.argv[1], sys.argv[2])
    print("PASS" if not errs else "\n".join(errs))
    raise SystemExit(0 if not errs else 1)
