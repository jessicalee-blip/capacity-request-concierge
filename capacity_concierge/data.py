"""Synthetic, in-memory data for the Capacity Request Concierge.

EVERYTHING in this file is fictional. "Acme Widgets" is a made-up company,
and the projects, regions, quotas and people below do not correspond to any
real customer, Google system, or production workload.
"""

from __future__ import annotations

# Fictional projects owned by the fictional company "Acme Widgets".
PROJECTS: dict[str, dict] = {
    "acme-web-prod": {
        "owner_team": "web-platform",
        "cost_center": "CC-1001",
        "environment": "production",
    },
    "acme-data-dev": {
        "owner_team": "data-science",
        "cost_center": "CC-2002",
        "environment": "development",
    },
    "acme-ml-train": {
        "owner_team": "ml-research",
        "cost_center": "CC-3003",
        "environment": "production",
    },
}

# Fictional per-project, per-region quota table: {(project, region, resource): (limit, in_use)}
QUOTAS: dict[tuple[str, str, str], tuple[int, int]] = {
    ("acme-web-prod", "us-central1", "vcpu"): (2000, 1650),
    ("acme-web-prod", "us-east4", "vcpu"): (1000, 200),
    ("acme-data-dev", "us-central1", "vcpu"): (500, 120),
    ("acme-ml-train", "us-central1", "gpu"): (64, 60),
    ("acme-ml-train", "europe-west4", "gpu"): (32, 4),
}

# Fictional regional headroom score (0-100) used to recommend fallback regions.
REGION_HEADROOM: dict[str, dict[str, int]] = {
    "vcpu": {"us-central1": 40, "us-east4": 85, "us-west1": 70, "europe-west4": 65},
    "gpu": {"us-central1": 15, "us-east4": 30, "europe-west4": 75},
}

SUPPORTED_RESOURCES = ("vcpu", "gpu")

# Requests above these sizes always require a human approver.
AUTO_APPROVE_LIMITS = {"vcpu": 100, "gpu": 0}
