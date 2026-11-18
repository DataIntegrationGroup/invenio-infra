output "url" {
  value = "https://${local.platform.hostname}"
}

output "namespace" {
  value = kubernetes_namespace_v1.invenio.metadata[0].name
}
