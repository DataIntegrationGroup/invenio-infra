"""Log in with Authentik (OpenID Connect), and sync Invenio roles from Authentik groups.

invenio-oauthclient ships a Keycloak helper but nothing for Authentik, whose endpoints sit at
different paths. This module is the Authentik "remote app": invenio.cfg calls remote_app()
when INVENIO_NMBGMR_AUTHENTIK_ISSUER is set (Terraform: authentik.tf).

The flow, per login:

  1. /oauth/login/authentik/ sends the browser to Authentik's authorize endpoint
     (scopes "openid email profile").
  2. Authentik redirects to /oauth/authorized/authentik/; invenio-oauthclient swaps the code
     for an access token (confidential client: client ID + secret).
  3. info_handler() calls Authentik's userinfo endpoint with that token. The answer comes
     straight from Authentik over TLS, so it needs no ID-token signature check. That makes
     it simpler than the Keycloak handlers, which decode the ID token and log, then ignore,
     a failed check.
  4. invenio-oauthclient finds the Invenio user: first by the linked Authentik ID ("sub"),
     then, on the first Authentik login only, by e-mail. That links existing local accounts.
     New people get an account made from the userinfo, already confirmed.
  5. sync_roles() (on flask-login's user_logged_in) adds or removes the Invenio roles listed
     in NMBGMR_AUTHENTIK_ROLE_GROUPS to match the user's Authentik groups (apply_roles()). Roles not listed
     there are never touched, so roles given by hand (`invenio roles add`) stay.

Matching by e-mail trusts Authentik's e-mail address. Turn off "Allow users to change email"
in Authentik (System > Settings). Otherwise someone could set their Authentik e-mail to an
administrator's and sign in as them. See docs/authentik-login.md.

The pure functions (endpoints, account_info, username_from, role_changes) need no Flask or
Invenio and are unit-tested in tests/test_authentik.py.
"""

import re
from urllib.parse import urlsplit

REMOTE_NAME = "authentik"
APP_KEY = "AUTHENTIK_APP_CREDENTIALS"
SCOPES = "openid email profile"
# Session key for the Authentik user seen at login (ID, e-mail, groups), read by
# sync_roles() once the user is known.
_SESSION_GROUPS = "nmbgmr_authentik_groups"
# Session key for the Authentik user ID, read by setup_handler() (first login).
_SESSION_SUB = "nmbgmr_authentik_sub"

# invenio-accounts' default ACCOUNTS_USERNAME_REGEX: a letter, then 2-255 of [A-Za-z0-9-_].
_USERNAME_OK = re.compile(r"^[a-zA-Z][a-zA-Z0-9-_]{2,255}$")


class AuthentikConfigError(ValueError):
    """The Authentik settings can't describe a working login."""


# ----------------------------------------------------------------- pure helpers


def endpoints(issuer):
    """Authentik's OpenID endpoints from the application's issuer URL.

    The issuer is what Authentik shows as "OpenID Configuration Issuer" on the provider:
    https://<host>/application/o/<application-slug>/. The authorize, token and userinfo
    endpoints are shared by every application on the host; end-session is per application.
    """
    issuer = (issuer or "").strip()
    parts = urlsplit(issuer)
    m = re.fullmatch(r"(.*)/application/o/([^/]+)/?", parts.path)
    if parts.scheme not in ("https", "http") or not parts.netloc or not m:
        raise AuthentikConfigError(
            f"Authentik issuer {issuer!r} is not https://<host>/application/o/<slug>/"
        )
    base = f"{parts.scheme}://{parts.netloc}{m.group(1)}/application/o/"
    return {
        "issuer": f"{base}{m.group(2)}/",
        "base_url": base,
        "authorize_url": f"{base}authorize/",
        "access_token_url": f"{base}token/",
        "userinfo_url": f"{base}userinfo/",
        "end_session_url": f"{base}{m.group(2)}/end-session/",
    }


def username_from(userinfo):
    """An Invenio username from Authentik's claims, or None when none fits.

    Invenio usernames are a letter followed by letters, digits, "-" and "_" (3-256
    characters). "jake.ross" becomes "jake-ross"; an e-mail-style "jross@nmt.edu" becomes
    "jross". With no usable claim, the user picks a username on Invenio's sign-up form.
    """
    for claim in ("preferred_username", "nickname"):
        raw = (userinfo.get(claim) or "").strip()
        if not raw:
            continue
        raw = raw.split("@", 1)[0]
        name = re.sub(r"[^A-Za-z0-9_-]+", "-", raw).strip("-_")
        name = re.sub(r"^[^A-Za-z]+", "", name)[:256]
        if _USERNAME_OK.match(name):
            return name
    return None


def account_info(userinfo, remote_name=REMOTE_NAME):
    """invenio-oauthclient's account info from Authentik's userinfo response.

    The Authentik user ID ("sub") is the external ID that links the Invenio account. E-mail
    is required: Invenio accounts are keyed on it, and the e-mail scope must be granted.
    """
    sub = userinfo.get("sub")
    email = (userinfo.get("email") or "").strip()
    if not sub:
        raise AuthentikConfigError("Authentik's userinfo has no 'sub'")
    if not email:
        raise AuthentikConfigError(
            "Authentik's userinfo has no 'email': give the provider the 'email' scope mapping"
        )
    profile = {"full_name": (userinfo.get("name") or "").strip() or None}
    username = username_from(userinfo)
    if username:
        profile["username"] = username
    return {
        "user": {"active": True, "email": email, "profile": profile},
        "external_id": str(sub),
        "external_method": remote_name,
    }


def groups_from(userinfo):
    """Authentik group names from userinfo (the "profile" scope sends them as "groups")."""
    groups = userinfo.get("groups") or []
    if isinstance(groups, str):
        groups = [groups]
    return {str(g) for g in groups}


def role_changes(role_groups, user_groups, current_roles):
    """Roles to add and roles to remove so the user's managed roles match their groups.

    role_groups:   {invenio role: Authentik group name or list of names}. Only these roles
                   are managed; a role is granted when the user is in any of its groups.
    user_groups:   the user's Authentik group names.
    current_roles: the names of the Invenio roles the user has now.

    Returns (to_add, to_remove), both sorted lists of role names.
    """
    user_groups = set(user_groups)
    current_roles = set(current_roles)
    wanted, managed = set(), set()
    for role, groups in (role_groups or {}).items():
        groups = {groups} if isinstance(groups, str) else set(groups)
        managed.add(role)
        if groups & user_groups:
            wanted.add(role)
    return sorted(wanted - current_roles), sorted((managed - wanted) & current_roles)


# --------------------------------------------------------------- Invenio wiring


def remote_app(issuer, title="NMBGMR staff login", single_logout=False):
    """The OAUTHCLIENT_REMOTE_APPS entry for Authentik (invenio.cfg)."""
    from invenio_oauthclient.contrib.settings import OAuthSettingsHelper

    urls = endpoints(issuer)

    class _Helper(OAuthSettingsHelper):
        def get_handlers(self):
            return {
                "authorized_handler": "invenio_oauthclient.handlers:authorized_signup_handler",
                "disconnect_handler": "nmbgmr_site.authentik:disconnect_handler",
                "signup_handler": {
                    "info": "nmbgmr_site.authentik:info_handler",
                    "setup": "nmbgmr_site.authentik:setup_handler",
                    "view": "invenio_oauthclient.handlers:signup_handler",
                },
            }

    helper = _Helper(
        title=title,
        description="Sign in with your Bureau account (Authentik).",
        base_url=urls["base_url"],
        app_key=APP_KEY,
        request_token_params={"scope": SCOPES},
        access_token_url=urls["access_token_url"],
        authorize_url=urls["authorize_url"],
        # The name and username come from Authentik; e-mail too (Invenio's default).
        precedence_mask={
            "email": True,
            "password": False,
            "profile": {"username": False, "full_name": True},
        },
        signup_options={"auto_confirm": True, "send_register_msg": False},
        # Log out of Authentik too (ends the SSO session for every application).
        logout_url=urls["end_session_url"] if single_logout else None,
    )
    return helper.remote_app


def _userinfo(remote):
    from flask import current_app
    from invenio_oauthclient.errors import OAuthError

    url = endpoints(current_app.config["NMBGMR_AUTHENTIK_ISSUER"])["userinfo_url"]
    resp = remote.get(url)
    if resp.status != 200 or not isinstance(resp.data, dict):
        raise OAuthError(f"Authentik userinfo answered {resp.status}", remote)
    return resp.data


def info_handler(remote, resp):
    """signup_handler "info": the account info, and the groups for the role sync.

    Signing in: the groups wait in the session for sync_roles(), which runs once
    invenio-oauthclient has found or created the user and logged them in. Already signed in
    (Linked accounts > Connect): nobody logs in, so the roles are synced here, on the account
    Authentik is being connected to.
    """
    from flask import session
    from flask_login import current_user

    userinfo = _userinfo(remote)
    info = account_info(userinfo, remote.name)
    groups = sorted(groups_from(userinfo))
    session[_SESSION_SUB] = info["external_id"]
    if current_user.is_authenticated:
        session.pop(_SESSION_GROUPS, None)
        apply_roles(current_user._get_current_object(), groups)
    else:
        session[_SESSION_GROUPS] = {
            "sub": info["external_id"],
            "email": info["user"]["email"],
            "groups": groups,
        }
    return info


def setup_handler(remote, token, resp):
    """signup_handler "setup" (first login with Authentik): link the Authentik ID."""
    from flask import session
    from invenio_db import db
    from invenio_oauthclient.oauth import oauth_link_external_id

    sub = session.pop(_SESSION_SUB, None) or str(_userinfo(remote)["sub"])
    with db.session.begin_nested():
        token.remote_account.extra_data = {"sub": sub}
        oauth_link_external_id(
            token.remote_account.user, {"id": sub, "method": remote.name}
        )


def disconnect_handler(remote, *args, **kwargs):
    """Unlink Authentik from the account (Linked accounts > Disconnect)."""
    from flask import current_app, redirect, url_for
    from flask_login import current_user
    from invenio_db import db
    from invenio_oauthclient.handlers.utils import require_more_than_one_external_account
    from invenio_oauthclient.models import RemoteAccount
    from invenio_oauthclient.oauth import oauth_unlink_external_id

    @require_more_than_one_external_account
    def _disconnect(remote, *args, **kwargs):
        if not current_user.is_authenticated:
            return current_app.login_manager.unauthorized()
        account = RemoteAccount.get(
            user_id=current_user.get_id(), client_id=remote.consumer_key
        )
        if account is None:
            return
        sub = (account.extra_data or {}).get("sub")
        if sub:
            oauth_unlink_external_id({"id": sub, "method": remote.name})
        with db.session.begin_nested():
            account.delete()

    _disconnect(remote, *args, **kwargs)
    return redirect(url_for("invenio_oauthclient_settings.index"))


def sync_roles(sender, user):
    """flask-login user_logged_in: sync the roles after a login through Authentik.

    info_handler() left the Authentik user's ID, e-mail and groups in the session. They are
    applied only to the user they describe (same e-mail, or already linked to that Authentik
    ID): if an Authentik login was abandoned half-way, a later password login doesn't pick
    up its groups.
    """
    from flask import session
    from invenio_accounts.models import UserIdentity

    seen = session.pop(_SESSION_GROUPS, None)
    if not isinstance(seen, dict):
        return
    same_email = (user.email or "").lower() == (seen.get("email") or "").lower()
    if not same_email:
        linked = UserIdentity.get_user(REMOTE_NAME, seen.get("sub"))
        if linked is None or linked.id != user.id:
            return
    apply_roles(user, seen.get("groups") or [])


def apply_roles(user, groups):
    """Add or remove the roles in NMBGMR_AUTHENTIK_ROLE_GROUPS to match the groups.

    A listed role that doesn't exist in Invenio is skipped with a warning; create it with
    `invenio roles create`. The OAuth callback commits the database session afterwards.
    """
    from flask import current_app
    from invenio_accounts.proxies import current_datastore

    role_groups = current_app.config.get("NMBGMR_AUTHENTIK_ROLE_GROUPS") or {}
    to_add, to_remove = role_changes(role_groups, groups, (r.name for r in user.roles))
    added = []
    for name in to_add:
        role = current_datastore.find_role(name)
        if role is None:
            current_app.logger.warning(
                "Authentik role sync: Invenio role %r does not exist; not granted", name
            )
            continue
        current_datastore.add_role_to_user(user, role)
        added.append(name)
    for name in to_remove:
        current_datastore.remove_role_from_user(user, name)
    if added or to_remove:
        current_app.logger.info(
            "Authentik role sync for user %s: added %s, removed %s", user.id, added, to_remove
        )


def install(app):
    """Connect sync_roles() when the Authentik login is configured (views.finalize_app)."""
    if REMOTE_NAME not in (app.config.get("OAUTHCLIENT_REMOTE_APPS") or {}):
        return
    from flask_login import user_logged_in

    user_logged_in.connect(sync_roles, app)
