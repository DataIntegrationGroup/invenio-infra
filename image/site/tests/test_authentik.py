"""Tests for nmbgmr_site.authentik's pure helpers (no Invenio, no network).

    cd image/site && python3 -m unittest discover -s tests -v
"""

import unittest

from nmbgmr_site.authentik import (
    AuthentikConfigError,
    account_info,
    endpoints,
    groups_from,
    role_changes,
    username_from,
)


class Endpoints(unittest.TestCase):
    def test_from_issuer(self):
        urls = endpoints("https://auth.example.org/application/o/invenio/")
        self.assertEqual(urls["issuer"], "https://auth.example.org/application/o/invenio/")
        self.assertEqual(urls["authorize_url"], "https://auth.example.org/application/o/authorize/")
        self.assertEqual(urls["access_token_url"], "https://auth.example.org/application/o/token/")
        self.assertEqual(urls["userinfo_url"], "https://auth.example.org/application/o/userinfo/")
        self.assertEqual(
            urls["end_session_url"], "https://auth.example.org/application/o/invenio/end-session/"
        )

    def test_without_trailing_slash_and_under_a_path(self):
        urls = endpoints(" https://example.org/sso/application/o/repo ")
        self.assertEqual(urls["issuer"], "https://example.org/sso/application/o/repo/")
        self.assertEqual(urls["access_token_url"],
                         "https://example.org/sso/application/o/token/")

    def test_rejects_other_urls(self):
        for bad in ("", "auth.example.org", "https://auth.example.org/",
                    "https://auth.example.org/realms/x", "ftp://h/application/o/x/"):
            with self.assertRaises(AuthentikConfigError, msg=bad):
                endpoints(bad)


class Usernames(unittest.TestCase):
    def test_cleans_claims(self):
        cases = {
            "jross": "jross",
            "jake.ross": "jake-ross",
            "jross@nmt.edu": "jross",
            "Jake Ross": "Jake-Ross",
            "  _9lives ": "lives",
            "a_b-c": "a_b-c",
        }
        for raw, want in cases.items():
            self.assertEqual(username_from({"preferred_username": raw}), want, raw)

    def test_none_when_nothing_fits(self):
        self.assertIsNone(username_from({}))
        self.assertIsNone(username_from({"preferred_username": "ab"}))
        self.assertIsNone(username_from({"preferred_username": "123"}))

    def test_falls_back_to_nickname(self):
        self.assertEqual(username_from({"preferred_username": "x", "nickname": "jross"}), "jross")


class AccountInfo(unittest.TestCase):
    def test_maps_userinfo(self):
        info = account_info({
            "sub": "abc123", "email": "jross@nmt.edu", "email_verified": True,
            "name": "Jake Ross", "preferred_username": "jross", "groups": ["Invenio.Admin"],
        })
        self.assertEqual(info, {
            "user": {
                "active": True,
                "email": "jross@nmt.edu",
                "profile": {"full_name": "Jake Ross", "username": "jross"},
            },
            "external_id": "abc123",
            "external_method": "authentik",
        })

    def test_without_username_or_name(self):
        info = account_info({"sub": "s", "email": "a@b.c"})
        self.assertEqual(info["user"]["profile"], {"full_name": None})

    def test_requires_sub_and_email(self):
        with self.assertRaises(AuthentikConfigError):
            account_info({"email": "a@b.c"})
        with self.assertRaises(AuthentikConfigError):
            account_info({"sub": "s", "email": " "})

    def test_groups(self):
        self.assertEqual(groups_from({"groups": ["a", "b"]}), {"a", "b"})
        self.assertEqual(groups_from({"groups": "a"}), {"a"})
        self.assertEqual(groups_from({}), set())


class RoleChanges(unittest.TestCase):
    MAP = {"admin": ["Invenio.Admin"], "curator": ["Pubs", "Invenio.Admin"]}

    def test_grants_from_any_group(self):
        self.assertEqual(role_changes(self.MAP, {"Pubs"}, set()), (["curator"], []))
        self.assertEqual(role_changes(self.MAP, {"Invenio.Admin"}, set()),
                         (["admin", "curator"], []))

    def test_removes_only_managed_roles(self):
        self.assertEqual(role_changes(self.MAP, set(), {"admin", "curator", "other"}),
                         ([], ["admin", "curator"]))

    def test_no_change(self):
        self.assertEqual(role_changes(self.MAP, {"Pubs"}, {"curator", "other"}), ([], []))

    def test_single_group_string_and_empty_map(self):
        self.assertEqual(role_changes({"admin": "G"}, {"G"}, set()), (["admin"], []))
        self.assertEqual(role_changes({}, {"G"}, {"admin"}), ([], []))
        self.assertEqual(role_changes(None, {"G"}, {"admin"}), ([], []))


if __name__ == "__main__":
    unittest.main()
