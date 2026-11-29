variable "state_bucket" {
  description = "Terraform state bucket (same one passed via backend.hcl)."
  type        = string
}

variable "namespace" {
  type    = string
  default = "invenio"
}

variable "chart_version" {
  description = "helm-invenio chart version (https://github.com/inveniosoftware/helm-invenio)."
  type        = string
  default     = "0.15.0"
}

variable "image_tag" {
  description = "Tag of the NMBGMR instance image in Artifact Registry, as printed by scripts/build_image.sh."
  type        = string
  default     = ""
}

variable "image" {
  description = <<-EOT
    Override the instance image entirely (e.g. the upstream demo image:
    { registry = "ghcr.io/inveniosoftware", repository = "demo-inveniordm/demo-inveniordm", tag = "14.1.0" }).
    Leave null to use the NMBGMR image from Artifact Registry with image_tag.
  EOT
  type = object({
    registry   = string
    repository = string
    tag        = string
  })
  default = null
}

variable "invenio_init" {
  description = "Run the chart's init job (DB tables, indices, files location, admin role). It is a Helm post-install hook, so it only runs on a fresh install of the release, never on upgrades."
  type        = bool
  default     = false
}

variable "api_docs_path" {
  description = "Path on this site that the bare /api URL redirects to."
  type        = string
  default     = "/help/api"
}

variable "contact_email" {
  description = "Repository contact address shown to OAI-PMH harvesters (Identify/adminEmail). Empty keeps Invenio's placeholder."
  type        = string
  default     = "data-services-nmbg@nmt.edu"
}

variable "posthog_api_key" {
  description = "PostHog project API key (phc_...) for web analytics. Public by design (it can only send events). Empty disables analytics."
  type        = string
  default     = ""
}

variable "posthog_host" {
  description = "PostHog ingestion host. The image's CSP allows the US cloud; using the EU cloud also needs the CSP hosts in image/invenio.cfg changed."
  type        = string
  default     = "https://us.i.posthog.com"
}

variable "ask_enabled" {
  description = "\"Ask the library\" (/ask): Gemini on Vertex AI answers questions from the publications. Enables the Vertex AI API and lets the Invenio pods call it."
  type        = bool
  default     = true
}

variable "ask_models" {
  description = "Gemini model IDs to try in order (the first one the project can use is kept). Empty uses the image's list (invenio.cfg NMBGMR_ASK_MODELS)."
  type        = list(string)
  default     = []
}

variable "ask_daily_limit" {
  description = "Questions per day for the whole site (cost guard)."
  type        = number
  default     = 500
}

variable "lightspeed_enabled" {
  description = "Bookstore admin page (/nmbgmr/lightspeed): administrators register publications for sale in Lightspeed Retail (R-Series). Creates the two Secret Manager secrets in lightspeed.tf and lets the Invenio pods use them."
  type        = bool
  default     = false
}

variable "lightspeed_demo" {
  description = "With lightspeed_enabled: run the bookstore pages against a stand-in Lightspeed inside the site (no account, client ID or secrets; nothing sent to Lightspeed). Items linked in demo mode are marked and replaced once it is off."
  type        = bool
  default     = false
}

variable "lightspeed_client_id" {
  description = "Client ID of the Lightspeed R-Series API client registered for this site (its redirect URI is https://<hostname>/nmbgmr/lightspeed/callback)."
  type        = string
  default     = ""
}

variable "lightspeed_account_id" {
  description = "Lightspeed account ID. Empty: discovered after connecting (when the login has exactly one account)."
  type        = string
  default     = ""
}

variable "lightspeed_category_id" {
  description = "Lightspeed category ID for new items (e.g. the bookstore's \"Maps\" category). Empty leaves them uncategorized."
  type        = string
  default     = ""
}

variable "lightspeed_item_url" {
  description = "Back-office link for an item, with {item_id}, e.g. \"https://us.merchantos.com/?name=item.views.item&form_name=view&id={item_id}\". Empty: no link."
  type        = string
  default     = ""
}

variable "authentik_issuer" {
  description = "\"Log in with Authentik\": the Authentik OAuth2/OpenID provider's issuer, https://<host>/application/o/<slug>/. Empty turns the Authentik login off (authentik.tf)."
  type        = string
  default     = ""
}

variable "authentik_client_id" {
  description = "Client ID of the Authentik OAuth2/OpenID provider (confidential client, redirect URI https://<hostname>/oauth/authorized/authentik/)."
  type        = string
  default     = ""
}

variable "authentik_client_secret_id" {
  description = "Secret Manager secret holding the provider's client secret (created with gcloud, see authentik.tf)."
  type        = string
  default     = "authentik-client-secret"
}

variable "authentik_single_logout" {
  description = "Logging out of the repository also ends the Authentik session (and so every other application signed in through it)."
  type        = bool
  default     = false
}

variable "authentik_local_login" {
  description = "Keep the e-mail/password login next to Authentik. false: Authentik only (the login page redirects there; no self sign-up or password reset). Keep true until an administrator has signed in through Authentik."
  type        = bool
  default     = true
}

variable "authentik_role_groups" {
  description = "Invenio roles kept in step with Authentik groups at each Authentik login: {\"<invenio role>\" = [\"<Authentik group>\", ...]}. Only roles listed are added or removed; the role must exist in Invenio."
  type        = map(list(string))
  default     = { admin = ["Invenio.Admin"] }
}
