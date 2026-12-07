from django.db.models import Q

import htpy as h

from proj.htpy.components import PercentFormatter
from proj.view_util import format_timestamp

from my_app.models import ScreeningResultStatus
from my_app.queries import get_adjacent_citation_ids, get_citations_for_stage
from my_app.views.screening.refresh import WorkflowRefreshButton
from my_app.views.screening.util import BADGE_CLASSES
from my_app.views.view_utils import url_with_same_params
from shortcuts import breadcrumbs as bc
from shortcuts import reverse, tdt


def CriticalAgentDefinitionItems(result):
    if result.status != ScreeningResultStatus.COMPLETED:
        return []

    critical_result = getattr(result, "critical_result", None)
    if critical_result is None:
        return []

    if critical_result.status == ScreeningResultStatus.ABANDONED:
        review = h.span(".text-danger", role="alert")[
            tdt("Critical agent review could not be completed.")
        ]
    elif critical_result.status != ScreeningResultStatus.COMPLETED:
        review = h.span(".text-muted", role="status")[
            tdt("Critical agent review is loading.")
        ]
    elif critical_result.selected_option_id is None:
        review = h.div(".alert.alert-success.py-2.mb-0")[
            tdt("Critical agent agrees"),
            " (",
            tdt("confidence"),
            " ",
            PercentFormatter(critical_result.confidence),
            ")",
        ]
    else:
        review = h.div(".alert.alert-danger.py-2.mb-0")[
            tdt("Critical agent disagrees"),
            " — ",
            critical_result.selected_option.option_text,
            " (",
            tdt("confidence"),
            " ",
            PercentFormatter(critical_result.confidence),
            ")",
        ]

    return [(tdt("Critical agent review"), review)]


def Badge(label, class_name, badge_id=None):
    attrs = {
        "class_": f"badge rounded-pill {class_name}",
    }
    if badge_id is not None:
        attrs["id"] = badge_id

    return h.span(**attrs)[label]


def WorkflowStatusIndicator(label, status, badge_id=None):
    if status == ScreeningResultStatus.COMPLETED:
        return None
    return h.div[
        h.span(".text-muted.me-1")[label],
        Badge(status.label, BADGE_CLASSES[status], badge_id=badge_id),
    ]


def NotStartedBadge():
    return Badge(
        ScreeningResultStatus.NOT_STARTED.label,
        BADGE_CLASSES[ScreeningResultStatus.NOT_STARTED],
    )


def EmptyCitationPageMessage():
    return h.p(".text-muted.mb-0")[tdt("No citations on this page.")]


def WorkflowListPageContent(review, title, component):
    return [
        bc.BreadcrumbTrailForReview(review)[bc.BreadcrumbItem(label=title),],
        h.h1[title],
        WorkflowRefreshButton(),
        component,
    ]


def ScreeningStatusTable(title, rows):
    return h.table(".table.table-sm.mb-0")[
        h.caption(".caption-top.text-body.fw-semibold")[title],
        h.thead[
            h.tr[
                h.th(scope="col")[tdt("Status")],
                h.th(".text-end", scope="col")[tdt("Count")],
            ]
        ],
        h.tbody[
            [
                h.tr[
                    h.th(".fw-normal", scope="row")[label],
                    h.td(".text-end")[str(value)],
                ]
                for label, value in rows
            ]
        ],
    ]


def WorkflowProgressPanel(
    panel_id,
    metrics,
    status_counts=None,
    statistics_url=None,
    phase_progress=None,
):
    tables = None
    if status_counts is not None:
        tables = h.div(".row.g-3.mt-1")[
            [
                h.div(".col-12")[
                    ScreeningStatusTable(title, status_counts[key])
                ]
                for key, title in (
                    ("ai", tdt("AI status")),
                    ("human", tdt("Human status")),
                    ("overall", tdt("Overall screening status")),
                )
            ]
        ]

    statistics_button = None
    if statistics_url is not None:
        statistics_button = h.button(
            ".btn.btn-outline-primary.mt-3",
            type="button",
            hx_get=statistics_url,
            hx_target="#modal-slot",
            hx_swap="innerHTML",
            hx_disabled_elt="this",
        )[tdt("Detailed statistics")]

    return h.section(
        id=panel_id,
        class_="border rounded p-3 bg-body-tertiary screening-progress-panel",
    )[
        h.h2(".h5.mb-3")[tdt("Progress")],
        phase_progress,
        h.dl(".row.mb-0")[
            [
                [
                    h.dt(".col-9.fw-normal.mb-2")[label],
                    h.dd(".col-3.text-end.fw-semibold.mb-2")[str(value)],
                ]
                for label, value in metrics
            ]
        ],
        tables,
        statistics_button,
    ]


def PaginatedCitationPanel(
    *,
    component_id,
    component_url,
    page_obj,
    request,
    rows,
):
    if not rows:
        rows = [EmptyCitationPageMessage()]

    pagination = CitationPagination(
        component_id=component_id,
        component_url=component_url,
        page_obj=page_obj,
        request=request,
    )

    return h.section(".border.rounded.p-3")[
        h.h2(".h5.mb-3")[tdt("Citations")],
        pagination,
        h.div(".list-group")[rows],
    ]


def CitationPagination(
    *,
    component_id,
    component_url,
    page_obj,
    request,
):
    total_pages = page_obj.paginator.num_pages
    destinations = []
    if page_obj.has_previous():
        destinations.extend(
            [
                (tdt("First"), 1),
                (tdt("Previous"), page_obj.previous_page_number()),
            ]
        )
    if page_obj.has_next():
        destinations.extend(
            [
                (tdt("Next"), page_obj.next_page_number()),
                (tdt("Last"), total_pages),
            ]
        )

    buttons = [
        h.button(
            ".btn.btn-outline-primary.btn-sm",
            type="button",
            hx_get=url_with_same_params(
                request, path=component_url, page=page_number
            ),
            hx_target=f"#{component_id}",
            # Morphing skips the focused button, whose destination may change.
            hx_swap="outerHTML",
            data_focus_after="#page_x_of_y",
        )[label]
        for label, page_number in destinations
    ]
    button_group = None
    if buttons:
        button_group = h.div(".btn-group")[buttons]

    return h.nav(
        ".d-flex.flex-wrap.justify-content-between.align-items-center.gap-2.mb-3",
        aria_label=tdt("Citation pagination"),
    )[
        h.div(".small", tabindex="-1", id="page_x_of_y")[
            tdt("Page {current} of {total}").format(
                current=page_obj.number, total=total_pages
            )
        ],
        button_group,
    ]


def CitationScreeningProgressNav(
    citation_row,
    review,
    *,
    stage,
    detail_route_name,
    progress_stats,
    nav_label,
):
    previous_id, next_id = get_adjacent_citation_ids(citation_row.id, stage)
    stage_citations = get_citations_for_stage(review.id, stage)
    progress_title = (
        f"{tdt('Total citations')}: {progress_stats.total_citations}; "
        f"{tdt('Incomplete')}: {progress_stats.incomplete_citations}; "
        f"{tdt('Complete, awaiting human review')}: "
        f"{progress_stats.completed_not_human_reviewed_citations}; "
        f"{tdt('Human reviewed')}: {progress_stats.human_reviewed_citations}"
    )
    if stage_citations.filter(id=citation_row.id).exists():
        position = stage_citations.filter(
            Q(order__lt=citation_row.order)
            | Q(order=citation_row.order, id__lte=citation_row.id)
        ).count()
        position_label = (
            f"{tdt('Viewing')} {position} {tdt('of')} "
            f"{progress_stats.total_citations}"
        )
    else:
        position_label = tdt("Outside this stage")

    return h.section(".border.rounded.p-3.mb-4")[
        h.div(".row.g-3.align-items-center")[
            h.div(".col-md-4")[
                h.div(".d-flex.flex-wrap.align-items-center.gap-3")[
                    h.div(
                        ".btn-group",
                        role="group",
                        aria_label=nav_label,
                    )[
                        _citation_nav_button(
                            previous_id,
                            review,
                            detail_route_name,
                            tdt("Previous"),
                        ),
                        _citation_nav_button(
                            next_id,
                            review,
                            detail_route_name,
                            tdt("Next"),
                        ),
                    ],
                    h.div(".small.text-muted")[position_label],
                ]
            ],
            h.div(".col-md-8")[
                h.div(
                    ".d-flex.justify-content-between.align-items-center.mb-2"
                )[
                    h.span(".small.text-muted")[tdt("Human reviewed")],
                    h.span(".small.fw-semibold", title=progress_title)[
                        str(progress_stats.human_reviewed_citations),
                        " / ",
                        str(progress_stats.total_citations),
                    ],
                ],
                h.div(
                    ".progress",
                    role="progressbar",
                    aria_label=progress_title,
                    aria_valuenow=str(progress_stats.human_reviewed_percent),
                    aria_valuemin="0",
                    aria_valuemax="100",
                    title=progress_title,
                )[
                    h.div(
                        ".progress-bar",
                        style=(
                            f"width: {progress_stats.human_reviewed_percent}%"
                        ),
                    )[f"{progress_stats.human_reviewed_percent}%"],
                ],
            ],
        ]
    ]


def _citation_nav_button(citation_id, review, detail_route_name, label):
    if citation_id is None:
        return h.a(
            ".btn.btn-outline-primary.disabled",
            href="#",
            aria_disabled="true",
            tabindex="-1",
        )[label]

    return h.a(
        ".btn.btn-outline-primary",
        href=reverse(detail_route_name, args=[review.id, citation_id]),
    )[label]


def SelectedOption(option, *, screening_disabled=False):
    if option is None:
        return h.span(".text-muted")[tdt("No option selected")]
    action = tdt("Include")
    if screening_disabled:
        action = tdt("Screening disabled")
    elif option.screening_action == "screen_out":
        action = tdt("Exclude")
    return h.div[
        h.div(".fw-semibold")[option.option_text],
        h.div(".small.text-muted")[action],
    ]


def render_selected_option(selected_option):
    if selected_option is None:
        return h.span(".text-muted")[tdt("No option selected")]

    return h.div[
        h.div(".fw-semibold")[selected_option.option_text],
        h.div(".small.text-muted")[selected_option.option_value],
    ]


def render_answer_timestamp(timestamp):
    return h.time(
        ".small.text-muted",
        datetime=timestamp.isoformat(),
    )[format_timestamp(timestamp)]
