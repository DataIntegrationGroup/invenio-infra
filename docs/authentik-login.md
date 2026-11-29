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
# authentik_local_login = true   # keep the e-mail/password form for now
```

Then `scripts/deploy.sh` (or `terraform apply` in `envs/prod/app`; the image must include
this change). The login page shows **NMBGMR staff login** next to the e-mail/password form.

## 4. Switching to Authentik only

After an administrator has signed in through Authentik and still has the admin pages:

```hcl
authentik_local_login = false
```

The login page then redirects straight to Authentik. Sign-up, password reset and change are
off. Local accounts stay and are linked on their owner's first Authentik login (same e-mail).
Personal access tokens (importer, scripts) keep working: they don't use the login.

Optional: `authentik_single_logout = true` makes **Log out** end the Authentik session too.
That signs the person out of every other application using Authentik.

## Not covered

- The REST API still takes Invenio personal access tokens, not Authentik JWTs.
- Profile changes in Authentik (name, username) don't update an existing Invenio profile.
  Only group membership is re-read at each login.
