# without explicit urls.py,
#   we need to remember to import all view modules
#   by convention, we do it here
from my_app import detail_modals

from . import (
    citation_crud,
    citation_dataset,
    citation_file_review,
    citation_upload,
    create_human_answers,
    criteria_upload,
    review,
    screening,
    screening_criteria,
    tables,
    task_cancellation,
    task_monitoring,
    user_management,
    workflow_monitoring,
)
