from django.conf import settings
from django.db import models

from phac_aspc.django import fields

from shortcuts import tdt


class CitationSource(models.TextChoices):
    PUBMED = "pubmed", tdt("PubMed")
    SCOPUS = "scopus", tdt("Scopus")
    EUROPEPMC = "europepmc", tdt("Europe PMC")
    MANUAL_WEB = "manual_web", tdt("Manual entry")
    MANUAL_CSV = "manual_csv", tdt("Manual file import")


class ImportRequest(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", tdt("Pending")
        RUNNING = "running", tdt("Running")
        READY = "ready", tdt("Ready")
        FAILED = "failed", tdt("Failed")
        IMPORTED = "imported", tdt("Imported")

    review = fields.ForeignKey("Review", on_delete=models.CASCADE)
    dataset = fields.ForeignKey("CitationDataset", on_delete=models.CASCADE)
    search = fields.TextField()
    pubmed = fields.BooleanField(default=False)
    scopus = fields.BooleanField(default=False)
    europepmc = fields.BooleanField(default=False)
    status = fields.CharField(
        max_length=8, choices=Status.choices, default=Status.PENDING
    )
    created_at = fields.DateTimeField(auto_now_add=True)
    updated_at = fields.DateTimeField(auto_now=True)
    requester = fields.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    filename = fields.CharField(max_length=255, blank=True, default="")
    file_columns = models.JSONField(default=list, blank=True)
    file_counts = models.JSONField(default=dict, blank=True)
    match_groups = models.JSONField(default=list, blank=True)
    provider_results = models.JSONField(default=dict, blank=True)


class ProspectiveCitation(models.Model):
    class Decision(models.TextChoices):
        PENDING = "pending", tdt("Needs a decision")
        KEEP = "keep", tdt("Keep for import")
        DUPLICATE = "duplicate", tdt("Marked duplicate")

    decision = fields.CharField(
        max_length=9, choices=Decision.choices, default=Decision.KEEP
    )

    request = fields.ForeignKey(
        ImportRequest,
        on_delete=models.CASCADE,
        related_name="prospective_citations",
    )
    source = fields.CharField(max_length=10, choices=CitationSource.choices)
    external_id = fields.TextField(blank=True, default="")
    title = fields.TextField(blank=True, default="")
    abstract = fields.TextField(blank=True, default="")
    doi = fields.TextField(blank=True, default="")
    data = models.JSONField(default=dict, blank=True)
