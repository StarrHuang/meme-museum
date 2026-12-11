# Community workflows

## Runtime dependencies

`Flask`, `Flask-SQLAlchemy`, `Pillow`, and `requests` are declared in the root `requirements.txt`. Pillow validates and re-encodes uploaded images; requests calls the configurable moderation service. S3 storage is optional and uses the repository's `museum.storage` adapter when `MUSEUM_S3_BUCKET` is set; install `boto3` for that optional path.

## Moderation adapter

Configure `AI_MODERATION_URL` and `AI_MODERATION_API_KEY` in the deployment environment. Do not commit the key. The endpoint receives a JSON POST with a `text` object and an `images` array. Each image includes its opaque filename, MIME type, and base64 content. Return JSON with:

- `decision`: `low_risk`, `flagged`, `uncertain`, or `prohibited`
- optional `reason`
- optional `risk_categories`, including `real_person_likeness` when detected

`low_risk` submissions can auto-publish only when they are derivative works under a published character and every upstream license grants the required operation. New characters, stories with source/ownership context, Wiki proposals, flagged/uncertain items, and animations require human review. `prohibited` real-person likeness submissions are not publishable. Missing configuration, request errors, or invalid responses leave content private as `ai_blocked`; authors can retry from the status page after the service is restored.

The app config may inject `AI_MODERATION_ADAPTER` for tests or an in-process deployment. It may be an object with `moderate(payload=..., image_path=...)` or a callable taking `(payload, image_path)`. Return `True` only for a low-risk result; structured decisions should use the response contract above.

## Routes

All routes are mounted below `/memes/` and accept `en`, `zh`, `es`, `pt`, `fr`, `ja`, or `ko`:

- `/<lang>/join/`, `login/`, `logout/`
- `/<lang>/submit/` for character, work, story, and optional image submission
- `/<lang>/submissions/` for author-visible status and AI retry; `/<lang>/revisions/retry/<id>/` retries blocked Wiki screening
- `/<lang>/review/` for authenticated moderators
- `/<lang>/revisions/<slug>/` and `revision-history/<slug>/` for canon edits, sourced community history, and sourced relation edges
- `/<lang>/media/<asset_id>/` for approved media only

Studio handoff uses `sessionStorage['museum:studio-work']` with `image` (PNG data URL), `title`, `body`, `source_slug`, `entry_slug`, `license`, `source_permission`, `created_with_ai`, and `source_allow_remix` / `source_allow_ai` / `source_allow_story` capability flags. The community form revalidates all permissions server side.
