# Data Schema Specification — MVP

## 1. Principles

Inventory display groups are derived from category and subtype through the shared garment catalog. `item_group`, `display_name_vi`, and `group_label_vi` are response projections, not persisted columns. Pants and skirts retain the `bottom` composition role; shoes and sandals retain `footwear`. Existing custom/legacy subtype values are preserved; no migration is required for the catalog.

- PostgreSQL MUST store relational metadata and relationships for the application. The same Alembic migrations MUST also run on SQLite, which the offline test suite and evaluation tools use. Image bytes MUST reside in ObjectStorage.
- Entity identifiers MUST use UUID strings.
- Timestamps MUST be stored in UTC.
- JSON columns SHOULD contain only small bounded structures.
- String lengths are enforced by PostgreSQL but not by SQLite, so every API field stored in a bounded column MUST be validated to that bound before persistence.
- A PostgreSQL database is created empty at the Alembic head. Existing SQLite data is moved with `backend/scripts/copy_database.py`, which requires both databases at the head and an empty target; changing the connection string alone does not move data. Data migrations that rewrite legacy rows (revision `0011`) apply only to SQLite databases created before PostgreSQL support.
- API/domain code MUST validate canonical enums defined by the executable schema source of truth.

## 2. Entity Overview

```text
users
  |-- user_preferences
  |-- ingestion_batches -- ingestion_detections -- media_assets
  |-- orphan_media_cleanups
  |-- wardrobe_items ---- item_media
  |                    -- wardrobe_retrieval_documents
  |-- outfit_recommendations -- outfit_items
  |                         |-- ratings
  |                         |-- wear_logs
  |                         |-- tryon_renders
  |-- feedback_prompt_state
  |-- feedback_suppressed_sessions
  |-- feedback_delivered_outfits
  |-- auth_sessions
invite_codes            (no owner; consumed at registration)
usage_counters          (scope = user id or "global")
```

## 3. Tables

### 3.1 `users`


| Field | Type/constraint |
| :--- | :--- |
| `id` | Primary-key UUID string |
| `email` | Unique, stored in lower case; null for header-mode development users |
| `full_name` | Nullable string |
| `password_hash` | Nullable Argon2id hash (up to 255 characters); an account without one cannot sign in |
| `email_verified_at` | Nullable UTC datetime; required to sign in when `EMAIL_VERIFICATION_REQUIRED` is true. Migration `0017` set it for every account that already had a password |
| `created_at`, `updated_at` | UTC datetime |

### 3.2 `user_preferences`

| Field | Type/constraint |
| :--- | :--- |
| `user_id` | Primary key and foreign key to `users` |
| `styles`, `color_palettes`, `priorities` | JSON arrays |
| `avoid_colors`, `avoid_styles`, `fit_preferences` | JSON arrays |
| `learned_feature_weights` | Versioned JSON object |
| `ratings_count` | Integer >= 0 |
| `updated_at` | UTC datetime |

### 3.3 `ingestion_batches`

| Field | Type/constraint |
| :--- | :--- |
| `id`, `user_id` | Primary key and indexed foreign key |
| `input_kind` | `unknown`, `single_item`, `multi_item`, `worn_outfit`, `cluttered` |
| `status` | `uploaded`, `processing`, `needs_review`, `confirmed`, `failed`, `expired` |
| `confirmation_token`, `confirmation_fingerprint` | Nullable replay identity and SHA-256 digest of the confirmed detection payload; set atomically with `confirmed` |
| `quality_warnings` | JSON array |
| `created_at`, `expires_at` | UTC datetime |

### 3.4 `ingestion_detections`

| Field | Type/constraint |
| :--- | :--- |
| `id`, `user_id`, `ingestion_batch_id` | Primary key and foreign keys |
| `crop_media_asset_id` | Nullable foreign key to `media_assets` until crop creation succeeds |
| `bounding_box` | JSON array `[x_min, y_min, x_max, y_max]`, normalized to `[0,1]` |
| `raw_bounding_box` | Nullable original normalized detector rectangle before automatic margin/manual edits; unknown for historical rows and fallback detections |
| `source_media_asset_id` | Nullable foreign key to the original `media_assets.id`; ingestion and crop-edit services MUST validate the same owner and batch. Legacy single-original batches are backfilled; ambiguous multi-original batches remain null. |
| `proposed_attributes` | Validated JSON object |
| `field_confidence` | JSON object with values in `[0,1]` |
| `status` | `proposed`, `accepted`, `rejected` |
| `created_at`, `updated_at` | UTC datetime |

### 3.5 `media_assets`

| Field | Type/constraint |
| :--- | :--- |
| `id`, `user_id`, `ingestion_batch_id` | Primary key and foreign keys; batch is nullable for generated assets |
| `kind` | `original`, `crop`, `thumbnail`, `tryon`, `moodboard` |
| `bucket`, `object_key` | Private storage location |
| `mime_type`, `size_bytes`, `width`, `height`, `sha256` | Validated media metadata |
| `created_at`, `deleted_at` | UTC datetime |

### 3.6 `wardrobe_items`

| Field | Type/constraint |
| :--- | :--- |
| `id`, `user_id`, `ingestion_batch_id` | Primary key and foreign keys; ingestion batch MAY be nullable for manual creation |
| `ingestion_detection_id` | Nullable, unique ownership-scoped foreign key to `ingestion_detections`; null for manual creation |
| `category` | `top`, `bottom`, `dress`, `footwear`, `outerwear`, `accessory` |
| `sub_category` | Normalized string |
| `primary_color`, `secondary_color` | Canonical color; secondary is nullable |
| `pattern`, `material`, `style`, `fit` | Normalized strings |
| `formality_level`, `comfort_level`, `silhouette_level` | Integer 1–5 with database CHECK constraints |
| `length` | One of `cropped`, `waist`, `hip`, `long`. Bottoms and dresses store only `cropped` or `long`; a missing value defaults from the subtype (see `FASHION_KNOWLEDGE_BASE.md` §2.4) |
| `season`, `weather_suitability` | JSON arrays |
| `functional_flags` | JSON array restricted to the canonical taxonomy; known aliases (for example `waterproof`) are mapped before persistence |
| `free_text_tags` | User-confirmed JSON array |
| `field_confidence` | JSON object |
| `is_active`, `is_user_confirmed` | Boolean |
| `times_worn`, `last_worn_at` | Derived/cache fields |
| `created_at`, `updated_at`, `deleted_at` | UTC datetime |

### 3.7 `item_media`

This table links `wardrobe_item_id`, `media_asset_id`, ownership key `user_id`, and `role` (`primary`, `alternate`, `thumbnail`). The `(wardrobe_item_id, media_asset_id)` pair MUST be unique. Composite foreign keys MUST enforce that the item and media asset have the same `user_id`.

The image shown for an item (`media_url` in the wardrobe API, `image_url` in recommendations, outfit details, and saved outfits) is the linked asset that is not soft-deleted with the highest-priority role, in the order `primary`, `thumbnail`, `alternate`. When every linked asset is soft-deleted, the URL is `null`. This rule is implemented once, in `backend/app/services/item_media.py`.

### 3.7.1 `wardrobe_retrieval_documents`

This derived table stores one deterministic retrieval document per active, user-confirmed wardrobe item. `wardrobe_item_id` is the primary key, `user_id` is indexed, `searchable_text` contains normalized item attributes, `metadata_snapshot` contains the bounded retrieval metadata, and `updated_at` records the latest refresh. A composite foreign key MUST enforce that the document and item have the same owner. Confirmation and item updates MUST upsert the document in the same transaction; soft deletion MUST remove it.

### 3.8 `outfit_recommendations`

| Field | Type/constraint |
| :--- | :--- |
| `id`, `user_id` | Primary-key UUID and owner |
| `request_id` | Indexed request identifier: the client idempotency key (up to 64 characters) or a generated UUID |
| `user_query` | Text |
| `context_snapshot` | Validated JSON object |
| `explanation_vi` | Vietnamese user-facing text |
| `fashion_score`, `personalization_score`, `composite_score` | Float in `[0,1]` |
| `rank` | Integer 1–3 |
| `is_bookmarked` | Boolean |
| `rule_version` | Version string |
| `created_at`, `updated_at` | UTC datetime |

`context_snapshot` also retains internal `_applied_preferences`, `_request_location` (raw request location, including null), `_warnings`, and `_agent_trace` for retry reconstruction and trace auditability. These reserved fields are not additional public context fields.

### 3.8.1 `recommendation_requests`

One row binds `(user_id, request_id)` as a composite primary key to a SHA-256 `fingerprint` of the validated query/location, nullable JSON `response_data`, and UTC `created_at`. `user_id` references `users`; request keys support up to 64 characters. Binding is atomic. The complete successful recommendation response and feedback delivery decision MUST commit together. Failed/clarification attempts may leave a binding without a response; persisted recommendations are replayed only after active ownership and slot validation.

Migration 0014 normalizes garment profiles created before the Tier-1 taxonomy: aliased functional flags are mapped to canonical values and unrecognized flags move to `free_text_tags`; rows still at the 0008 default `silhouette_level = 3` take the silhouette stated by their `fit`/subtype text; bottoms and dresses with `waist`/`hip` length take the subtype-derived `cropped`/`long`. Retrieval documents of changed items are rebuilt. The migration is data-only and its downgrade is a no-op.

Seed wardrobe identifiers are deterministic UUID v5 values derived from frozen golden-item names. Migration 0011 remaps only the golden owner's legacy identifiers, preserving item media, outfit items, retrieval documents, and structured identifiers inside owned snapshots/replay responses. It MUST reject collisions and MUST NOT rewrite free text or storage keys. It does not reseed or reset attributes, ratings, or wear history.

### 3.9 `outfit_items`


This table links `outfit_id`, `wardrobe_item_id`, ownership key `user_id`, and `slot_role`. Supported roles are `top`, `bottom`, `dress`, `footwear`, `outerwear`, and `accessory`. The `(outfit_id, wardrobe_item_id)` pair MUST be unique. Composite foreign keys MUST enforce that the outfit and wardrobe item have the same `user_id`.

### 3.10 `ratings`

| Field | Type/constraint |
| :--- | :--- |
| `id`, `user_id`, `outfit_id` | Primary/foreign keys; `(user_id, outfit_id)` MUST be unique |
| `stars` | Integer 1–5 |
| `source` | `prompted` or `manual` |
| `created_at`, `updated_at` | UTC datetime |

MVP MUST NOT define a Like/Dislike `feedback_type`.

### 3.11 `feedback_prompt_state`

| Field | Type/constraint |
| :--- | :--- |
| `user_id` | Primary/foreign key |
| `eligible_count_since_prompt` | Integer >= 0 |
| `next_threshold` | Integer 5–10 |
| `cooldown_remaining` | Integer >= 0 |
| `last_prompted_at`, `last_rated_at` | Nullable UTC datetime |

### 3.12 `feedback_suppressed_sessions`

Stores sessions for which proactive feedback prompts have been suppressed following a rating event:
- `user_id`: Foreign key to `users.id` (part of composite primary key).
- `client_session_id`: UUID string (part of composite primary key).
- `created_at`: UTC datetime.
Supports independent session suppression across multiple tabs/devices without overwriting.

### 3.13 `feedback_delivered_outfits`

Tracks distinct outfit recommendations delivered to the user to guarantee that regenerating or retrying the same outfit ID does not increment the feedback cadence counter:
- `id`: Primary-key UUID.
- `user_id`: Foreign key to `users.id`.
- `outfit_id`: Foreign key to `outfit_recommendations.id`.
- `request_id`: Request identifier, up to 64 characters.
- `delivered_at`: UTC datetime.
- Unique constraint: `(user_id, outfit_id)`.

### 3.14 `wear_logs`

One record represents a user-confirmed wear action: `id`, `user_id`, `outfit_id`, `worn_at`, `requested_worn_at`, and `idempotency_key`.
- `requested_worn_at`: Optional UTC datetime storing the client-requested timestamp for conflict detection.
- `idempotency_key`: Optional/nullable UUID string (36), unique per user via `uq_wear_logs_user_idempotency` (`user_id`, `idempotency_key`).
- Item usage MUST be derived through `outfit_items`; the implementation SHOULD NOT create a separate wear record for every item in the outfit.

### 3.15 `tryon_renders`

Fields: `id`, `user_id`, `outfit_id` (nullable), `media_asset_id` (nullable), `provider`, `model`, `fallback_used`, `duration_ms`, `status` (`ready` or `failed`; the column also accepts `processing`, which the synchronous API never writes), `avatar_id` (nullable UUID string), `selected_item_ids` (JSON array of item IDs), `cache_key` (nullable string index for try-on caching), `render_mode` (`virtual_tryon`, `lookbook`, or `moodboard`; whether a preset or a personal avatar was used is recorded by `avatar_id`), `error_code` (nullable string), and `created_at`.

### 3.16 `orphan_media_cleanups`

Stores a durable cleanup manifest **before** a storage upload. Fields are `id`,
`user_id`, `bucket`, `object_key`, `retry_count`, `last_error`, `created_at`, and
`not_before`. The manifest is deleted in the same transaction that commits the
media asset and its owner. A failed upload or failed database commit leaves it
for scheduled cleanup. Cleanup may start at `not_before` to avoid deleting an
in-flight upload and MUST keep retrying failed deletions until they succeed.

### 3.17 `tryon_avatars`

Stores user full-body avatar images and preset model configurations. Fields are `id`,
`user_id`, `name` (display name), `preset_gender` (nullable `male` or `female` for preset
models), `media_asset_id` (nullable for built-in preset models), `is_preset` (boolean),
`is_default` (boolean), `consent_at` (nullable datetime recording user consent),
`created_at`, and `deleted_at` (nullable datetime for soft deletion).

Deleting a user avatar sets `deleted_at` on the avatar, deletes the `tryon_renders`
rows whose `avatar_id` matches, and soft-deletes the media assets of the avatar and of
those renders. Their storage objects are recorded in `orphan_media_cleanups` in the
same transaction, then deleted; a manifest is removed only after its object is gone.

### 3.18 `auth_sessions`

| Field | Type/constraint |
| :--- | :--- |
| `id` | Primary-key UUID string |
| `user_id` | Foreign key to `users.id`; indexed |
| `token_hash` | Unique SHA-256 hex digest (64 characters) of the cookie token; the token itself is never stored |
| `created_at`, `expires_at` | UTC datetime; a session is valid only before `expires_at` |
| `revoked_at` | Nullable UTC datetime set on sign-out or credential reset |

### 3.18.1 `account_tokens`

| Field | Type/constraint |
| :--- | :--- |
| `id` | Primary-key UUID string |
| `user_id` | Foreign key to `users.id`; indexed with `purpose` |
| `purpose` | `verify_email` or `reset_password` |
| `token_hash` | Unique SHA-256 hex digest of the emailed token |
| `created_at`, `expires_at` | UTC datetime |
| `used_at` | Nullable UTC datetime; set when the token is consumed or retired by a newer token |

Deleting an account removes every row with its `user_id` in every table, its `usage_counters` rows and the `users` row, after removing every storage object referenced by its `media_assets` and `orphan_media_cleanups` rows.

### 3.19 `invite_codes`

| Field | Type/constraint |
| :--- | :--- |
| `code_hash` | Primary key; SHA-256 hex digest of the code given to a pilot participant |
| `note` | Nullable label, up to 200 characters |
| `max_uses` | Integer, at least 1 |
| `used_count` | Integer, `0 <= used_count <= max_uses`; incremented atomically by a successful registration |
| `expires_at` | Nullable UTC datetime |
| `created_at` | UTC datetime |

Codes are created by the operator with `backend/scripts/create_invite_code.py`, which prints the code once.

### 3.20 `usage_counters`

| Field | Type/constraint |
| :--- | :--- |
| `scope`, `day`, `metric` | Composite primary key. `scope` is a user id or `global`; `day` is the `QUOTA_TIMEZONE` calendar date; `metric` is `chat`, `ingestion_image` or `tryon` |
| `count` | Integer, at least 0 |

A reservation increments the user and global rows in one transaction with a conditional upsert (`ON CONFLICT ... DO UPDATE ... WHERE count + n <= limit`), so concurrent requests cannot exceed a limit. Rows are not linked to `users` by a foreign key because of the `global` scope.

## 4. Relational Invariants

- **INVARIANT:** An outfit and every wardrobe item within it have the same `user_id`.
- **INVARIANT:** A rating, wear log, or try-on render references a persisted outfit or wardrobe items owned by the same user.
- **INVARIANT:** A user cannot access, modify, or delete another user's tryon render or avatar.
- **INVARIANT:** A standard outfit contains `dress` or `top + bottom`, never both branches.
- **INVARIANT:** Every item used in a recommendation is active at recommendation time.
- **INVARIANT:** Object ownership is checked through `media_assets.user_id` before URL signing or streaming.
- **INVARIANT:** An accepted ingestion detection can create at most one wardrobe item.
- **INVARIANT:** No session token, invite code, or password is stored in recoverable form.

## 5. Golden Seed Fixture

The golden fixture MUST include one test user and these eight items:

| ID | Category | Description | Style/Formality | Weather | Comfort/Silhouette/Length | Functional flags |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `item-top-01` | top | white solid cotton polo | smart_casual/3 | warm,cool | 4/3/hip | light |
| `item-top-02` | top | black button-down shirt | smart_casual/4 | warm,cool,cold | 3/2/hip | work |
| `item-top-03` | top | grey graphic tee | streetwear/1 | hot,warm | 5/4/hip | light,movement |
| `item-bottom-01` | bottom | navy chinos | smart_casual/3 | warm,cool | 3/3/long | — |
| `item-bottom-02` | bottom | black wool trousers | formal/4 | warm,cool,cold | 2/3/long | work |
| `item-bottom-03` | bottom | denim shorts | casual/1 | hot,warm | 4/3/cropped | movement |
| `item-shoes-01` | footwear | white leather sneakers | minimalist/2 | hot,warm,cool | 4/3/hip | movement |
| `item-shoes-02` | footwear | brown leather Oxford shoes | formal/4 | warm,cool,cold | 2/3/hip | work |

The fixture MUST exercise the garment profile in `../03_domain/FASHION_KNOWLEDGE_BASE.md` section 2: comfort and silhouette levels MUST vary across items and at least one item MUST carry a functional flag. A button-down shirt is formality 4 per that scale. Re-running the seed restores these values and resets the golden items' wear counters.

Fixture images SHOULD reside in `data/fixtures/sample_clothes/`. The seed command MUST be idempotent.

## 6. Required Indexes

- `wardrobe_items(user_id, is_active, category)`
- `wardrobe_items(user_id, primary_color, style)`
- `outfit_recommendations(user_id, created_at)`
- `ratings(user_id, created_at)`
- `wear_logs(user_id, worn_at)`
- A unique `(bucket, object_key)` index on `media_assets`
- `wardrobe_retrieval_documents(user_id, updated_at)`
- `feedback_suppressed_sessions(user_id)`
- `feedback_delivered_outfits(user_id)`
- A unique `(user_id, idempotency_key)` constraint on `wear_logs`
- A unique `(user_id, outfit_id)` constraint on `feedback_delivered_outfits`
- `orphan_media_cleanups(user_id)` and `orphan_media_cleanups(created_at)`

