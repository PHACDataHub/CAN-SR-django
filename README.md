# Django CAN-SR

## Docker

For the local Docker quick start, detailed commands, and production-container
layout, see [docker.md](docker.md).

## Configuring dev environment

1. install python3.13
2. Optional (sqlite won't support all features needed) install postgresql
3. Also optional: install [grobid](#grobid) with docker 

**setup virtualenv**

In repo root, 

1. `python -m venv venv`
2. `venv\Scripts\activate` (windows) or `source venv/bin/activate` (linux)
3. `pip install -r requirements.txt -r requirements_dev.txt`

**Set up DB and user**

Depending on which features you're using, postgres is optional, you can also optionally just use the postgres admin user instead too

1. psql -U postgres -c "CREATE ROLE hail_django_db_user with login"
2. psql -U postgres -c "ALTER ROLE hail_django_db_user createdb"
3. createdb -U hail_django_db_user hail_django_db

**populate DB**

1. `python manage.py migrate`
2. `python manage.py loaddata my_app/fixtures/language_models.yaml`
3. `python manage.py runscript my_app.scripts.dev`


## Developing with all dependencies from your phac machine

1. Configure your .env 
    - `USE_SQLITE=True` (postgres may be preferred for certain cases)
    - `GROBID_URL=...` ask around for this
    - LLM:
        - `LLM_MODE=azure`
        - `AZURE_OPENAI_MODE=entra`
        - `AZURE_OPENAI_ENDPOINT=...` ask around for this
    - Figure extraction docint
        - `FIGURE_EXTRACTION_MODE=azure_doc_int`
        - `AZURE_DOC_INT_MODE=entra`
        - `AZURE_DOC_INT_ENDPOINT=...` ask around for this
2. Before running `runserver`, run `az login` and use the "development" project

## General documentation

- See docs written for AI in [copilot-instructions.md](.github/copilot-instructions.md), for code-style, decisions, how to write and run tests, etc. 


## Debugging

As long as you're not doing anything async, you can drop `import IPython; IPython.embed()` anywhere in the code to get an interactive prompt to inspect variables, run code, etc. This is great for tests and live server debugging, but if requests keep happening while you're debugging, the prompt can break and you may have to reset the server (or the parent terminal) process.


## Manually running auto-formatting

In the case your CI is failing due to formatting issues, you can run the following commands to fix them all.

1. `isort src --settings-path pyproject.toml`
2. `black src/ --config pyproject.toml`


# Starter src/.env file


```env
DEBUG=True
ENABLE_DEBUG_TOOLBAR=True
ALLOWED_HOSTS=*
INTERNAL_IPS=127.0.0.1
SECRET_KEY=abcdefg
IS_LOCAL_DEV=True

PHAC_ASPC_SESSION_COOKIE_AGE=99999999 # this doesn't seem to work?
PHAC_ASPC_SESSION_COOKIE_SECURE=0

USE_SQLITE=True
# OR, for postgres:
TEST_DB_NAME=hail_django_db_test
DB_NAME=hail_django_db
DB_USER=hail_django_db_user
DB_PASSWORD=""
DB_HOST=localhost
DB_PORT=5432


LLM_MODE=local

GROBID_URL=dev

USE_IMMEDIATE_TASKS=1
```

# Configuration of advanced features 

## Background tasks

Background tasks use django's new task system. This is swappable based on the env var `USE_IMMEDIATE_TASKS`. 
1. If `USE_IMMEDIATE_TASKS=True`, then tasks will be executed immediately in the same runserver process. This is just for development
2. Otherwise, the app uses the [django-tasks-db](https://github.com/RealOrangeOne/django-tasks-db) library.
    - These won't run without a separate worker process. Run `python manage.py db_worker --batch --no-reload` for a single batch, or `python manage.py db_worker --interval=10 --no-reload` for a continuous worker.

## Grobid

1. get grobid running, e.g. with docker:
```bash
docker run --rm --init --ulimit core=0 -p 8070:8070 grobid/grobid:0.9.0-crf
```
2. add `GROBID_URL=http://localhost:8070/` to your .env

If you don't want to use grobid, just keep `GROBID_URL=dev`, this will use a dummy client that returns canned responses.

You can check LLM configuration and connection by running `python -m manage check_grobid <path_to_pdf>`, if successful it will print extracted json (raw xml, coordinates, pages) to the console, so you may want to pipe it to a file instead, e.g. `python -m manage check_grobid <path_to_pdf> > output.json`


## LLM configuration

Three modes are supported:

1. using nothing at all (dummy dev client)
2. using local ollama instance
3. using Azure OpenAI

```
LLM_MODE=local
OLLAMA_URL=http://localhost:11434
```

Available models are loaded from the database. From `src/`, populate them with
`python -m manage loaddata my_app/fixtures/language_models.yaml`.

Azure OpenAI supports API-key and Entra authentication:

```env
LLM_MODE=azure
AZURE_OPENAI_MODE=key
AZURE_OPENAI_API_KEY=...
AZURE_OPENAI_ENDPOINT=https://example.openai.azure.com
```

You can check LLM configuration and connection by running `python -m manage check_llm` which will attempt to make a test call to the configured LLM

## Azure Blob media storage

Uploaded PDFs and extracted figure files can be stored in Azure Blob Storage
with `django-storages`, authenticated via Microsoft Entra ID.

Configuration:

```env
MEDIA_STORAGE_MODE=azure
AZURE_STORAGE_ACCOUNT_NAME=<storage-account-name>
AZURE_STORAGE_MEDIA_CONTAINER=<storage-account-container-name>
```

## Live browser tests

Selenium tests live in `src/tests/selenium/` and are excluded from normal pytest runs.
They use Chrome in headless mode and a live Django server. Install the optional
dependency and have Chrome available, then run from the repository root:

```bash
./venv/bin/python -m pip install -r requirements_selenium.txt
cd src
../venv/bin/python -m pytest -m selenium tests/selenium/
```

The browser tests use a transactional test database so requests from the browser
see records created through the ORM. Run them separately from regular tests,
especially when using PostgreSQL and a reused test database.
CI runs this suite as a separate Selenium job against PostgreSQL.

Visual baselines are committed in `src/tests/selenium/baselines/`. To run the
visual test locally, from `src/` use:

```bash
../venv/bin/python -m pytest -m selenium tests/selenium/test_visual.py
```

To intentionally replace a baseline, run the same command with
`--update-visual-baselines`, then commit the new PNG. This flag is disabled in CI.
The default threshold of `0.005` allows up to 0.5% of pixels to differ, where
a pixel counts as different if any RGB channel differs by more than 20 levels.
Different image dimensions always fail. On failure, `test-results/visual/`
contains the expected, actual, and highlighted diff images; the Selenium CI
job uploads them as the `visual-regression-diffs` Actions artifact.
On same-repository pull requests, failed comparisons also update one bot comment
with the count and artifact link. For up to eight failures it can preview five
diffs; for more than eight, the comment points to the complete artifact. To
enable inline previews, configure the `VISUAL_REGRESSION_TOKEN` Actions secret
with a PAT from a bot account that has write access to this repository. GitHub's
default Actions token can post the summary but cannot upload images through
`gh pr comment --attach`. Fork pull requests retain the artifact without a bot
comment, because write credentials are not exposed to their workflows. The
same artifact-only behavior applies to Dependabot pull requests.

When authoring selenium tests, make sure not to import selenium at the top level, this will break environments that don't support selenium, like the regular CI jobs. 

Selenium tests take screenshots. Some are compared against baseline images to detect visual regressions, others aren't compared at all and are just generated for convenience (e.g. for manual inspection), these go into `<repo-root>/test-results/visual/snapshots/`

### Playwright

Run the opt-in Playwright suite from the repository root after configuring the
usual Django test environment.

```bash
./venv/bin/python -m pip install -r requirements_playwright.txt
./venv/bin/python -m playwright install --only-shell chromium
cd src
../venv/bin/python -m pytest -m playwright tests/playwright/
```

Each test gets a fresh browser context. Screenshots for manual inspection go
directly into `test-results/playwright/`. Filenames use
`[component][case][variant][state].png`, with the variant included for
parametrized tests. For example,
`[detail-modals][answer-to-citation-nested-modal][l1][child-modal].png`.
Search for a tag such as `[detail-modals]` or `[download-failed]`, or sort
the directory by date modified. Reruns overwrite the matching PNGs.
Use `save_screenshot("state", element=locator)` to capture a component such
as a question panel, progress row, or pagination control. Omitting the
locator captures the current viewport.

The local Django server handles one request at a time on the same database
connection as pytest's `db` fixture. Browser requests can see uncommitted ORM
setup, participate in nested `transaction.atomic()` savepoints, and have their
writes rolled back at test teardown. Polling is disabled by default. Wait for
the browser's response or the resulting UI update before issuing ORM queries.
Tests in `tests/playwright/live/` use Django's threaded live server and
committed data, with pytest flushing the database between tests. Use that
fixture for overlapping requests or a real commit, such as when testing an
`on_commit()` callback. The polling tests enable polling explicitly.

The scenarios in `tests/playwright/live/ported/` use a Playwright-backed
browser helper to retain the Selenium scenarios' assertions and capture
points. New tests can use Playwright's `page` and locators directly.

CI runs Playwright against PostgreSQL in a separate job and uploads
`playwright-snapshots`. Visual comparisons with a mismatch produce a
`playwright-visual-regression-diffs` artifact containing the expected,
actual, and highlighted diff images. Eligible pull requests get a separate
Playwright comment based on that artifact, including when pytest marks the
renderer-sensitive login comparison as an expected failure. The existing
`VISUAL_REGRESSION_TOKEN` also enables inline Playwright diffs.

## Calculating code coverage 

From the `src/` directory run the following
1. `coverage run --source=. -m pytest tests/`
2. `coverage html -i`
3. `python -m http.server 1337`
4. visit `http://localhost:1337/htmlcov/` and dig into modules to see which individual line coverage


## Generating fake data (low quality)

This is just to test the system with low-quality, synthetic questions and AI/Human answers. Great for seeing counts and modals, not great for testing AI flows because those require more realistic questions. 
```
./venv/bin/python src/manage.py runscript my_app.scripts.gen_fake_data_for_review --script-args REVIEW_ID STAGE
```
STAGE can be `L1`, `L2`, `PARAM`, or `RESET` (case-insensitive;
`parameter` also works).


## Versions and changelog

Commits on `master` must follow [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/).
The **Conventional commit title** check validates every PR title, including bot
PRs. Use squash merging with the PR title as the squash commit title so the
validated title becomes the commit that release-please reads. Direct pushes
must follow the same convention.

After pushes to `master`, release-please opens or updates one release PR with
`version.txt`, `CHANGELOG.md`, and `.release-please-manifest.json`. Merging that
PR advances the version displayed in the page footer after deployment. The
version is loaded once when Django starts; restart the application processes
after deploying an updated `version.txt`. The starting baseline is `1.0.0`;
historical commits before the introduction of the
manifest are excluded. No GitHub releases or tags are created.

| Commit type | Version change |
| --- | --- |
| `feat:`, `style:` | Major, e.g. `1.2.3` → `2.0.0` |
| `fix:` | Minor, e.g. `1.2.3` → `1.3.0` |
| `chore:` | No release on its own; included in the next release's technical notes |
| Everything else, including `docs:`, `test:`, and custom types | Patch, e.g. `1.2.3` → `1.2.4` |

These are project-specific rules, implemented by the workflow's `commit-types`
versioning strategy. The commit type determines the bump even when it includes
`!` or a `BREAKING CHANGE:` footer: `fix!:` still bumps minor and `chore!:`
still does not trigger a release.

Each release groups its notes into **User-facing changes** (`feat`, `fix`,
`style`, `perf`, `revert`) and **Tech-only changes** (`chore`,
`refactor`, `test`, `docs`, `build`, `ci`, `deps`). Both sections are shown when
they contain entries. Clients can focus on the user-facing section.
This grouping does not change version rules: `docs:` and `test:` trigger
patches, while only `chore:` waits for the next release.
The workflow gates release creation separately from changelog visibility so
chore notes can be shown without triggering releases themselves.

Scopes are optional, e.g. `feat(screening): add filters`. A batch uses the
largest applicable bump, so merging a feature and a fix before the release PR
produces one major bump. Custom types are accepted by the title check, trigger
patch releases, and appear in the technical section by default. Add an entry
to `changelog-sections` in `release-please-config.json` to change their section.

The PR-only workflow uses the most recent commit changing the version manifest
as its release boundary and clears `autorelease: pending` from merged release
PRs. This allows subsequent release PRs without publishing tags or releases.
Do not manually edit the manifest or `version.txt`; let release-please keep
them synchronized. Generated version comparison links refer to version tags;
these links will not resolve unless matching tags are created separately.
Individual commit links still work.

### Editing the changelog manually

Entries added to already merged version sections in `CHANGELOG.md` are
preserved when release-please prepends the next version. Use a `chore:` PR for
these edits and retain the version headings. An open release PR's newly
generated section can be regenerated on subsequent pushes, so edits made
directly on that branch may be overwritten. Prefer correcting an entry after
merging, or include the desired wording in the original conventional commit.
If a release PR is already open when a manual changelog edit lands, merge
`master` into its branch before merging it to preserve the edit.
