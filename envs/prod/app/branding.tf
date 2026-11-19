# NMBGMR site branding without rebuilding the Invenio image.
#
# Invenio loads Jinja templates from <instance-path>/templates/ before the packaged ones,
# so the templates in branding/templates/ are mounted at
# /opt/invenio/var/instance/templates/nmbgmr/ and selected with INVENIO_THEME_* settings
# (see local.branding_config). They extend the stock InvenioRDM templates and override only
# the brand, front-page and footer blocks; styles are inlined from branding/templates/styles.html.
#
# nginx serves /static from the image's built assets, so logos can't be added there; they
# are inlined as base64 data URIs via the generated nmbgmr/<image>.b64 includes.
#
# For full theming (LESS variables, compiled CSS, static files), build a custom instance
# image with invenio-cli instead.

locals {
  branding_dir = "${path.module}/branding"

  # Third-party JS/CSS inlined by templates; wrapped in raw blocks so Jinja never parses them.
  branding_vendor = {
    "leaflet.js.html"  = "${local.branding_dir}/vendor/leaflet-1.9.4/leaflet.js"
    "leaflet.css.html" = "${local.branding_dir}/vendor/leaflet-1.9.4/leaflet.css"
  }

  branding_files = merge(
    { for f in fileset("${local.branding_dir}/templates", "*.html") :
    f => file("${local.branding_dir}/templates/${f}") },
    { for k, path in local.branding_vendor :
    k => "{% raw %}${file(path)}{% endraw %}" },
    { for f in fileset("${local.branding_dir}/images", "*.png") :
    "${f}.b64" => filebase64("${local.branding_dir}/images/${f}") },
  )

  branding_config = {
    INVENIO_THEME_SITENAME           = var.site_name
    INVENIO_THEME_FRONTPAGE_TITLE    = var.frontpage_title
    INVENIO_THEME_HEADER_TEMPLATE    = "nmbgmr/header.html"
    INVENIO_THEME_FRONTPAGE_TEMPLATE = "nmbgmr/frontpage.html"
    INVENIO_THEME_FOOTER_TEMPLATE    = "nmbgmr/footer.html"
  }
}

resource "kubernetes_config_map_v1" "branding" {
  metadata {
    name      = "invenio-branding"
    namespace = kubernetes_namespace_v1.invenio.metadata[0].name
  }

  data = local.branding_files
}
