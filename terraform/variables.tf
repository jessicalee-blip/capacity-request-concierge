variable "project_id" {
  description = "GCP project to deploy into (e.g. your sandbox project)."
  type        = string
}

variable "region" {
  description = "Region for Vertex AI Agent Runtime and the staging bucket."
  type        = string
  default     = "us-central1"
}
