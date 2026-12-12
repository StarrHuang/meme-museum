# Community workflows

## Runtime dependencies

`Flask`, `Flask-SQLAlchemy`, `Pillow`, and `requests` are declared in the root `requirements.txt`. Pillow validates and re-encodes uploaded images; requests calls the configurable moderation service. S3 storage is optional and uses the repository's `museum.storage` adapter when `MUSEUM_S3_BUCKET` is set; install `boto3` for that optional path.

## Moderation adapter

Configure `AI_MODERATION_URL` and `AI_MODERATION_API_KEY` in the deployment environment. Do not commit the key. The endpoint receives a JSON POST with a `text` object and an `images` array. Each image includes its opaque filename, MIME type, and base64 content. Return JSON with:

- `decision`: `low_risk`, `flagged`, `uncertain`, or `prohibited`
- optional `reason`
- optional `risk_categories`, including `real_person_likeness` when detected

`low_risk` static work submissions can auto-publish only when they are derivatives under a published character and every upstream license grants the required operation. New characters, every story, flagged/uncertain items, animations, and published-work edits require a human reviewer. Real-person likenesses cannot be adapted or sent to remix/story generation; prohibited items remain unpublished. Missing configuration, request errors, or invalid responses leave content private as `ai_blocked`; authors can retry from the status page after the service is restored. AI screening is a separate step from the reviewer decision.

Every submission records the contributor's actual-AI-use declaration separately from permissions granted to later users. Reviewers see the declared tool, method, asset credit, source and rights basis. Unknown historical AI use stays unknown. Publishing a work creates a version snapshot with its current license and reuse permissions, contributor, reviewer, and each upstream character/work's permissions as checked at publication time. Later changes do not rewrite earlier snapshots.

The app config may inject `AI_MODERATION_ADAPTER` for tests or an in-process deployment. It may be an object with `moderate(payload=..., image_path=...)` or a callable taking `(payload, image_path)`. Return `True` only for a low-risk result; structured decisions should use the response contract above.

## Routes

All routes are mounted below `/memes/` and accept `en`, `zh`, `es`, `pt`, `fr`, `ja`, or `ko`:

- `/<lang>/join/`, `login/`, `logout/`
- `/<lang>/submit/` for character, work, story, and optional image submission
- `/<lang>/submissions/` for author-visible status and AI retry; `/<lang>/revisions/retry/<id>/` retries blocked Wiki screening
- `/<lang>/review/` for authenticated moderators
- `/<lang>/review/work-edits/` for independent editors and moderators to review work changes
- `/<lang>/review/heritage/` for sourced corrections and appeals
- `/<lang>/revisions/<slug>/` and `revision-history/<slug>/` for canon edits, sourced community history, and sourced relation edges
- `/<lang>/entry-history/<slug>/` and `/<lang>/works/<slug>/history/` for public immutable snapshots, contributor credits, upstream relationships and rights/AI declarations
- `/<lang>/corrections/entry/<slug>/` and `/<lang>/corrections/work/<slug>/` for sourced correction requests; `/<lang>/cases/` shows the signed-in user's requests
- `/<lang>/media/<asset_id>/` for approved media only

Studio handoff uses `sessionStorage['museum:studio-work']` with `image` (PNG data URL), `title`, `body`, `source_slug`, `entry_slug`, `license`, `source_permission`, `created_with_ai`, and `source_allow_remix` / `source_allow_ai` / `source_allow_story` capability flags. The community form revalidates all permissions server side.

Editorial review is separate from community-content review. Use `flask --app wsgi grant-editor-review <handle>` to assign an existing account the `editor` role. Editors can review Wiki proposals, work edits, sourced corrections, and archive history, but cannot approve community character/work submissions or photo covers. Authors cannot review their own submission, revision, correction, appeal, or work edit. Appeals reopen a rejected item for a fresh decision and exclude the original and appeal reviewers.

After database tables have been initialized, run `flask --app wsgi heritage-index` to idempotently seed version snapshots, credits, source records, typed relationships and upstream rights snapshots from existing catalogue rows. The index records published data as found; it does not fetch or assert new source facts. Known curated links come from the exhibit JSON and Milk Frog gallery data. Existing AI use without a declaration remains unknown.
