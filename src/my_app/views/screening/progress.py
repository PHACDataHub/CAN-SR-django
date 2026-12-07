from django.db.models import Count

import htpy as h

from shortcuts import tdt

L1_PROGRESS = (
    tdt("Not started"),
    tdt("Partially screened"),
    tdt("Fully screened"),
)
L2_PROGRESS = (
    L1_PROGRESS[0],
    tdt("PDF available"),
    tdt("PDF processed"),
    *L1_PROGRESS[1:],
)
PARAMETER_PROGRESS = (
    L1_PROGRESS[0],
    tdt("Parameters partially extracted"),
    tdt("All parameters extracted"),
)


def CitationPhaseProgressText(citation, labels):
    step = citation.phase_progress
    return h.div(".citation-phase-progress-text.small.my-2")[
        tdt("Progress: {label} ({completed}/{total})").format(
            label=labels[step], completed=step, total=len(labels) - 1
        )
    ]


def CitationPhaseProgress(citation, labels):
    current_step = citation.phase_progress
    final_step = len(labels) - 1
    label = labels[current_step]
    progress_label = tdt("Citation phase progress")
    return h.div(".citation-phase-progress.my-2")[
        h.div(".small.fw-semibold")[label],
        h.div(
            ".progress",
            style="height: .5rem",
            role="progressbar",
            aria_label=progress_label,
            aria_valuemin=0,
            aria_valuemax=final_step,
            aria_valuenow=current_step,
            aria_valuetext=label,
        )[
            h.div(
                ".progress-bar",
                style=f"width: {100 * current_step / final_step:.4f}%",
            )
        ],
    ]


def PhaseProgressSummary(citations, labels):
    counts = dict(
        citations.order_by()
        .values_list("phase_progress")
        .annotate(count=Count("pk"))
    )
    total = sum(counts.values())
    colors = (
        "bg-secondary",
        "bg-info",
        "bg-primary",
        "bg-warning",
        "bg-success",
    )
    if len(labels) == 3:
        colors = ("bg-secondary", "bg-primary", "bg-success")

    stages = [
        (label, counts.get(step, 0), color)
        for step, (label, color) in enumerate(zip(labels, colors))
    ]
    return h.div(".phase-progress-summary.mb-3")[
        h.h3(".h6")[tdt("Citation phase progress")],
        h.div(".progress.mb-2", aria_hidden="true")[
            [
                h.div(
                    f".progress-bar.{color}",
                    style=f"width: {100 * count / total:.4f}%",
                )
                for _, count, color in stages
                if count
            ]
        ],
        h.dl(".row.small.mb-0")[
            [
                (
                    h.dt(".col-9.fw-normal")[
                        h.span(
                            f".{color}.rounded-1.d-inline-block.me-2",
                            style="width: .65rem; height: .65rem",
                            aria_hidden="true",
                        ),
                        label,
                    ],
                    h.dd(".col-3.text-end.mb-1")[str(count)],
                )
                for label, count, color in stages
            ]
        ],
    ]
