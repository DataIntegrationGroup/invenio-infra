output "url" {
  value = "https://${local.platform.hostname}"
}

output "namespace" {
  value = kubernetes_namespace_v1.invenio.metadata[0].name
}

# The deploy workflow reads this to redeploy the running image when image/ did not change.
output "image_tag" {
  value = var.image_tag
}
