from django.tasks import TaskResult

from django_tasks_db.backend import DatabaseBackend

from shortcuts import logger


def attach_task(link, task_result):
    if link is None or not isinstance(task_result, TaskResult):
        return
    try:
        if not isinstance(task_result.task.get_backend(), DatabaseBackend):
            return
        type(link).objects.filter(pk=link.pk).update(task_id=task_result.id)
    except Exception:
        logger.exception("Could not link task %s to %s", task_result.id, link)


def enqueue_critical(task, link_model, lookup, **kwargs):
    task_result = task.enqueue(**kwargs)
    if lookup is not None:
        try:
            link = link_model.objects.filter(**lookup).first()
        except Exception:
            logger.exception(
                "Could not find planned %s for %s", link_model.__name__, lookup
            )
            return
        attach_task(link, task_result)
