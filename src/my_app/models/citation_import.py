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
    class Deduplication(models.TextChoices):
        AUTOMATIC_AND_MANUAL = "automatic_and_manual", tdt(
            "Pre-mark confident duplicates for exclusion and review suspected duplicates"
        )
        AUTOMATIC_ONLY = "automatic_only", tdt(
            "Pre-mark confident duplicates for exclusion and keep all other rows for import"
        )
        MANUAL_ONLY = "manual_only", tdt(
            "Manually review all detected duplicates, including confident matches"
        )
        SKIP_DEDUPLICATION = "skip_deduplication", tdt(
            "Skip deduplication and import all rows"
        )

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
    deduplication = fields.CharField(
        max_length=32,
        choices=Deduplication.choices,
        default=Deduplication.AUTOMATIC_AND_MANUAL,
    )

    filename = fields.CharField(max_length=255, blank=True, default="")
    file_columns = models.JSONField(default=list, blank=True)
    match_groups = models.JSONField(default=list, blank=True)
    provider_results = models.JSONField(default=dict, blank=True)

    @property
    def removes_confident_duplicates(self):
        return self.deduplication in (
            self.Deduplication.AUTOMATIC_AND_MANUAL,
            self.Deduplication.AUTOMATIC_ONLY,
        )

    @property
    def reviews_possible_duplicates(self):
        return self.deduplication in (
            self.Deduplication.AUTOMATIC_AND_MANUAL,
            self.Deduplication.MANUAL_ONLY,
        )


class ProspectiveCitation(models.Model):
    class Decision(models.TextChoices):
        PENDING = "pending", tdt("Needs a decision")
        KEEP = "keep", tdt("Keep for import")
        DUPLICATE = "duplicate", tdt("Marked duplicate")

    decision = fields.CharField(
        max_length=9, choices=Decision.choices, null=True, blank=True
    )

    is_machine_identified_duplicate = fields.BooleanField(default=False)

    @classmethod
    def resolve_decision(cls, decision, is_machine_identified_duplicate):
        if decision is not None:
            return decision
        if is_machine_identified_duplicate:
            return cls.Decision.DUPLICATE
        return cls.Decision.KEEP

    @property
    def effective_decision(self):
        return self.resolve_decision(
            self.decision, self.is_machine_identified_duplicate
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
