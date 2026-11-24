#!/usr/bin/env python3
"""Scaffold a new AegisChain Django microservice from services/_template-service/."""

from __future__ import annotations

from pathlib import Path
import re
import shutil
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_DIR = REPO_ROOT / "services" / "_template-service"


def main() -> None:
    if len(sys.argv) != 2 or not sys.argv[1].strip():
        print("Usage: python3 tools/scaffold/new_service.py <service-code>  (e.g. cms, ems, inventory, platform-core)")
        sys.exit(1)

    raw = sys.argv[1].strip().lower()
    if not re.fullmatch(r"[a-z][a-z0-9-]{1,30}", raw):
        print(f"Error: invalid service name '{raw}'. Use lowercase letters, digits, and hyphens.")
        sys.exit(1)

    service_dir_name = raw if raw.endswith("-service") else f"{raw}-service"
    schema_name = "core" if raw in {"core", "platform-core"} else raw.replace("-", "_")
    url_prefix = "core" if raw in {"core", "platform-core"} else raw
    service_title = " ".join(part.capitalize() for part in raw.split("-")) + " Service"

    target_dir = REPO_ROOT / "services" / service_dir_name
    if target_dir.exists():
        print(f"Error: {target_dir} already exists.")
        sys.exit(1)

    shutil.copytree(TEMPLATE_DIR, target_dir)

    replacements = {
        "__SERVICE_DIR__": service_dir_name,
        "__SCHEMA_NAME__": schema_name,
        "__URL_PREFIX__": url_prefix,
        "__SERVICE_TITLE__": service_title,
    }

    for path in target_dir.rglob("*"):
        if path.is_file():
            content = path.read_text(encoding="utf-8")
            for needle, value in replacements.items():
                content = content.replace(needle, value)
            path.write_text(content, encoding="utf-8", newline="\n")

    (target_dir / "apps").mkdir(exist_ok=True)
    (target_dir / "apps" / "__init__.py").write_text("", encoding="utf-8")
    (target_dir / "tests").mkdir(exist_ok=True)
    (target_dir / "tests" / "__init__.py").write_text("", encoding="utf-8")

    print(f"Created microservice at: {target_dir}")
    print(f"  Schema:     {schema_name}")
    print(f"  URL prefix: /api/v1/{url_prefix}/")


if __name__ == "__main__":
    main()
