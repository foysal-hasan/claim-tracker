# Claim tracker

Find the claims in a speech or article, see which you have already checked, and queue the new ones.

![A debate with one claim that was checked before, one possible match and one new claim](docs/images/main.png)

## What it does

Fact-checkers hear the same claims again and again. Paste a speech, an article or a transcript, and see which claims
your team has checked already, with your verdict, your explanation and your source.

- Finds the sentences worth checking and says why it chose each one.
- Compares them with your checked claims: checked before, possible match, or new.
- Collects the rest in a queue, with the claims that were repeated in the most texts first.
- Lets you give a verdict, link a queued claim to an earlier check, or dismiss it.
- Counts where each checked claim was seen again, with the exact quote.
- Reads your existing fact-checks from CSV and writes them back to CSV.

It never says by itself whether a new claim is true. Verdicts come from your team.

![The queue of claims that wait for a check](docs/images/queue.png)

## How it works

```
text ──► sentences ──► claims ──► compared with checked claims ──► checked before: verdict and source
         (rules, or AI if you choose)   │                      ├─► possible match ─┐
                                        │                      └─► new ────────────┴─► queue ──► a person
                                        └─ words, spelling, meaning, and the differences below
```

1. A sentence becomes a claim if it has a figure, a comparison, a cause or a change. Questions, opinions and promises
   count against it.
2. Each claim is compared by words and spelling. Rare words count more, and "fell" and "dropped" count as the same word.
3. A claim is only called "checked before" if nothing speaks against it. Different numbers, currencies or names,
   opposite words such as "highest" and "lowest", a negation, or names compared in another order make it a possible
   match that a person decides.
4. A small language model on your own server also looks for claims with a similar meaning. It can only suggest.

The work runs in the background. If the exact text was counted before, the queue does not change.

## Where AI is used, and how it is checked

AI is off unless you tick the box for a text. Then Claude does two things:

- **It finds the claims.** Code removes a claim if its quote is not in one sentence of the text, if a number, currency,
  direction or negation differs from the quote, or if it names somebody who is not in the text.
- **It judges possible matches.** Code ignores an answer that names a claim that was not offered. It also refuses to
  call two claims the same if one of the differences above was found.

Everything that was removed is listed under the result. Without AI, or when it is not available, the rules do the same
work and the page says so. The model for similar meaning runs locally and sends nothing out.

## How good it is

The quality of finding and matching claims has not been measured on real speeches. Tests cover 18 pairs of invented
sentences: 13 that must not be called the same claim, and 5 that must not raise a warning, plus the example debate:

```sh
uv run pytest -q tests/unit/test_claim_tracker.py
```

These are examples chosen by the developer, so they do not say how often it is wrong on your texts. The answers of the
live model have not been tried; the checks on them were tested with prepared answers.

## Try it with the API

Create a key on the account page.

```sh
curl -X POST http://127.0.0.1:8000/api/v1/claim-tracker/documents \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"title": "Council debate", "text": "Rents in Tarnmouth rose by 18% since 2022. Rents in Oldhaven rose by 18% since 2022. I love our parks."}'
```

```json
{"id": "01a2a6a3-66ab-7c5a-97c7-de09d56fdca6", "title": "Council debate", "status": "working", "results": [], ...}
```

Read it until the status is not `working`:

```sh
curl http://127.0.0.1:8000/api/v1/claim-tracker/documents/01a2a6a3-66ab-7c5a-97c7-de09d56fdca6 \
  -H "Authorization: Bearer $KEY"
```

```json
{"status": "ready", "recorded": true, "results": [
  {"claim": "Rents in Tarnmouth rose by 18% since 2022.", "status": "repeat", "found_by": "rules",
   "matches": [{"text": "Rents in Tarnmouth rose by 18% since 2022", "verdict": "mostly true", "score": 1.0,
                "source_url": "https://register.tarnmouth.example/rents-2026", "checked_on": "2026-10-02", ...}]},
  {"claim": "Rents in Oldhaven rose by 18% since 2022.", "status": "possible",
   "matches": [{"text": "Rents in Tarnmouth rose by 18% since 2022", "score": 0.79,
                "cautions": ["names differ (Oldhaven and Tarnmouth)"], ...}]}
], ...}
```

## Limits

- **English.** Texts in other Latin scripts are read, but the word lists are English, so mostly claims with figures are
  found. Texts mostly in other scripts are refused.
- A text can have 200,000 characters, or 60,000 with AI. The first 200 claims of a text are shown.
- A CSV can have 5,000 rows and 5 MB, in UTF-8 with commas. Links must start with `http://` or `https://`.
- The plan limits checked claims, texts and open queue entries: 500, 5,000 or 20,000 of each.
- The rules miss claims without a figure, comparison, cause or change, and claims spread over two sentences.
- "Checked before" can still be wrong. A period that is not a name or a number, such as "last year" said in another
  year, is not noticed. Read the date of the check.
- A name that opens a sentence is only compared if the other sentence opens with another name.
- A text keeps the verdicts of the day it was checked. A later correction does not change it.
- A dismissed claim comes back to the queue when another text repeats it.

## Data and privacy

- **The text you paste** is stored only until its check is complete. It stays if the check failed or if AI was asked
  for and not available, so that you can check again.
- **Claims, quotes, titles and verdicts** are stored until you delete them. Everybody in your organization sees them and
  can change them, with the email address of whoever added a text or changed a claim last.
- **Anthropic** receives the text, its possible matches and their earlier claims, only if you choose AI.
- **Deleting a text** removes its quotes and the queued claims that were seen nowhere else. Checked claims stay.
  Deleting a checked claim removes where it was seen, but texts keep a copy in their result until you delete them.


## Run it on your computer

Needs [uv](https://docs.astral.sh/uv/) and Docker or Podman.

```sh
uv sync
deploy/dev.sh up                                                        # database, Redis, migrations
uv run uvicorn --factory entrypoints.api:create --port 8000 --reload    # http://127.0.0.1:8000
uv run platform-worker                                                  # in a second terminal
```

Sign up on the page. Without a mail server, the link to confirm your address is printed in the worker's log.
Everything except the AI features works without a key. To switch them on, set `ANTHROPIC_API_KEY` for the worker.

## Put it online

```sh
deploy/setup.sh                 # asks for domain, email and AI settings; creates passwords
deploy/deploy.sh --monitoring   # builds, backs up, migrates and starts everything with HTTPS
```

One server with 2 CPUs and 4 GB memory is enough to start. [docs/OPERATIONS.md](docs/OPERATIONS.md) covers the first
deployment, updates and undoing them, backups and restore, and what to do when something is wrong.

## What it comes with

| Part | What it does |
|---|---|
| Accounts | Sign-up, email confirmation, password reset, teams with roles, API keys, history |
| Separate customers | Every query names the customer, and Postgres row-level security enforces it again |
| AI spending limits | Per customer and for the whole service, reserved before each call |
| Background jobs | A queue in Postgres, saved together with the change that needs it |
| Monitoring | Grafana dashboard, Prometheus, and warnings by email: errors, speed, jobs, AI cost, database, disk, backups |
| Backups | Every day, checked when they are made, with a tested restore script |
| Build | GitHub checks lint, types and all tests against real Postgres and Redis, then publishes the image |

## Code

```
src/
  products/claim_tracker/
    domain/             rules and calculations, without any framework
    application/        use cases, and the interfaces they need
    infrastructure/     Postgres and other outside systems
    api/  web/          HTTP routes, pages
  foundation/           accounts, limits, jobs, AI access, in the same layers
  entrypoints/          API server, worker, operator's commands
migrations/  deploy/  tests/  docs/
```

- [API](docs/API.md): every route. A running service describes each field at `/docs`.
- [Architecture](docs/ARCHITECTURE.md): how the parts work together, and why.

```sh
uv run ruff check . && uv run mypy && uv run pytest -q -n 4    # needs deploy/dev.sh up
```

## Not included

- Payments. Plans exist and are enforced; an operator sets them with `platform-admin set-plan`.
- Terms of service and a privacy policy. You need both before you take customers. Customers' texts are sent to
  Anthropic for the AI features, so name it as a processor of their data.
- Two-factor sign-in, single sign-on, and running on more than one server without changes to `compose.yaml`.

This repository is generated from a larger one that shares the foundation between products.
