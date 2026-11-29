# Log in with Authentik

The repository can sign people in through Authentik (OpenID Connect) and keep Invenio roles in
step with Authentik groups. Code: `image/site/nmbgmr_site/authentik.py`. Config:
`image/invenio.cfg` ("Authentik login"). Infrastructure: `envs/prod/app/authentik.tf`.

## 1. Authentik: provider

**Applications > Providers > Create > OAuth2/OpenID Provider**

| Setting | Value |
|---|---|
| Name | `NMBGMR Data Repository` |
| Authentication flow | `default-authentication-flow` (or the one the other Bureau apps use) |
| Authorization flow | `default-provider-authorization-implicit-consent` (staff app: no consent screen) |
| Client type | **Confidential** |
| Client ID | leave the generated value; copy it (Terraform `authentik_client_id`) |
| Client Secret | leave the generated value; copy it into Secret Manager (step 3) |
| Redirect URIs/Origins | **Strict**: `https://<repository-host>/oauth/authorized/authentik/` (the trailing slash matters) |
| Signing Key | `authentik Self-signed Certificate` (or your usual key) |

**Advanced protocol settings**

| Setting | Value |
|---|---|
| Access code validity | `minutes=1` (default) |
| Access token validity | `minutes=5` (default). Invenio uses the token once at login, for userinfo |
| Refresh token validity | default |
| Scopes | `authentik default OAuth Mapping: OpenID 'openid'`, `... 'email'`, `... 'profile'` (the three defaults). `profile` carries the `groups` claim the role sync reads |
| Subject mode | `Based on the User's hashed ID` (default). **Don't change it later**: the subject is what links an Invenio account to an Authentik user, so a new subject unlinks everyone |
| Include claims in id_token | on (default; not used by Invenio) |
| Issuer mode | `Each provider has a different issuer, based on the application slug` (default). The repository finds the endpoints from this issuer |

## 2. Authentik: application, access, groups

**Applications > Applications > Create**

| Setting | Value |
|---|---|
| Name | `NMBGMR Data Repository` |
| Slug | `invenio`. It is part of the issuer: `https://<authentik-host>/application/o/invenio/` |
| Provider | the provider from step 1 |
| Launch URL | `https://<repository-host>/oauth/login/authentik/` |

- **Who may sign in.** Open the application > **Policy / Group / User Bindings** and bind the
  group(s) that may use the repository (e.g. the Bureau staff group). With no bindings, every
  Authentik user can sign in, and gets a plain depositor account.
- **Administrators.** Create the group `Invenio.Admin` and add the repository administrators.
  At each Authentik login, members get the Invenio `admin` role (superuser access) and
  non-members lose it. Change the mapping with `authentik_role_groups`. Only the roles listed
  there are managed; roles given with `invenio roles add` are left alone.
- **E-mail must be trusted.** **System > Settings**: turn off **Allow users to change email**.
  On someone's first Authentik login the repository links them to the existing account with
  the same e-mail. If users could edit their Authentik e-mail, one could claim an
  administrator's account.

The provider's **OpenID Configuration Issuer** (shown on the provider page) is the value for
`authentik_issuer`.

## 3. Secret Manager and Terraform

```bash
printf %s 'CLIENT-SECRET' | gcloud secrets create authentik-client-secret \
  --replication-policy=automatic --data-file=-
```

`envs/prod/app/terraform.tfvars`:

```hcl
authentik_issuer    = "https://<authentik-host>/application/o/invenio/"
authentik_client_id = "<client ID>"
```

Then `scripts/deploy.sh` (or `terraform apply` in `envs/prod/app`).

## 4. Authentik only (the default)

Once `authentik_issuer` is set, Authentik is the only way in:

- `/login` (and the header's **Log in** and **Deposit** links) redirects straight to
  Authentik and keeps `?next=`, so people land back where they started.
- There is no e-mail/password form, self sign-up, password reset or password change
  (`ACCOUNTS_LOCAL_LOGIN_ENABLED = False`, `SECURITY_REGISTERABLE/RECOVERABLE/CHANGEABLE =
  False`). The redirect needs `ACCOUNTS_LOGIN_VIEW_FUNCTION = auto_redirect_login` as well as
  `OAUTHCLIENT_AUTO_REDIRECT_TO_EXTERNAL_LOGIN = True`; the flag alone does nothing.
- Local accounts stay in the database and are linked on their owner's first Authentik login
  (same e-mail). Their passwords are kept but unused; they work again if the form comes back.
- Personal access tokens (importer, scripts) keep working: the API doesn't use the login.

**Way back in.** If Authentik is down or the provider is misconfigured, set
`authentik_local_login = true` and apply: the e-mail/password form comes back next to the
Authentik button. Accounts created through Authentik have no password, so keep at least one
administrator account that has one (any account made with `invenio users create` before the
switch does).

Optional: `authentik_single_logout = true` makes **Log out** end the Authentik session too.
That signs the person out of every other application using Authentik.

## Not covered

- The REST API still takes Invenio personal access tokens, not Authentik JWTs.
- Profile changes in Authentik (name, username) don't update an existing Invenio profile.
  Only group membership is re-read at each login.
