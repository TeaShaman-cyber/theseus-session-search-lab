"""Compare default and opt-in verification on live synthetic USER2/Qdrant."""
import json
from pathlib import Path
import runpy
import sys
import tempfile
from unittest.mock import patch

from session_search import semantic_generation as generation
from session_search import semantic_operator as operator

prior = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                           "044-semantic-search-live/probe.py"))
api, inventory, require, timed = (prior[k] for k in ("api", "inventory", "require", "timed"))
NAME = "theseus-ss458-witness-050"
COLLECTION = "/collections/" + NAME


def compare(corpus, receipts, service, index):
    queries = ["PostgreSQL transactions", "exact vector search", "Как сохранить результаты тестов?"]
    args = (corpus, receipts, index, service.execute, queries)
    expected = operator.operator_search_batch(*args, limit=4)
    observations = []
    for enabled in (False, True, True, False):
        with patch.object(generation, "_capture_generation_locked",
                          wraps=generation._capture_generation_locked) as capture:
            observed, elapsed = timed(lambda enabled=enabled: operator.operator_search_batch(
                *args, limit=4, byte_witness=enabled))
        require(observed == expected, "RESULT_PARITY")
        require(capture.call_count == (1 if enabled else 2), "CAPTURE_COUNT")
        observations.append({"byte_witness": enabled, "wall_ms": elapsed,
                             "full_captures": capture.call_count})
    return observations


def run(model):
    before = inventory()
    require(NAME not in before, "COLLECTION_EXISTS")
    require(api(COLLECTION, {"vectors": {"size": 384, "distance": "Dot"}}, "PUT") is True,
            "CREATE")
    try:
        index_result = api(COLLECTION + "/index?wait=true",
                           {"field_name": "generations", "field_schema": "keyword"}, "PUT")
        require(index_result["status"] == "completed", "INDEX")
        with tempfile.TemporaryDirectory(prefix="ss458-witness-") as directory:
            corpus, receipts, _, service, index = prior["build_fixture"](
                Path(directory), COLLECTION, model)
            ready = operator.operator_refresh(corpus, receipts, index, service.execute)
            require((ready["status"], ready["distinct"], ready["occurrences"]) == ("READY", 4, 5),
                    "READY")
            comparisons = compare(corpus, receipts, service, index)
    finally:
        require(api(COLLECTION, method="DELETE") is True, "DELETE_TEMP_COLLECTION")
        require(inventory() == before, "INVENTORY_RESTORE")
    return {"scope": "synthetic-only", "queries": 3, "distinct": 4, "occurrences": 5,
            "comparisons": comparisons, "exact_result_parity": True,
            "collection_inventory_restored": True}


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1])), sort_keys=True))
