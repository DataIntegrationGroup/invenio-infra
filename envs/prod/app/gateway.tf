# Global external Application Load Balancer via the GKE Gateway controller,
# using the static IP and Certificate Manager map from the platform stack.

resource "kubernetes_manifest" "gateway" {
  manifest = {
    apiVersion = "gateway.networking.k8s.io/v1"
    kind       = "Gateway"
    metadata = {
      name      = "invenio"
      namespace = kubernetes_namespace_v1.invenio.metadata[0].name
      annotations = {
        "networking.gke.io/certmap" = local.platform.certificate_map_name
      }
    }
    spec = {
      gatewayClassName = "gke-l7-global-external-managed"
      addresses = [{
        type  = "NamedAddress"
        value = local.platform.ingress_ip_name
      }]
      listeners = [
        {
          name     = "https"
          protocol = "HTTPS"
          port     = 443
        },
        {
          name     = "http"
          protocol = "HTTP"
          port     = 80
        },
      ]
    }
  }
}

resource "kubernetes_manifest" "route_https" {
  manifest = {
    apiVersion = "gateway.networking.k8s.io/v1"
    kind       = "HTTPRoute"
    metadata = {
      name      = "invenio"
      namespace = kubernetes_namespace_v1.invenio.metadata[0].name
    }
    spec = {
      parentRefs = [{ name = "invenio", sectionName = "https" }]
      hostnames  = [local.platform.hostname]
      rules = [
        {
          # InvenioRDM has nothing at the bare /api path (it 404s); send people to the
          # site's "API & data access" page (a static page from image/app_data/pages).
          # Exact matches win over the catch-all rule below, so /api/records etc. are
          # unaffected.
          matches = [
            { path = { type = "Exact", value = "/api" } },
            { path = { type = "Exact", value = "/api/" } },
          ]
          filters = [{
            type = "RequestRedirect"
            requestRedirect = {
              path       = { type = "ReplaceFullPath", replaceFullPath = var.api_docs_path }
              statusCode = 302
            }
          }]
        },
        {
          backendRefs = [{ name = "invenio-web", port = 80 }]
        },
      ]
    }
  }

  depends_on = [kubernetes_manifest.gateway, helm_release.invenio]
}

resource "kubernetes_manifest" "route_http_redirect" {
  manifest = {
    apiVersion = "gateway.networking.k8s.io/v1"
    kind       = "HTTPRoute"
    metadata = {
      name      = "invenio-http-redirect"
      namespace = kubernetes_namespace_v1.invenio.metadata[0].name
    }
    spec = {
      parentRefs = [{ name = "invenio", sectionName = "http" }]
      hostnames  = [local.platform.hostname]
      rules = [{
        filters = [{
          type = "RequestRedirect"
          requestRedirect = {
            scheme     = "https"
            statusCode = 301
          }
        }]
      }]
    }
  }

  depends_on = [kubernetes_manifest.gateway]
}

# Invenio rejects requests whose Host isn't trusted, so the LB health check
# must send the real hostname.
resource "kubernetes_manifest" "healthcheck" {
  manifest = {
    apiVersion = "networking.gke.io/v1"
    kind       = "HealthCheckPolicy"
    metadata = {
      name      = "invenio-web"
      namespace = kubernetes_namespace_v1.invenio.metadata[0].name
    }
    spec = {
      default = {
        config = {
          type = "HTTP"
          httpHealthCheck = {
            requestPath = "/ping"
            host        = local.platform.hostname
          }
        }
      }
      targetRef = {
        group = ""
        kind  = "Service"
        name  = "invenio-web"
      }
    }
  }

  depends_on = [helm_release.invenio]
}

# The load balancer gives a request 30 s by default; "Ask the library" (two Gemini calls
# plus the search) can take longer, so allow 120 s.
resource "kubernetes_manifest" "backend_timeout" {
  manifest = {
    apiVersion = "networking.gke.io/v1"
    kind       = "GCPBackendPolicy"
    metadata = {
      name      = "invenio-web"
      namespace = kubernetes_namespace_v1.invenio.metadata[0].name
    }
    spec = {
      default = {
        timeoutSec = 120
      }
      targetRef = {
        group = ""
        kind  = "Service"
        name  = "invenio-web"
      }
    }
  }

  depends_on = [helm_release.invenio]
}
