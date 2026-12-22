from django.tasks import task

from my_app.services.citation_import import fetch_and_stage_citations


@task
def fetch_citation_import(request_id):
    fetch_and_stage_citations(request_id)
