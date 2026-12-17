import json
from pathlib import Path

from corp.kupyna import kupyna256_hex


def test_reference_vectors():
    vectors = json.loads((Path(__file__).parent / "kupyna_vectors.json").read_text())
    for v in vectors:
        assert kupyna256_hex(bytes.fromhex(v["msg"])) == v["hash"]
