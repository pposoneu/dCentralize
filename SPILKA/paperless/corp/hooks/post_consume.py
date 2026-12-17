#!/usr/bin/env python3
"""Post-consume: повідомляє рушій SPILKA про новий документ (класифікація, теги, реєстрація).
Документи, сформовані самим SPILKA, рушій пропускає (тег «SPILKA»)."""
import json
import os
import sys
import urllib.request

doc_id = os.environ.get("DOCUMENT_ID")
if not doc_id:
    sys.exit(0)
req = urllib.request.Request(
    os.environ.get("CORP_ENGINE_URL", "http://docs-engine:8000").rstrip("/") + "/api/hooks/consumed",
    data=json.dumps({"document_id": int(doc_id)}).encode(),
    headers={"Content-Type": "application/json", "X-Corp-Secret": os.environ.get("CORP_ENGINE_SECRET", "")},
    method="POST",
)
try:
    urllib.request.urlopen(req, timeout=10).read()
except Exception as e:  # noqa: BLE001
    print(f"[SPILKA] рушій недоступний: {e}", file=sys.stderr)
sys.exit(0)
