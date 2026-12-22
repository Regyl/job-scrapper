from pathlib import Path
import subprocess
import sys
from threading import Lock, Thread

from flask import Flask, Response, abort, jsonify, redirect, render_template, request, url_for
from psycopg import Error as DatabaseError
from werkzeug.wrappers import Response as WerkzeugResponse

from repository.jobs import list_jobs, mark_no_sponsorship, set_checked


SCRAPER = Path(__file__).with_name("scrape_jobs.py").resolve()


def create_app() -> Flask:
    app = Flask(__name__)
    app.config["TRUSTED_HOSTS"] = ["127.0.0.1", "localhost"]
    run_lock = Lock()
    run_status = "idle"

    def run_scraper() -> None:
        nonlocal run_status
        status = "failed"
        try:
            result = subprocess.run([sys.executable, str(SCRAPER)], check=False)
            if result.returncode == 0:
                status = "succeeded"
        except OSError:
            app.logger.exception("Could not launch the scraper")
        finally:
            with run_lock:
                run_status = status

    @app.before_request
    def check_form_origin() -> None:
        if request.method == "POST":
            if request.headers.get("Origin") != request.host_url.rstrip("/"):
                abort(403)

    @app.get("/")
    def index() -> str | tuple[str, int]:
        show_all = request.args.get("view") == "all"
        with run_lock:
            status = run_status
        try:
            jobs = list_jobs(show_all)
        except DatabaseError:
            app.logger.exception("Could not load jobs")
            return render_template(
                "review.html", jobs=[], show_all=show_all, status=status, database_error=True
            ), 503
        return render_template("review.html", jobs=jobs, show_all=show_all, status=status)

    @app.post("/jobs/no-sponsorship", defaults={"no_sponsorship": True})
    @app.post("/jobs/checked", defaults={"no_sponsorship": False})
    def update_job(no_sponsorship: bool) -> WerkzeugResponse:
        url = request.form.get("url")
        checked = request.form.get("checked")
        if not url or (not no_sponsorship and checked not in {"true", "false"}):
            abort(400)
        try:
            found = mark_no_sponsorship(url) if no_sponsorship else set_checked(url, checked == "true")
        except DatabaseError:
            app.logger.exception("Could not update job")
            abort(503, "Could not save the review status. Check PostgreSQL and try again.")
        if not found:
            abort(404)
        return redirect(url_for("index", view=request.args.get("view")), code=303)

    @app.post("/scrape")
    def start_scrape() -> WerkzeugResponse:
        nonlocal run_status
        with run_lock:
            if run_status != "running":
                run_status = "running"
                try:
                    Thread(target=run_scraper).start()
                except RuntimeError:
                    run_status = "failed"
                    app.logger.exception("Could not start the scraper thread")
        return redirect(url_for("index", view=request.args.get("view")), code=303)

    @app.get("/scrape/status")
    def scrape_status() -> Response:
        with run_lock:
            return jsonify(status=run_status)

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=8000)
