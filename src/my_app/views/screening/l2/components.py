from my_app.models import Citation
from my_app.views.screening.components import WorkflowStatusIndicator
from shortcuts import tdt


def L2ScreeningStatus(citation_row: Citation, status_fetcher):
    status = status_fetcher.get(citation_row.id)
    return WorkflowStatusIndicator(
        tdt("L2 screening"),
        status,
        badge_id=f"l2-screening-row-status-{citation_row.id}",
    )
