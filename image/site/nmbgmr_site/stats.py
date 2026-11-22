"""Usage statistics: keep the repository's own tools out of the download and view counts.

scripts/seed_geoinfo.py downloads records' PDFs back from the repository (to render
covers and extract full text). Those requests go through the public file URLs, so
InvenioRDM logged each one as a download, and its user agent isn't on the COUNTER robots
list that filter_robots drops. This preprocessor (STATS_EVENTS in invenio.cfg) drops
events from user agents that start with one of OWN_AGENTS before they're stored.
"""

# Prefixes of the user agents our own scripts send. Keep in step with USER_AGENT in
# scripts/seed_geoinfo.py.
OWN_AGENTS = ("invenio-infra-seed/",)


def drop_own_tools(doc):
    """Drop the event if it came from one of our own scripts; runs before anonymize_user,
    which removes the user agent."""
    if (doc.get("user_agent") or "").startswith(OWN_AGENTS):
        return None
    return doc
