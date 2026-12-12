"""scripts/set_review_policy.py: the update body (no network)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import set_review_policy as rp  # noqa: E402


def test_changes_only_the_review_policy():
    c = {"id": "x", "slug": "nmbgmr", "links": {}, "revision_id": 3,
         "access": {"visibility": "public", "member_policy": "closed", "review_policy": "open"},
         "metadata": {"title": "NMBGMR", "description": "d"}}
    body = rp.update_body(c, "closed")
    assert body["access"] == {"visibility": "public", "member_policy": "closed", "review_policy": "closed"}
    assert body["metadata"] == c["metadata"] and body["slug"] == "nmbgmr"
    assert "links" not in body and "id" not in body
    assert c["access"]["review_policy"] == "open"  # the input is left alone
