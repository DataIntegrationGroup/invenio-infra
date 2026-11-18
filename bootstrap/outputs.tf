output "state_bucket" {
  description = "Use this as the `bucket` in each stack's backend config."
  value       = google_storage_bucket.tfstate.name
}
