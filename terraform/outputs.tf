output "agent_service_account" {
  value = google_service_account.agent.email
}

output "staging_bucket" {
  value = "gs://${google_storage_bucket.staging.name}"
}

output "secret_id" {
  value = google_secret_manager_secret.approval_webhook_token.secret_id
}
