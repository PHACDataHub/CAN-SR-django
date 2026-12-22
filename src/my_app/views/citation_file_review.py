import json
from bisect import bisect_right
from collections import defaultdict

from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count
from django.http import (
    Http404,
    HttpResponse,
    HttpResponseBadRequest,
    HttpResponseRedirect,
)
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.utils.cache import add_never_cache_headers
from django.utils.functional import cached_property

import htpy as h

from proj.htpy.util import static_no_cache

from my_app.models import Citation, ImportRequest, ProspectiveCitation
from my_app.router import route
from my_app.services.file_citation_import import confirm_file_import
from my_app.views.view_utils import MustAccessReviewMixin
from shortcuts import BasePageTemplate, HtpyTemplateMixin
from shortcuts import breadcrumbs as bc
from shortcuts import messages, reverse, tdt

Status = ImportRequest.Status
Decision = ProspectiveCitation.Decision
GROUPS_PER_PAGE = 2


def ImportBreadcrumbs(review, batch, reviewing=False):
    if reviewing:
        return bc.BreadcrumbTrailForReview(review)[
            bc.BreadcrumbItem(label=batch.filename, href=detail_url(batch)),
            bc.BreadcrumbItem(label=tdt("Review duplicates")),
        ]
    return bc.BreadcrumbTrailForReview(review)[
        bc.BreadcrumbItem(label=batch.filename)
    ]


def detail_url(batch):
    return reverse("citation_import_detail", args=[batch.review_id, batch.pk])


def review_url(batch):
    return reverse("citation_import_review", args=[batch.review_id, batch.pk])


def CsrfInput(request):
    return h.input(
        type="hidden", name="csrfmiddlewaretoken", value=get_token(request)
    )


def decision_counts(batch):
    return dict(
        batch.prospective_citations.order_by()
        .values("decision")
        .annotate(total=Count("id"))
        .values_list("decision", "total")
    )


def ImportCounts(batch, decisions):
    counts = batch.file_counts
    if batch.status == Status.IMPORTED:
        outcome = (
            tdt("Rows imported into the dataset"),
            counts.get("imported", 0),
        )
    else:
        outcome = (tdt("Rows still staged"), sum(decisions.values()))
    items = [
        (tdt("Rows uploaded"), counts.get("uploaded", 0)),
        outcome,
        (tdt("Duplicates removed automatically"), counts.get("automatic", 0)),
    ]
    if batch.status == Status.READY:
        items.extend(
            [
                (
                    tdt("Kept for confirmation"),
                    decisions.get(Decision.KEEP, 0),
                ),
                (
                    tdt("Still needs a decision"),
                    decisions.get(Decision.PENDING, 0),
                ),
            ]
        )
    if batch.status in (Status.READY, Status.IMPORTED):
        items.append(
            (
                tdt("Marked as duplicate"),
                counts.get("marked", decisions.get(Decision.DUPLICATE, 0)),
            )
        )
    return h.dl(".row")[
        [
            (h.dt(".col-sm-8")[label], h.dd(".col-sm-4")[count])
            for label, count in items
        ]
    ]


def ImportStatus(batch):
    waiting = batch.status in (Status.PENDING, Status.RUNNING)
    poll_url = None
    if waiting:
        poll_url = detail_url(batch) + "?wait=1"
        content = [
            h.p[
                tdt(
                    "Checking for duplicates. You can return to this import from the review home."
                )
            ],
            h.a(href=poll_url)[tdt("Check status")],
        ]
    elif batch.status == Status.FAILED:
        content = h.div(".alert.alert-danger", role="alert")[
            tdt("Duplicate checking failed. "),
            h.a(href=reverse("citation_upload", args=[batch.review_id]))[
                tdt("Upload the file again")
            ],
        ]
    elif batch.status == Status.READY:
        content = [
            h.p[tdt("Confirm the import to add kept rows to the dataset.")],
            h.a(".btn.btn-primary", href=review_url(batch))[
                tdt("Review and confirm import")
            ],
        ]
    else:
        content = h.a(
            href=reverse("citation_dataset_detail", args=[batch.review_id])
        )[tdt("View dataset")]
    return h.div(
        "#file-import-status",
        hx_get=poll_url,
        hx_trigger="every 2s" if waiting else None,
        hx_swap="outerHTML" if waiting else None,
    )[
        h.p(role="status")[
            (
                tdt("Not imported · {status}").format(
                    status=batch.get_status_display()
                )
                if batch.status != Status.IMPORTED
                else batch.get_status_display()
            ),
            " · ",
            batch.created_at.strftime("%Y-%m-%d %H:%M"),
        ],
        ImportCounts(batch, decision_counts(batch)),
        content,
    ]


class CitationImportDetailPage(BasePageTemplate):
    def title(self):
        return tdt("Citation import")

    def content(self):
        batch = self.context["batch"]
        return [
            ImportBreadcrumbs(self.context["review"], batch),
            h.h1[batch.filename],
            ImportStatus(batch),
        ]


class FileImportMixin(MustAccessReviewMixin):
    @cached_property
    def batch(self):
        return get_object_or_404(
            ImportRequest.objects.exclude(filename=""),
            pk=self.kwargs["import_id"],
            review_id=self.kwargs["review_id"],
        )

    def get_context_data(self, **kwargs):
        return super().get_context_data(batch=self.batch, **kwargs)

    def dispatch(self, request, *args, **kwargs):
        response = super().dispatch(request, *args, **kwargs)
        add_never_cache_headers(response)
        return response


@route(
    "reviews/<int:review_id>/citation-imports/<int:import_id>/",
    name="citation_import_detail",
)
class CitationImportDetailView(FileImportMixin, HtpyTemplateMixin):
    template_component = CitationImportDetailPage

    def get(self, request, *args, **kwargs):
        if request.GET.get("wait") and self.batch.status == Status.READY:
            if request.htmx:
                return HttpResponse(
                    headers={"HX-Redirect": review_url(self.batch)}
                )
            return HttpResponseRedirect(review_url(self.batch))
        if request.htmx:
            return HttpResponse(str(ImportStatus(self.batch)))
        return self.render_to_response(self.get_context_data())


def incoming_ids(group):
    return {left for left, _, _, _ in group} | {
        right for _, existing, right, _ in group if not existing
    }


class FileReviewPageData:
    def __init__(self, batch, page_number, group_number=None):
        self.batch = batch
        self.page = Paginator(batch.match_groups, GROUPS_PER_PAGE).get_page(
            page_number
        )

        self.current_group = group_number

    @cached_property
    def counts(self):
        return decision_counts(self.batch)

    @cached_property
    def unresolved_groups(self):
        if not self.pending:
            return []
        pending_ids = set(
            self.batch.prospective_citations.filter(
                decision=Decision.PENDING
            ).values_list("pk", flat=True)
        )
        return [
            number
            for number, group in enumerate(self.batch.match_groups, start=1)
            if not pending_ids.isdisjoint(incoming_ids(group))
        ]

    def next_unresolved_url(self):
        groups = self.unresolved_groups
        if not groups:
            return None
        after = self.current_group or self.page.start_index() - 1
        index = bisect_right(groups, after)
        target = groups[index % len(groups)]
        page = (target - 1) // self.page.paginator.per_page + 1
        heading = f"#duplicate-group-heading-{target}"
        if page == self.page.number:
            return heading
        return f"{review_url(self.batch)}?page={page}{heading}"

    @cached_property
    def incoming(self):
        ids = {pk for group in self.page for pk in incoming_ids(group)}
        return self.batch.prospective_citations.in_bulk(ids)

    @cached_property
    def existing(self):
        ids = {
            right
            for group in self.page
            for _, existing, right, _ in group
            if existing
        }
        return Citation.objects.filter(
            dataset_id=self.batch.dataset_id
        ).in_bulk(ids)

    @property
    def pending(self):
        return self.counts.get(Decision.PENDING, 0)


def ReviewSummary(data, request, *, oob=False):
    on_page = sum(
        row.decision == Decision.PENDING for row in data.incoming.values()
    )
    return h.div(
        "#import-review-summary.mb-4", hx_swap_oob="true" if oob else None
    )[
        h.p(role="status")[
            tdt("{page} to review on this page · {total} total").format(
                page=on_page, total=data.pending
            )
        ],
        ImportCounts(data.batch, data.counts),
        h.p[
            tdt(
                "Only rows with possible matches appear in the groups. Rows without possible matches are kept automatically. Confirm the import to add all kept rows to the dataset."
            )
        ],
        h.form(method="post", action=review_url(data.batch))[
            CsrfInput(request),
            h.button(
                ".btn.btn-primary", type="submit", disabled=bool(data.pending)
            )[tdt("Confirm import")],
        ],
    ]


def ReviewPagination(data):
    page = data.page
    url = review_url(data.batch)
    if page.paginator.num_pages <= 1:
        return None
    return h.nav(
        ".d-flex.gap-3.align-items-center.my-3",
        aria_label=tdt("Duplicate groups"),
    )[
        (
            h.a(href=f"{url}?page={page.previous_page_number()}")[
                tdt("Previous page")
            ]
            if page.has_previous()
            else None
        ),
        h.span[
            tdt("Page {page} of {total}").format(
                page=page.number, total=page.paginator.num_pages
            )
        ],
        (
            h.a(href=f"{url}?page={page.next_page_number()}")[tdt("Next page")]
            if page.has_next()
            else None
        ),
    ]


def ReviewRow(request, batch, number, row, reasons, existing=False):
    title = row.title or tdt("Untitled citation")
    actions = None
    if not existing:
        choices = [
            (Decision.KEEP, tdt("Keep for import")),
            (Decision.DUPLICATE, tdt("Mark as duplicate")),
        ]
        if row.decision != Decision.PENDING:
            choices.append((Decision.PENDING, tdt("Undo decision")))
        url = reverse(
            "citation_import_decision",
            args=[batch.review_id, batch.pk, number, row.pk],
        )
        actions = h.form(
            ".d-flex.flex-wrap.gap-2.mt-2",
            method="post",
            action=url,
            hx_post=url,
            hx_target=f"#duplicate-group-{number}",
            hx_swap="outerHTML",
            hx_sync="#import-review-summary:drop",
            hx_disabled_elt="[data-import-decision]",
        )[
            CsrfInput(request),
            [
                h.button(
                    ".btn.btn-sm.btn-outline-primary",
                    type="submit",
                    name="decision",
                    value=decision,
                    data_import_decision=True,
                    aria_label=tdt("{action}: {title}").format(
                        action=label, title=title
                    ),
                )[label]
                for decision, label in choices
                if decision != row.decision
            ],
        ]
    return h.li(".list-group-item")[
        h.strong[title],
        (
            h.div(".small.text-muted")[tdt("DOI: {doi}").format(doi=row.doi)]
            if row.doi
            else None
        ),
        (
            h.details(".small")[
                h.summary[tdt("Citation details")],
                h.dl[
                    [
                        (h.dt[key], h.dd[str(value)])
                        for key, value in row.data.items()
                        if value
                    ]
                ],
                h.p[row.abstract] if row.abstract else None,
            ]
            if row.data or row.abstract
            else None
        ),
        (
            h.ul(".small.mb-0")[[h.li[reason] for reason in reasons]]
            if reasons
            else None
        ),
        actions,
    ]


def match_reasons(group, data):
    reasons = defaultdict(list)
    labels = {
        "shared_identifier": tdt("Shared DOI or PMID"),
        "exact_title": tdt("Same title"),
        "similar_title": tdt("Similar title"),
    }
    for left_id, existing, right_id, reason in group:
        left = data.incoming.get(left_id)
        right = (data.existing if existing else data.incoming).get(right_id)
        if left is None or right is None:
            continue
        for row, other in ((left, right), (right, left)):
            reasons[row].append(
                tdt("{reason} with {title}").format(
                    reason=labels[reason],
                    title=other.title or tdt("Untitled citation"),
                )
            )
    return reasons


def NextUnresolvedGroup(data, position, *, oob=False):
    url = data.next_unresolved_url()
    return h.div(
        id=f"next-unresolved-group-{position}",
        class_="my-3",
        hidden=url is None,
        data_unresolved_groups=(
            json.dumps(data.unresolved_groups) if position == "top" else None
        ),
        data_page=data.page.number if position == "top" else None,
        data_page_size=(
            data.page.paginator.per_page if position == "top" else None
        ),
        hx_swap_oob="true" if oob else None,
    )[
        h.a(".btn.btn-sm.btn-outline-primary", href=url)[
            tdt("Next unresolved group")
        ]
    ]


def ReviewGroup(request, data, number, group, *, feedback=None):
    reasons = match_reasons(group, data)
    incoming = [
        data.incoming[pk]
        for pk in sorted(incoming_ids(group))
        if pk in data.incoming
    ]
    existing = [
        data.existing[pk]
        for pk in sorted(
            {right for _, existing, right, _ in group if existing}
        )
        if pk in data.existing
    ]
    by_decision = defaultdict(list)
    for row in incoming:
        by_decision[row.decision].append(row)
    pending = by_decision[Decision.PENDING]
    kept = by_decision[Decision.KEEP]
    marked = by_decision[Decision.DUPLICATE]
    heading_id = f"duplicate-group-heading-{number}"

    def rows(items, existing=False):
        return h.ul(".list-group.mb-3")[
            [
                ReviewRow(
                    request,
                    data.batch,
                    number,
                    row,
                    reasons[row],
                    existing=existing,
                )
                for row in items
            ]
        ]

    sections = [
        (
            (
                h.h3(".h6")[tdt("Existing citations in the dataset")],
                rows(existing, existing=True),
            )
            if existing
            else None
        ),
        (
            (h.h3(".h6")[tdt("Needs a decision")], rows(pending))
            if pending
            else None
        ),
        (
            (h.h3(".h6")[tdt("Kept for confirmation")], rows(kept))
            if kept
            else None
        ),
        (
            h.details[
                h.summary[
                    tdt("Marked duplicate ({count})").format(count=len(marked))
                ],
                rows(marked),
            ]
            if marked
            else None
        ),
    ]
    if not pending:
        sections = h.details[
            h.summary[tdt("Show records and change decisions")], sections
        ]
    status = tdt("All decisions made.")
    status_class = "text-success"
    if pending:
        status_class = "text-danger"
        if len(pending) == 1:
            status = tdt("Pending 1 decision")
        else:
            status = tdt("Pending {count} decisions").format(
                count=len(pending)
            )
    return h.section(
        ".border.rounded.p-3.mb-3",
        id=f"duplicate-group-{number}",
        aria_labelledby=heading_id,
    )[
        h.div(".d-sm-flex.justify-content-between.align-items-baseline.gap-3")[
            h.h2(
                ".h5", id=heading_id, tabindex="-1", autofocus=bool(feedback)
            )[tdt("Group {number}").format(number=number)],
            h.p(class_=f"fw-bold {status_class}", role="status")[
                (
                    h.span(".visually-hidden")[feedback, " "]
                    if feedback
                    else None
                ),
                status,
            ],
        ],
        sections,
    ]


class CitationImportReviewPage(BasePageTemplate):
    def title(self):
        return tdt("Review duplicates")

    def content(self):
        data = self.context["data"]
        return [
            ImportBreadcrumbs(
                self.context["review"], data.batch, reviewing=True
            ),
            h.h1[self.title()],
            h.p[data.batch.filename],
            ReviewSummary(data, self.request),
            ReviewPagination(data),
            NextUnresolvedGroup(data, "top"),
            [
                ReviewGroup(self.request, data, number, group)
                for number, group in enumerate(
                    data.page, start=data.page.start_index()
                )
            ],
            (
                h.p[tdt("No possible duplicates were found.")]
                if not data.page
                else None
            ),
            NextUnresolvedGroup(data, "bottom"),
            h.script(
                type="module", src=static_no_cache("citation_import_review.js")
            ),
            h.div(".mt-4")[
                h.a(href=detail_url(data.batch))[
                    tdt("Return to import details")
                ],
            ],
        ]


@route(
    "reviews/<int:review_id>/citation-imports/<int:import_id>/review/",
    name="citation_import_review",
)
class CitationImportReviewView(FileImportMixin, HtpyTemplateMixin):
    template_component = CitationImportReviewPage

    def get(self, request, *args, **kwargs):
        if self.batch.status != Status.READY:
            return HttpResponseRedirect(detail_url(self.batch))
        return self.render_to_response(
            self.get_context_data(
                data=FileReviewPageData(self.batch, request.GET.get("page"))
            )
        )

    def post(self, request, *args, **kwargs):
        if confirm_file_import(self.batch.pk):
            return HttpResponseRedirect(detail_url(self.batch))
        messages.error(
            request,
            tdt(
                "Resolve all possible duplicates before confirming the import."
            ),
        )
        return HttpResponseRedirect(review_url(self.batch))


@route(
    "reviews/<int:review_id>/citation-imports/<int:import_id>/review/<int:group_number>/<int:row_id>/",
    name="citation_import_decision",
)
class CitationImportDecisionView(FileImportMixin):
    @transaction.atomic
    def post(self, request, group_number, row_id, **kwargs):
        batch = get_object_or_404(
            ImportRequest.objects.select_for_update(), pk=self.batch.pk
        )
        if batch.status != Status.READY:
            if request.htmx:
                return HttpResponse(headers={"HX-Redirect": detail_url(batch)})
            return HttpResponseRedirect(detail_url(batch))
        if not 1 <= group_number <= len(batch.match_groups):
            raise Http404
        group = batch.match_groups[group_number - 1]
        if row_id not in incoming_ids(group):
            raise Http404
        decision = request.POST.get("decision")
        if decision not in Decision.values:
            return HttpResponseBadRequest()
        row = get_object_or_404(batch.prospective_citations, pk=row_id)
        row.decision = decision
        row.save(update_fields=["decision"])
        page = (group_number - 1) // GROUPS_PER_PAGE + 1
        if not request.htmx:
            return HttpResponseRedirect(
                f"{review_url(batch)}?page={page}#duplicate-group-{group_number}"
            )
        data = FileReviewPageData(batch, page, group_number)
        feedback = {
            Decision.KEEP: tdt("Kept for import."),
            Decision.DUPLICATE: tdt("Marked as duplicate."),
            Decision.PENDING: tdt("Decision undone."),
        }
        return HttpResponse(
            str(
                h.fragment[
                    ReviewGroup(
                        request,
                        data,
                        group_number,
                        group,
                        feedback=feedback[decision],
                    ),
                    ReviewSummary(data, request, oob=True),
                    NextUnresolvedGroup(data, "top", oob=True),
                    NextUnresolvedGroup(data, "bottom", oob=True),
                ]
            )
        )
