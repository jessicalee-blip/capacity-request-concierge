terraform {
  required_version = ">= 1.6"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = ">= 6.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

locals {
  services = [
    "aiplatform.googleapis.com",
    "secretmanager.googleapis.com",
    "cloudtrace.googleapis.com",
    "logging.googleapis.com",
    "storage.googleapis.com",
    "iam.googleapis.com",
  ]
  agent_roles = [
    "roles/aiplatform.user",
    "roles/secretmanager.secretAccessor",
    "roles/cloudtrace.agent",
    "roles/logging.logWriter",
  ]
}

resource "google_project_service" "apis" {
  for_each           = toset(local.services)
  service            = each.value
  disable_on_destroy = false
}

# Least-privilege identity the deployed agent runs as.
resource "google_service_account" "agent" {
  account_id   = "capacity-concierge-agent"
  display_name = "Capacity Concierge agent runtime"
  depends_on   = [google_project_service.apis]
}

resource "google_project_iam_member" "agent_roles" {
  for_each = toset(local.agent_roles)
  project  = var.project_id
  role     = each.value
  member   = "serviceAccount:${google_service_account.agent.email}"
}

# Staging bucket used by `adk deploy agent_engine`.
resource "google_storage_bucket" "staging" {
  name                        = "${var.project_id}-capacity-concierge-staging"
  location                    = var.region
  uniform_bucket_level_access = true
  force_destroy               = true
  depends_on                  = [google_project_service.apis]
}

# Secret container only. Add the value out-of-band so it never lands in state:
#   printf '%s' "$TOKEN" | gcloud secrets versions add approval-webhook-token --data-file=-
resource "google_secret_manager_secret" "approval_webhook_token" {
  secret_id = "approval-webhook-token"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}
