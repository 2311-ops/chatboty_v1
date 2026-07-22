"""Submit a stored upload to the local compliance API.

This helper is for manual Docker debugging only. It intentionally contains no
credentials and writes the API response to /app/data for inspection.
"""

from __future__ import annotations

import sys
import traceback
from pathlib import Path

import httpx


def main() -> int:
    if len(sys.argv) != 6:
        print(
            "usage: replay_upload.py <upload_path> <customer> <project> <response_path> <error_path>",
            file=sys.stderr,
        )
        return 2

    upload_path = Path(sys.argv[1])
    customer_name = sys.argv[2]
    project_name = sys.argv[3]
    response_path = Path(sys.argv[4])
    error_path = Path(sys.argv[5])

    try:
        with upload_path.open("rb") as f:
            response = httpx.post(
                "http://127.0.0.1:8000/api/v1/compliance/generate",
                data={
                    "customer_name": customer_name,
                    "project_name": project_name,
                    "tender_reference": "",
                    "output_language": "English",
                },
                files={"file": (upload_path.name, f, "application/pdf")},
                timeout=None,
            )
        response_path.write_text(response.text, encoding="utf-8")
        error_path.write_text(f"status_code={response.status_code}\n", encoding="utf-8")
        return 0 if response.is_success else 1
    except Exception:
        error_path.write_text(traceback.format_exc(), encoding="utf-8")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
