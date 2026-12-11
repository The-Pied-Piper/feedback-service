# feedback_service

Feedback Service — spec-first, hexagonal architecture, Connexion 3 (ASGI). Created from
service-template (`https://github.com/The-Pied-Piper/service-template.git`); the generator lives
in `tools/service_gen/` and is driven by `openapi/openapi.yml`.

## Run

Everything runs in Docker via `./dev.sh`; no local Python needed.

```sh
./dev.sh up            # app on http://localhost:8080/feedback/v1/ui + postgres on :5432
./dev.sh docs          # open Swagger UI
./dev.sh migrate       # apply Alembic migrations
./dev.sh test          # pytest
./dev.sh check         # what CI runs: generated-code drift, ruff + spec lint + layer rules, mypy, pytest, migrations
./dev.sh lint-api      # Spectral and the AEP rules on openapi/openapi.yml (needs Node 20+; CI runs it too, in spec-lint.yml)
./dev.sh fresh         # wipe the database volume and start over
./dev.sh shell         # bash inside the app container
./dev.sh psql          # psql into the dev database
./dev.sh help          # everything else
```

`./dev.sh` works from the host and from inside the app container (e.g. a VS Code
dev container). Inside, `compose.yaml` sets `IN_APP_CONTAINER=1` and commands run
directly; from the host they run in a one-off app container. Commands that manage
containers (`up`, `down`, `build`, `logs`, `fresh`, `psql`, `init`) run from the host.

`./dev.sh up` hot-reloads on source changes (the repo is bind-mounted into the
container). Dependencies are plain `pip` from `requirements.txt` (runtime) and
`requirements-dev.txt` (tooling); the `jobs` image adds `requirements-lambda.txt`; after changing them run `./dev.sh build`.

Settings are read from the environment with the `APP_` prefix (see
`app/settings.py`); `compose.yaml` sets `APP_DATABASE_URL` for the dev database.
Copy `.env.example` to `.env` to change host ports or the log level.

`APP_CORS_ALLOWED_ORIGINS` lists the website origins the browser may call the API from:
comma-separated `scheme://host[:port]`, no path, no `*`, no IPv6 literal, internationalised
names in `xn--` form. It is empty by default, so each deployed environment must set it (the
infrastructure passes the site's own address); compose allows `http://localhost:5173` for local
development. A malformed value stops the app at startup.

On AWS the database password is not in the environment. Set `APP_DATABASE_SECRET_ARN` (the
address of the Secrets Manager secret RDS keeps for the master user, a JSON object with
`username` and `password`) together with `APP_DATABASE_HOST`, `APP_DATABASE_PORT` (default 5432)
and `APP_DATABASE_NAME`; the web server and the jobs function both read the login from the secret
when they start, over an encrypted connection that checks the server's certificate and host name
(`APP_DATABASE_HOST` must be the address on the certificate, the RDS endpoint name, not an IP
address), and `APP_DATABASE_URL` is then unused. The function's role needs
`secretsmanager:GetSecretValue` on that one secret. If the secret cannot be read, the start
fails, with an error that never carries the secret. Without `APP_DATABASE_SECRET_ARN` (local
development, tests) the service connects with `APP_DATABASE_URL`. The `alembic` command line, run
by hand, always reads `APP_DATABASE_URL`. The AWS library (`boto3`) is imported only in
`app/adapters/outbound/aws/`, and an import-linter contract keeps it there.

RDS rotates the master secret on a schedule (7 days by default). The jobs function reads the
secret on every invoke and is unaffected. A running web server reads it at start and again when the
database refuses its password: it then connects with the new one, with no restart. When the secret
still holds the refused password it does not try again for 30 seconds.

The certificate authorities are Amazon's RDS bundle for every region,
`app/adapters/outbound/db/rds-global-bundle.pem`, shipped in the image. It came from
`https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem` (sha256
`90a6f1a7978a1b1b096dca6c57511ca48d3b8cf052f8e704baf358f34ea2f21b`). To refresh it, download that
file again, replace the copy, and update this checksum. The connection is refused if the bundle
does not vouch for the database's certificate.

## Receiving feedback

The website's Contact us form posts to four endpoints under `/feedback/v1`, one per kind:
`POST /bug-reports`, `/improvement-requests`, `/content-requests`, `/general-messages`. Each
answers `201` with only an id. One service, `ReceiveFeedback`, does the same steps for every kind:
a filled hidden `website` field gets a fake id and nothing is kept; more than
`APP_HOURLY_MESSAGE_LIMIT` (30) messages in the last hour in total answers `429`; the kind's own
`problems()` decide `422` (limits, email required for content requests, control characters,
spam-text rules in `app/domain/spam.py`); otherwise the message is stamped with an id and the
time and saved to the kind's own table. Errors are `application/problem+json` (RFC 9457, as in tax-service), with `violations` naming each refused field. What a visitor typed is
never echoed back (a failed save is re-raised without the driver's text, bodies over
`APP_MAX_BODY_BYTES` get `413`, and any unexpected error logs only its class). Valid messages are
never logged. Every refused request (400, 413, 415, 422, 429) writes one warning from the
`app.adapters.inbound.refusal_log` logger, so probing of the form is noticed: the status, problem type and path, and
for each refused field its name, the reason and the rejected text cut to 200 characters. The record
is one JSON document, so line breaks and other control characters in the input are escaped and
cannot forge a record. Email addresses are never logged, only that the field was refused and why;
for a `413` only the size is logged.

## Keeping, removing and reading messages

- **12-month purge.** `PurgeOldFeedback`, a scheduled task registered as `purge-old-feedback`
  (nightly, midnight UTC), deletes messages older than 365 days from all four tables.
- **Remove my data.** `POST /data-removal-requests` with an `email` runs `RemoveFeedbackByEmail`,
  which deletes every message with that address (any capitalisation) from all four tables, right
  away. There are no backups, so they are gone. The request is not stored, its email is not logged, and no email is
  sent, and the answer is always `200 {"status": "done"}` whether or not anything matched. The
  hidden `website` field and the hourly cap apply as on the receive endpoints; if the delete itself
  fails the answer is `503`, never "done". Messages sent without an email cannot be linked to
  anyone and fall to the purge.
- **Reading.** `python -m app list-feedback` prints the messages not yet reviewed, labelled by
  kind, with control characters and terminal escape codes shown as visible text. It changes
  nothing. After writing the issue from a message, `python -m app mark-reviewed ID` marks it.

## Layout

```
openapi/openapi.yml            the contract; edit this first
app/
  __main__.py                  `python -m app serve | run-due-jobs | list-feedback | mark-reviewed`
  main.py                      composition root for the HTTP server: services -> adapters -> app
  worker.py                    composition root for the job runner (no web framework)
  scheduled_jobs.py            your scheduled jobs: tasks paired with a name and a cron schedule
  wiring.py                    what both share: engine, session factory, clock, id generator, feedback store
  settings.py
  generated/                   OWNED BY service-gen, never edit
    models.py                  Pydantic DTOs for every schema
    handlers/                  one class per tag; validate -> adapter -> serialise
  adapters/
    inbound/<tag>_adapter.py   DTO -> domain object -> port; domain result -> DTO
    inbound/cron.py            cron text -> Schedule (called by scheduled_jobs.py)
    inbound/jobs_cli.py        the run-due-jobs command
    inbound/lambda_jobs.py     the Lambda invoke event: run-due-jobs, list-feedback, mark-reviewed, migrate
    inbound/feedback_cli.py    the list-feedback and mark-reviewed commands
    outbound/db/               async SQLAlchemy engine, `Base`, ORM models, repositories, DatabaseProbe,
                               job_runs.py (the job store); outbound/clock.py SystemClock
    outbound/aws/              the database login from Secrets Manager (the only place boto3 is imported)
  application/
    ports/<tag>_port.py        Protocol the inbound adapter calls
    ports/health.py            ReadinessProbe protocol + NotReadyError (-> 503)
    ports/job_runs.py          JobRunStore, ports/clock.py Clock, ports/job_runner.py JobRunner
    scheduling/                ScheduledTask contract, ScheduledJob, DueJobRunner (runs what is due)
    services/<tag>_service.py  business logic (implements the port)
  domain/                      entities, value objects, errors; schedule.py, job_run.py
migrations/                    Alembic (async); versions/ is autogenerated
tests/
requirements.txt               runtime deps; requirements-dev.txt adds test/lint tooling;
                               requirements-lambda.txt adds the Lambda runtime client (`jobs` image only)
Dockerfile                     `dev` target (tools, bind mount), `prod` (slim), and `jobs` (job runner)
compose.yaml                   app + postgres:19
dev.sh, scripts/               dev.sh dispatches to scripts/<command>.sh (template-owned)
service_scripts/               your own commands, same shape; dev.sh runs <command>.sh from here if scripts/ has none
tools/service_gen/             the code generator (template-owned; see Upgrading)
.github/workflows/ci.yml       GitHub Actions: ./dev.sh check + prod image build (template-owned)
.github/workflows/publish-image.yml  pushes both images to dev ECR on merge to main and switches the dev functions (service-owned)
.github/workflows/release*.yml  prod: a published release pushes both images and switches the prod functions (service-owned)
```

Request flow: `Connexion -> generated handler -> request adapter -> port -> service -> domain`.

## Adding or changing an endpoint

1. Edit `openapi/openapi.yml` (every operation needs an `operationId` and a tag).
2. `./dev.sh sync` — regenerates `app/generated/`, creates stubs for new
   tags/operations, and never touches files you already own.
3. If a new tag appeared, add its adapter to `build_adapters()` in `app/main.py`.
4. Implement the service method (unimplemented ones return HTTP 501).

## Persistence

1. Add an ORM model subclassing `Base` under `app/adapters/outbound/db/` and
   import it in `db/__init__.py` so Alembic sees it.
2. `./dev.sh revision "add feedback table"` then `./dev.sh migrate`.
3. Write a repository that takes the session factory, expose it via an outbound
   port (`application/ports/`), and hand it to the service in `build_adapters()`.

Raise `DomainError` subclasses from `app/domain/errors.py` for business
failures; `app/adapters/inbound/http_errors.py` maps them to RFC 9457 problem responses.

## Scheduled jobs

Add a job in `app/scheduled_jobs.py`: a task (a use case of yours with
`async def run(self) -> None`) paired with a name and a five-field cron string in UTC
(`ScheduledJob("purge", parse_cron("0 0 * * *"), PurgeOldMessages(...))`, `parse_cron` from
`app/adapters/inbound/cron.py`), returned from `build_scheduled_jobs()`. `./dev.sh run-due-jobs` runs whatever is due, once; in production something
outside the service fires `python -m app run-due-jobs` (the `jobs` image target) on a
clock, for example at midnight UTC. Runs are recorded in the `job_runs` table. This service's one job is `purge-old-feedback`. Details: the
template's README, "Scheduled jobs".

On AWS the `jobs` image is a Lambda function (`app.worker.lambda_handler`, with the Lambda runtime
interface client from `requirements-lambda.txt`). It is invoked by AWS only, with an event naming
one command: `{"command": "run-due-jobs"}` (the nightly trigger), `{"command": "list-feedback"}`
(read-only; the command-line listing, cut after about 400,000 characters with a "more not shown"
line, oldest first), `{"command": "mark-reviewed", "id": "<message id>"}` (marks one message
reviewed, which brings the next ones into the listing) or `{"command": "migrate"}` (`alembic
upgrade head`, run by hand after a Terraform apply; the schema never changes by itself). Any
other command is refused, nothing else in the event is read (`id` only by `mark-reviewed`), and a
command that fails fails the invoke. The
adapter is `app/adapters/inbound/lambda_jobs.py`.

## Publishing the images

The service runs as two Lambda functions from two images: the web image (docker target `prod`, ECR repository `feedback-service-<env>`) and the jobs image (target `jobs`, repository `feedback-service-jobs-<env>`). Repositories use immutable tags: every image is tagged `sha-<12-character commit id>`, and an image that should keep running also gets a release tag starting with `v` (never expired; prod runs a release tag).

- By hand, from a clean checkout with AWS credentials for the target account: `./dev.sh push-image dev <account-id>` pushes the web image, and `./dev.sh push-image dev <account-id> --jobs` the jobs image. Each builds from the committed files and prints the image `digest` and the `image_tag` to record. A release tag goes as the third argument (`./dev.sh push-image prod <account-id> v1`); a release tag that exists must point at the same image, so use a new one for each release.
- From CI, dev: `.github/workflows/publish-image.yml` runs the same two commands on every merge to main, each through its own OIDC role, then points each dev function at its image (`aws lambda update-function-code`, waits for the update; the web job also checks `/feedback/v1/status/readyz`). Repository variables (not secrets): `AWS_ACCOUNT_ID_DEV`; `AWS_ECR_PUSH_ROLE_ARN_DEV`, `AWS_LAMBDA_DEPLOY_ROLE_ARN_DEV` and `LAMBDA_FUNCTION_NAME_DEV` for the web function; `AWS_ECR_PUSH_ROLE_ARN_JOBS_DEV`, `AWS_LAMBDA_DEPLOY_ROLE_ARN_JOBS_DEV` and `LAMBDA_FUNCTION_NAME_JOBS_DEV` for the jobs function. A job whose variables are unset does nothing. A merge to main is therefore a deploy to dev; prod deploys on a release.
- From CI, prod: publishing a GitHub release with a release number (`v1`, `v2`) starts `release.yml`, which is only a trigger. It calls two reusable workflows pinned to `main`: `release-push.yml` pushes both images of the tagged commit as `sha-<commit>` and the release tag, and `release-deploy.yml` points both prod functions at them by digest and checks `https://api.aftertaxlens.com/feedback/v1/status/readyz`. Each waits for approval in its own GitHub environment (`prod-image`, then `prod-deploy`); the AWS roles trust only that environment, a `v*` tag and their own workflow file as it is on `main`. The push job checks the event is a release, the tag is `v` and a number and the commit is already on `main`; the deploy job checks each digest is the image tagged with the release and with the commit's `sha-` tag. Environment variables (not secrets): `AWS_ACCOUNT_ID_PROD`, `AWS_ECR_PUSH_ROLE_ARN_PROD` and `AWS_ECR_PUSH_ROLE_ARN_JOBS_PROD` in `prod-image`; `AWS_ACCOUNT_ID_PROD`, `AWS_LAMBDA_DEPLOY_ROLE_ARN_PROD`, `LAMBDA_FUNCTION_NAME_PROD`, `AWS_LAMBDA_DEPLOY_ROLE_ARN_JOBS_PROD` and `LAMBDA_FUNCTION_NAME_JOBS_PROD` in `prod-deploy`. A function whose variables are unset is skipped with a warning. Each environment's deployment rule must allow `v*` tags, and only the owner may publish releases. Publish releases only from the Releases page, never by pushing a `v` tag from a terminal.

## Health checks

A tag whose operations are all named like liveness/readiness probes (`livez`,
`healthz`, `readyz`, `ready`, ... with or without a `get` prefix) gets a working
service instead of 501 stubs. The service returns a `Health` object and the adapter
maps its `status` onto the response, so the response schema is expected to carry
`status`. Liveness always reports `ok`; readiness runs every `ReadinessProbe` from
`build_adapters()` in `main.py` and answers 503 on the first failure. `DatabaseProbe`
(`SELECT 1`) is wired by default; add a probe per external dependency.

## Upgrading the template

`scripts/`, `tools/service_gen/`, `dev.sh` and `.github/workflows/ci.yml` are owned
by the template. To pull a newer version (see `TEMPLATE_VERSION` for the current one):

```sh
./dev.sh upgrade            # latest main
./dev.sh upgrade v0.2.0     # a tag or branch
```

This replaces those paths, records the version, and runs `sync`. Review the
resulting diff as one PR; the release notes list any manual edits required in
files you own.

The template is fetched from the address in `TEMPLATE_REPO` (written by
`./dev.sh init`; set the `TEMPLATE_REPO` environment variable to override it).
Without that file, it is the template at the same host and scheme as this
repo's `origin`.
