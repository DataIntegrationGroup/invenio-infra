"""Four-eyes review: the person who submits a record for review can't accept it.

With a community's review policy at "Review all submissions", every draft submitted to it
waits for a curator. Until now a curator, or an administrator, could accept their own
submission and so publish without anyone else seeing it. ``REQUESTS_PERMISSION_POLICY``
(invenio.cfg) adds SubmitterCannotAccept to who can accept (and so decline, which RDM sets to
the same): it *excludes* the
request's creator, which wins over every grant, superuser included. Only draft reviews
(community-submission) are affected; adding an already published record to a community
(community-inclusion), as the importers do, is unchanged.
"""

from invenio_rdm_records.services.permissions import RDMRequestsPermissionPolicy
from invenio_requests.services.generators import Creator

REVIEWED_TYPES = ("community-submission",)


class SubmitterCannotAccept(Creator):
    """Grants nothing; excludes the request's creator for reviewed request types."""

    def needs(self, request=None, **kwargs):
        return []

    def excludes(self, request=None, **kwargs):
        if request is None or getattr(request.type, "type_id", None) not in REVIEWED_TYPES:
            return []
        return super().needs(request=request, **kwargs)


class NMBGMRRequestsPermissionPolicy(RDMRequestsPermissionPolicy):
    """RDM's request permissions, with a second person required to accept a submission."""

    can_action_accept = [*RDMRequestsPermissionPolicy.can_action_accept, SubmitterCannotAccept()]
