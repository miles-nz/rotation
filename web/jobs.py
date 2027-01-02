"""The background jobs behind scans and anything else slow, and the progress
page that follows one. Each tool makes its own job with new_job."""

from __future__ import annotations

from flask import flash, redirect, render_template, request, url_for

from core.background_job import BackgroundJob

# Every tool that needs the full listening history says this the same way.
HISTORY_NOTE = "The first run takes about 20 minutes, to download your full listening history."

JOBS: dict[str, BackgroundJob] = {}


def new_job(name: str, logger_names: list[str]) -> BackgroundJob:
    """name: what the job is called in its /jobs/<name> address."""
    job = JOBS[name] = BackgroundJob(logger_names)
    return job


def results_gone(picker: str):
    """Back to a tool's own page, when the results it was showing have gone:
    they're only in memory, so a restart loses them, and applying them uses
    them up."""
    flash(
        "Those results have gone, so nothing was changed. Run it again for new ones."
        if request.method == "POST"
        else "Those results have gone. Run it again for new ones."
    )
    return redirect(url_for(picker))


def start_job(job: BackgroundJob, target, **page):
    """Starts target on job and returns its progress page. page: what
    progress.html shows. If job is still busy with something else nothing is
    started, and the page says so instead. Asking for the same thing again,
    by reloading the page or a double-click, just carries on following it."""
    name = next(name for name, known in JOBS.items() if known is job)
    page["status_url"] = url_for("jobs.status", name=name)
    page["cancel_url"] = url_for("jobs.cancel", name=name)
    page["asked_for"] = (request.full_path, request.form.to_dict(flat=False))
    if job.start(target, page):
        return render_template("progress.html", **page)
    if job.page["asked_for"] == page["asked_for"] and job.status()["status"] != "cancelling":
        return render_template("progress.html", **job.page)
    return render_template(
        "job_busy.html",
        running=job.page,
        watch_url=url_for("jobs.progress", name=name),
        back_url=page["back_url"],
    ), 409
