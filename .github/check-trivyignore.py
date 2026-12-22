"""Rejects Trivy exceptions without a statement or an expiry date (security.yml)."""

import datetime
import sys

import yaml

with open(sys.argv[1], encoding="utf-8") as file:
    sections = yaml.safe_load(file) or {}

errors = []
for section, entries in sections.items():
    for entry in entries or []:
        name = f"{section}: {entry.get('id', '(no id)')}"
        if not str(entry.get("statement") or "").strip():
            errors.append(f"{name} has no statement")
        # An unquoted YAML date; a quoted one is a string, which Trivy may read differently.
        if not isinstance(entry.get("expired_at"), datetime.date):
            errors.append(f"{name} has no expired_at date (YYYY-MM-DD, unquoted)")

for error in errors:
    print(f"::error file={sys.argv[1]}::{error}")
sys.exit(bool(errors))
