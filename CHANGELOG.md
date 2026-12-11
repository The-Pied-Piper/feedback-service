# Changelog

Notes on each release. Anything a service must do by hand after `./dev.sh upgrade`
is listed under "Manual steps".

## Unreleased

- Errors are `application/problem+json` (RFC 9457) with `type`, `title`, `status`, `detail` and, for refused fields, `violations` (`field`, `description`), the same family as tax-service and what the AEP rule `aep-193-error-response-schema` checks; the Google-style `{"error": {...}}` body is gone and the lint exception for it is removed. What a visitor typed is still never echoed back. The website's feedback client reads the new shape (separate tax_frontend change; release the service first).
- Publish image no longer takes a release tag when run by hand: the first dev image has been published, so the workaround is gone and the workflow matches tax-service's. `./dev.sh push-image` still accepts a release tag (the prod release workflow uses it).
- The service answers CORS for the website: `APP_CORS_ALLOWED_ORIGINS` (comma-separated origins, normalised, a malformed value stops startup) turns on `CORSMiddleware` for GET and POST with the `Content-Type` header, no credentials. Without it a browser blocks every call from the site (the Contact us page showed "We could not reach the service"). Compose allows `http://localhost:5173`.
- CI publishes the images: `./dev.sh push-image` (a service command) pushes the web image, or the jobs image with `--jobs`; `publish-image.yml` does it on every merge to main and switches the dev functions, and `release.yml`, `release-push.yml` and `release-deploy.yml` do it for prod on a published release, in the `prod-image` and `prod-deploy` GitHub environments. The `prod` image now carries the AWS Lambda Web Adapter (pinned by digest, as in the other service) so the web function answers on Lambda; the `jobs` image does not. See the README, "Publishing the images".
- `./dev.sh lint-api` and the `spec-lint.yml` workflow run Spectral and the AEP rules on
  `openapi/openapi.yml`, as tax-service does (`service_scripts/lint-api.sh`,
  `service_scripts/spec-lint/`). The create calls are write-only intake, so the two AEP
  resource-body and id-parameter rules are off with the reason beside them. The spec gained the
  descriptions, contact and tag list the other rules asked for; the API itself is unchanged.
- The database password can be read from AWS Secrets Manager: set `APP_DATABASE_SECRET_ARN`
  (with `APP_DATABASE_HOST`, `APP_DATABASE_PORT`, `APP_DATABASE_NAME`) and `build_wiring` reads
  the login through the new outbound adapter `adapters/outbound/aws/database_secret.py` and
  `create_engine` builds the connection from it, over an encrypted connection; the web server and
  the jobs function share it. Unset, `APP_DATABASE_URL` is used as before.
  `boto3` is a runtime dependency (both images); a new import-linter contract keeps it, and
  `botocore`, out of everything but that package. A secret that cannot be read fails the start.
- The database connection verifies the server: TLS against the bundled RDS authorities with the
  host name checked (`APP_DATABASE_HOST` must be the endpoint name; a socket path is refused). A
  web server whose password was rotated reads the secret again when the database refuses it, once
  per 30 seconds at most, with no restart. The AWS libraries' loggers are pinned to INFO including
  child loggers already set to DEBUG.
- The OpenAPI base path is now `/feedback/v1` (was `/feedback/api/v1`), so every service behind
  the shared gateway is reached at `/<service>/v1`. Anything that calls the old path must change.
- Lambda handler for the `jobs` image (`app.worker.lambda_handler`, adapter
  `adapters/inbound/lambda_jobs.py`): the event names `run-due-jobs`, `list-feedback`,
  `mark-reviewed` (with an `id`) or `migrate` (new `Migrator` port, `AlembicMigrator` outbound
  adapter); the listing is cut at 400,000 characters; an unknown command is
  refused and a failed command fails the invoke. The `jobs` target now runs the Lambda runtime
  interface client (`requirements-lambda.txt`); `prod` is unchanged. To run a command in a
  container, override the command (`python -m app run-due-jobs`).
- Feedback retention and reading: the nightly `purge-old-feedback` job (365 days, all four
  tables), `POST /data-removal-requests` (`RemoveFeedbackByEmail`: deletes by email, keeps no
  record of the request, always answers `200 done`), and the `list-feedback` and `mark-reviewed`
  commands (terminal-safe output). The Postgres adapter is now `SqlFeedbackStore` and also
  implements the `FeedbackPurger` and `FeedbackReader` ports; it is built once on `Wiring`.
  `server-has-no-job-runner` also names the new CLI adapter.
- Feedback receive path: four kinds (`BugReport`, `ImprovementRequest`, `ContentRequest`,
  `GeneralMessage`) through one `ReceiveFeedback` service, four tables, spam-text rules, a
  hidden trap field, an hourly cap of 30, and AIP-193 error bodies. Lint now includes ruff S608
  (SQL built from text).
- Scheduled jobs: tasks (use cases with `run()`) are paired with a name and cron schedule in
  `app/scheduled_jobs.py`; a runner in `application/scheduling`, a `run-due-jobs` command that
  runs what is due and records the last run of each job in a `job_runs` table.
  The trigger is left to infrastructure. See "Scheduled jobs" in the README.
- `python -m app serve | run-due-jobs`; `./dev.sh run-due-jobs`.
- Two composition roots (`app/main.py`, `app/worker.py`) share `app/wiring.py`.
- Dockerfile: new `runtime` stage that `prod` builds on, plus a `jobs` target.
- Layer rules: `__main__`, `worker`, `scheduled_jobs` and `wiring` are placed in the layers; the
  domain and application may not import `asyncio`; the job runner loads no web framework;
  adapters may not import `application/scheduling`, and services may not import its runner.

Manual steps for an existing service (`init` has already written all of this into a new one):
copy the new files `./dev.sh init` writes (in a scratch checkout) into `app/` and `tests/` and the
`job_runs` migration into `migrations/versions/`, chaining its `down_revision` onto your latest
revision; point `app/main.py` at `build_wiring` as the new template's `main.py` does (its
`build_adapters` now takes the wiring instead of the engine); update the `layers`,
`core-framework-free`, `adapters-depend-on-ports-only`, `application-sublayers` and
`main-wires-concretes-only` contracts and add `worker-is-web-free`,
`wiring-builds-no-inbound-adapters`, `server-has-no-job-runner`, `command-line-is-web-free` and
`services-see-the-task-contract-only` in `pyproject.toml`; and replace the `prod` section of your Dockerfile as in the template's.
If your `prod` stage adds the Lambda Web Adapter, keep that in `prod` only; anything else you added
to `prod` that the job runner needs too (system packages, `ENV`) moves up to `runtime`. Later fixes to the job
code are not delivered by `upgrade` (it is service-owned like the rest of `app/`): each is listed here.

## v0.1.0

First public release.

- Spec-first Python service template: OpenAPI contract, Connexion 3, hexagonal layout,
  Postgres, Alembic migrations, tests and CI, all run in Docker.
- Vendored generator that owns only `app/generated/`; `./dev.sh sync` regenerates it.
- `./dev.sh upgrade [ref]` pulls newer template-owned files into an existing service.
- Layer rules enforced by import-linter, with a test that plants a violation for each rule.
- Runs on Python 3.15 (`python:3.15-slim` base image); the pinned requirements are still compiled for Python 3.12.

Manual steps: none (first release).
