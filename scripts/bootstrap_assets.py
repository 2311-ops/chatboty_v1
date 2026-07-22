#!/usr/bin/env python
"""CLI: report which required private_assets files are present/missing.

Creates the private_assets folder structure if it doesn't exist yet, then
prints a precise list of what's missing so an operator can drop the files in.
Never copies files automatically from outside private_assets/ - that's a
one-time manual step the operator does deliberately.

Usage: uv run python scripts/bootstrap_assets.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.ingestion.manifest import build_manifest  # noqa: E402


def main() -> int:
    settings = get_settings()

    for directory in (
        settings.knowledge_dir,
        settings.template_path.parent,
        settings.reference_inputs_dir,
        settings.approved_facts_dir,
        settings.approved_facts_dir / "hardware_datasheets",
    ):
        directory.mkdir(parents=True, exist_ok=True)

    manifest = build_manifest(settings)

    print("=== Trusted manuals ===")
    for m in manifest.manuals:
        status = "OK" if m.ingestion_status == "found" else m.ingestion_status.upper()
        print(f"  [{status}] {m.canonical_filename}")

    print("\n=== Template ===")
    if manifest.template:
        status = "OK" if manifest.template.ingestion_status == "found" else "MISSING"
        print(f"  [{status}] {manifest.template.canonical_filename}")

    print("\n=== Reference input (acceptance test only) ===")
    if manifest.reference_input:
        status = "OK" if manifest.reference_input.ingestion_status == "found" else "MISSING"
        print(f"  [{status}] {manifest.reference_input.canonical_filename}")

    print(f"\nknowledge_ready: {manifest.knowledge_ready}")
    if manifest.missing_files:
        print(f"MISSING FILES (place these under private_assets/): {manifest.missing_files}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
