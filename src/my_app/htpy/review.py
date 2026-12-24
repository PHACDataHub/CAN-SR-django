from django.db.models import Count, OuterRef, Q, Subquery
from django.db.models.functions import Coalesce

import htpy as h

from my_app.models import (
    Citation,
    CitationDataset,
    ImportRequest,
    ProspectiveCitation,
)
from my_app.tables.components import TableNavigation
from shortcuts import BasePageTemplate, GenericFormWithContainer
from shortcuts import breadcrumbs as bc
from shortcuts import get_request, reverse, tdt, test_rule


class ReviewListPage(BasePageTemplate):
    def content(self):
        reviews = self.context["object_list"]

        return [
            h.h1[tdt("Systematic review list")],
            h.div(".mb-3")[
                h.a(
                    href=reverse("create_review"),
                    class_="btn btn-primary",
                )[tdt("Create systematic review")],
            ],
            (
                h.p(".text-muted")[tdt("No systematic reviews yet.")]
                if not reviews
                else h.ul[
                    [
                        h.li[
                            h.a(
                                href=reverse(
                                    "review_detail",
                                    args=[review.id],
                                )
                            )[review.title]
                        ]
                        for review in reviews
                    ]
                ]
            ),
        ]


class ReviewCreatePage(BasePageTemplate):

    def content(self):
        return [
            h.h1[tdt("Create systematic review")],
            GenericFormWithContainer(
                self.context["form"],
            ),
        ]


class ReviewEditPage(BasePageTemplate):
    def content(self):
        review = self.context.get("object")
        return [
            bc.BreadcrumbTrailForReview(review)[
                bc.BreadcrumbItem(label=tdt("Edit"))
            ],
            h.h1[tdt("Edit review")],
            GenericFormWithContainer(
                self.context["form"],
            ),
            h.button(
                ".btn.btn-secondary.mt-3",
                type="button",
                hx_get=reverse("clone_review", args=[review.id]),
                hx_target="#modal-slot",
                hx_swap="innerHTML",
            )[tdt("Clone review")],
            (
                h.details(".border.border-danger.rounded.p-3.mt-5")[
                    h.summary(".text-danger.fw-semibold")[tdt("Danger zone")],
                    h.p(".mt-3")[
                        tdt(
                            "Permanently hard-delete this review and all of its related data."
                        )
                    ],
                    h.button(
                        ".btn.btn-danger",
                        type="button",
                        hx_get=reverse("hard_delete_review", args=[review.id]),
                        hx_target="#modal-slot",
                        hx_swap="innerHTML",
                    )[tdt("Hard-delete review")],
                ]
                if test_rule(
                    "can_hard_delete_review", get_request().user, review
                )
                else None
            ),
        ]


class ReviewDetailPage(BasePageTemplate):
    def build_stage_card(self, title, description, action, extra=None):
        return h.div(".card.h-100.shadow-sm")[
            h.div(".card-body")[
                h.div(".row.align-items-center.g-3")[
                    h.div(".col-sm")[
                        h.h3(".h5.card-title.mb-1")[title],
                        h.div(".card-text.text-muted.mb-0")[description],
                    ],
                    h.div(".col-auto.d-flex.align-items-center")[action,],
                ],
                extra,
            ]
        ]

    def content(self):
        review = self.context["object"]
        dataset = getattr(review, "citation_dataset", None)

        screening_text = tdt(
            "Select which columns to include, identify L1/L2 criteria, and define parameters for extraction"
        )
        if dataset:
            screening_criteria_card = self.build_stage_card(
                tdt("Configure screening criteria"),
                screening_text,
                h.a(
                    href=reverse("screening_criteria", args=[review.id]),
                    class_="btn btn-primary",
                )[tdt("Open")],
            )
        else:
            screening_criteria_card = self.build_stage_card(
                tdt("Configure screening criteria"),
                h.div[
                    screening_text,
                    h.p(".fw-bold")[
                        tdt(
                            " You need to upload a dataset before you can configure screening criteria."
                        )
                    ],
                ],
                h.a(
                    href="#",
                    class_="btn btn-secondary disabled",
                    aria_disabled="true",
                    tabindex="-1",
                )[tdt("Open")],
            )

        return [
            bc.BreadcrumbTrailForReview(review),
            (
                h.div(".alert.alert-warning", role="alert")[
                    tdt("This review is archived.")
                ]
                if review.is_deleted
                else None
            ),
            h.h1[review.title],
            h.p(".text-muted.fs-5")[review.description],
            h.p[
                h.a(href=reverse("cancel_review_tasks", args=[review.id]))[
                    tdt("Cancel tasks for this review")
                ],
            ],
            h.div(".d-grid.gap-3.mb-4")[
                h.div[
                    self.build_stage_card(
                        tdt("Database Search"),
                        tdt("Select database and define search criteria"),
                        h.a(
                            href="#",
                            class_="btn btn-secondary disabled",
                            aria_disabled="true",
                            tabindex="-1",
                        )[tdt("Coming soon")],
                    )
                ],
                h.div[self._build_dataset_stage_card(review),],
                h.div[screening_criteria_card],
                h.div[
                    self.build_stage_card(
                        tdt("Title and abstract screening"),
                        tdt(
                            "Screen titles and abstracts to identify potentially eligible studies"
                        ),
                        h.a(
                            href=reverse(
                                "l1_citations_list", args=[review.id]
                            ),
                            class_="btn btn-primary",
                        )[tdt("L1 screening")],
                    )
                ],
                h.div[
                    self.build_stage_card(
                        tdt("Full text review"),
                        tdt(
                            "Review full text articles and make inclusion/exclusion decisions"
                        ),
                        h.a(
                            href=reverse(
                                "l2_citations_list", args=[review.id]
                            ),
                            class_="btn btn-primary",
                        )[tdt("L2 screening")],
                    )
                ],
                h.div[
                    self.build_stage_card(
                        tdt("Extraction"),
                        tdt(
                            "Extract outcome and study parameters for included studies"
                        ),
                        h.a(
                            href=reverse(
                                "parameter_extraction_citations_list",
                                args=[review.id],
                            ),
                            class_="btn btn-primary",
                        )[tdt("Parameter extraction")],
                    )
                ],
            ],
            h.div(".d-flex.gap-2.justify-content-end")[
                h.a(
                    href=reverse("edit_review", args=[review.id]),
                    class_="btn btn-primary",
                )[tdt("Edit review")],
            ],
            TableNavigation(review),
        ]

    def _build_dataset_stage_card(self, review):
        try:
            dataset = review.citation_dataset
        except CitationDataset.DoesNotExist:
            return self.build_stage_card(
                tdt("Import references and criteria"),
                tdt("Upload citation files"),
                h.a(
                    href=reverse("citation_upload", args=[review.id]),
                    class_="btn btn-primary",
                )[tdt("Upload dataset")],
            )

        imported_counts = (
            Citation.objects.filter(request_id=OuterRef("pk"))
            .order_by()
            .values("request_id")
            .annotate(total=Count("pk"))
            .values("total")
        )
        imports = list(
            ImportRequest.objects.filter(review=review)
            .exclude(filename="")
            .annotate(
                staged_count=Count("prospective_citations"),
                duplicate_count=Count(
                    "prospective_citations",
                    filter=Q(
                        prospective_citations__decision=ProspectiveCitation.Decision.DUPLICATE
                    )
                    | Q(
                        prospective_citations__is_machine_identified_duplicate=True,
                        prospective_citations__decision__isnull=True,
                    ),
                ),
                imported_count=Coalesce(Subquery(imported_counts), 0),
            )
            .order_by("-created_at", "-id")
        )
        import_links = None
        if imports:
            import_links = h.details(".mt-3", open=True)[
                h.summary[
                    tdt("Citation imports ({count})").format(
                        count=len(imports)
                    )
                ],
                h.ul(".mb-0")[
                    [
                        h.li[
                            h.a(
                                href=reverse(
                                    "citation_import_detail",
                                    args=[review.id, batch.id],
                                )
                            )[batch.filename],
                            " · ",
                            self._import_status(batch),
                            " · ",
                            batch.created_at.strftime("%Y-%m-%d %H:%M"),
                        ]
                        for batch in imports
                    ]
                ],
            ]
        return self.build_stage_card(
            tdt("Import references and criteria"),
            tdt(
                "Upload citation files, define eligibility criteria and review settings"
            ),
            h.div(".d-flex.gap-2")[
                [
                    h.a(
                        href=reverse("citation_upload", args=[review.id]),
                        class_="btn btn-primary",
                    )[tdt("Upload more citations")],
                    h.a(
                        href=reverse(
                            "citation_dataset_detail", args=[review.id]
                        ),
                        class_="btn btn-success",
                    )[f"✓ ", tdt("View dataset")],
                ]
            ],
            extra=h.div("#citation-imports")[
                h.p(".mt-3.mb-0")[
                    tdt("Citations currently in the dataset: {count}").format(
                        count=dataset.rows.count()
                    )
                ],
                import_links,
            ],
        )

    def _import_status(self, batch):
        if batch.status == ImportRequest.Status.IMPORTED:
            return tdt(
                "Imported · In dataset: {imported} · Confirmed duplicates: {duplicates}"
            ).format(
                imported=batch.imported_count,
                duplicates=batch.duplicate_count,
            )
        return tdt("Not imported · {status} · {staged} staged").format(
            status=batch.get_status_display(), staged=batch.staged_count
        )
