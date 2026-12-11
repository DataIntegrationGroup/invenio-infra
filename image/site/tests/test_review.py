"""Four-eyes review (nmbgmr_site/review.py): the submitter can't accept their own draft
review. invenio_rdm_records and invenio_requests are stubbed: the image provides them."""

import sys
import types


class _Creator:
    def needs(self, request=None, **kwargs):
        return [("id", request.created_by)]


class _Policy:
    can_action_accept = ["receiver", "system"]


for name, attrs in {
    "invenio_rdm_records": {}, "invenio_rdm_records.services": {},
    "invenio_rdm_records.services.permissions": {"RDMRequestsPermissionPolicy": _Policy},
    "invenio_requests": {}, "invenio_requests.services": {},
    "invenio_requests.services.generators": {"Creator": _Creator},
}.items():
    mod = sys.modules.setdefault(name, types.ModuleType(name))
    for k, v in attrs.items():
        setattr(mod, k, v)

from nmbgmr_site.review import NMBGMRRequestsPermissionPolicy, SubmitterCannotAccept  # noqa: E402


def request(type_id, creator="5"):
    return types.SimpleNamespace(type=types.SimpleNamespace(type_id=type_id), created_by=creator)


def test_submitter_is_excluded_from_accepting_a_submission():
    gen = SubmitterCannotAccept()
    assert gen.needs(request=request("community-submission")) == []
    assert gen.excludes(request=request("community-submission")) == [("id", "5")]


def test_other_requests_unchanged():
    gen = SubmitterCannotAccept()
    assert gen.excludes(request=request("community-inclusion")) == []
    assert gen.excludes(request=None) == []


def test_policy_keeps_rdm_grants():
    accept = NMBGMRRequestsPermissionPolicy.can_action_accept
    assert accept[:2] == ["receiver", "system"]
    assert isinstance(accept[-1], SubmitterCannotAccept)
