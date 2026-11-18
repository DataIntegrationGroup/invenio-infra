output "instance_name" {
  value = google_sql_database_instance.this.name
}

output "private_ip" {
  value = google_sql_database_instance.this.private_ip_address
}

output "database_name" {
  value = google_sql_database.invenio.name
}

output "user_name" {
  value = google_sql_user.invenio.name
}

output "password_secret_id" {
  description = "Secret Manager secret holding the Invenio DB password."
  value       = google_secret_manager_secret.db_password.secret_id
}
