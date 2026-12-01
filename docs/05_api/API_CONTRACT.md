# API Contract Specification — MVP

## 1. Conventions

- Base path MUST be `/api/v1`.
- Payloads MUST use JSON except multipart upload operations.
- Identity depends on `AUTH_MODE` (section 1.1). Every private operation MUST validate ownership against the resolved user.
- The client MAY supply `X-Client-Session-Id` header (e.g. UUID stored in `sessionStorage`) or provide `client_session_id` in request payloads to track session-scoped suppression of proactive feedback prompts.
- All session identifiers (in header or body) MUST be valid UUID v4 strings.
- If both the `X-Client-Session-Id` header and `client_session_id` body field are present in the same request, they MUST be identical; any conflict MUST return HTTP 422 `VALIDATION_ERROR`.
- Datetimes MUST use ISO 8601 UTC.
- Every response carries an `X-Request-Id` header. A client MAY send its own `X-Request-Id` of 8–64 letters, digits or hyphens; any other value is replaced by a generated UUID.
- Except where an HTTP status or redirect is explicitly described, the examples below show the value of the success envelope's `data` field.
- Successful responses MUST use this envelope:

```json
{"success": true, "data": {}}
```

- Error responses MUST use this envelope. `message` is user-facing Vietnamese copy:

```json
{"success": false, "error": {"code": "ERROR_CODE", "message": "Dữ liệu không hợp lệ. Vui lòng kiểm tra lại.", "details": null}}
```

### 1.1 Identity, Sessions and Daily Quotas

- `AUTH_MODE=session` (required when `APP_ENV=production`; the API refuses to start otherwise): the user is resolved only from the `stylist_session` cookie set by sign-in. `X-User-Id` is ignored. Every operation except `GET /auth/config`, `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, `POST /auth/verify-email`, `POST /auth/verify-email/resend`, `POST /auth/password/forgot`, `POST /auth/password/reset` and `GET /health` returns `401 UNAUTHENTICATED` without a valid session, including the preset images and operational metrics in section 9.2.
- `AUTH_MODE=header` (local development and the offline test suite): the client sends `X-User-Id` with a UUID; the API trusts it after validation. The frontend build option `NEXT_PUBLIC_AUTH_MODE` MUST match.
- The session cookie is `HttpOnly`, `Secure`, `SameSite=Lax`, path `/`, valid for `SESSION_TTL_HOURS` (default 336). The server stores only the SHA-256 hash of the random token; sign-out revokes it.
- In session mode, a `POST`, `PUT`, `PATCH` or `DELETE` under `/api/` MUST carry an `Origin` (or, without it, a `Referer`) equal to `FRONTEND_URL` or one of `CORS_ORIGINS`; otherwise `403 CROSS_SITE_REQUEST`.
- Daily quotas apply in both modes. Each metered request reserves its allowance before any paid provider call; an exhausted per-user or service-wide allowance returns `429 QUOTA_EXCEEDED` with `details` `{metric, scope: "user" | "global", limit, resets_at}` and makes no provider call. A day is the `QUOTA_TIMEZONE` calendar day; a limit of `0` means unlimited.

| Metric | Counted when | Units |
| :--- | :--- | :--- |
| `chat` | `POST /stylist/chat` that is not an idempotent replay, while `CONTEXT_PROVIDER` is not `fallback` or LLM explanations are enabled | 1 per request |
| `ingestion_image` | `POST /ingestions`; returned if the batch is rejected as invalid before processing | 1 per image |
| `tryon` | `POST /tryons` immediately before a try-on or lookbook provider call; cache hits and moodboard fallbacks are free | 1 per render |

### 1.2 `POST /auth/register`

Body: `email` (3–320 characters), `password` (8–128 characters), `invite_code` (required when `REGISTRATION_MODE=invite`, ignored when `open`), optional `full_name` (up to 200). Returns `201` with the account and `verification_required`. When `EMAIL_VERIFICATION_REQUIRED` is true, no session is created; a verification link is emailed and the account signs in when it is opened (1.6). Otherwise the session cookie is set. Emails are stored in lower case. The invite code is checked first: an unknown, exhausted or expired code returns `422 INVALID_INVITE_CODE` and uses nothing; an email already registered then returns `409 EMAIL_UNAVAILABLE` without consuming the code. A password outside the length range returns `422 VALIDATION_ERROR`.

```json
{"user_id": "uuid", "email": "lan@example.com", "full_name": "Lan", "auth_mode": "session"}
```

### 1.3 `POST /auth/login`

Body: `email`, `password`. Returns `200` with the account and sets the session cookie. With verification required, a correct password for an unverified account returns `403 EMAIL_NOT_VERIFIED` (checked after the password, so it reveals nothing without it). An unknown email and a wrong password return the same `401 INVALID_CREDENTIALS` body. Five failures for one email, or twenty from one client address, within fifteen minutes return `429 TOO_MANY_LOGIN_ATTEMPTS` until the window passes; a successful sign-in clears the email's count.

### 1.4 `POST /auth/logout`

Revokes the current session if there is one and clears the cookie. Always returns `200` with `{"signed_out": true}`.

### 1.5 `GET /auth/me`

Returns the account of the current session: `user_id`, `email`, `full_name`, `auth_mode`, `email_verified`. In header mode it returns the `X-User-Id` user, with `email` and `full_name` null when the account has no stored row.

### 1.6 Account lifecycle

Emailed links point to `FRONTEND_URL` (`/verify-email?token=` and `/reset-password?token=`). Tokens are random, single-use, stored as SHA-256 hashes, and expire after `VERIFICATION_TOKEN_HOURS` (24) or `RESET_TOKEN_MINUTES` (60); issuing a token retires the earlier unused one of the same purpose. An unknown, used or expired token returns `400 INVALID_OR_EXPIRED_TOKEN`. At most `ACCOUNT_EMAILS_PER_HOUR` (3) verification or reset emails are sent per address per hour; further requests still answer `200`.

| Method | Path | Body | Result |
| :--- | :--- | :--- | :--- |
| GET | `/auth/config` | — | `{registration_mode, email_verification_required}` |
| POST | `/auth/verify-email` | `{token}` | Marks the email verified, signs in, returns the account |
| POST | `/auth/verify-email/resend` | `{email}` | Always `200 {"accepted": true}`; sends a link only to an unverified account |
| POST | `/auth/password/forgot` | `{email}` | Always `200 {"accepted": true}`; sends a link only to an existing password account |
| POST | `/auth/password/reset` | `{token, password}` | Sets the password, marks the email verified, revokes every session, signs this browser in |
| POST | `/account/password` | `{current_password, new_password}` | `403 INCORRECT_PASSWORD` on a wrong current password; revokes every other session |
| GET | `/account/export` | — | `application/zip` with the account, preferences, wardrobe, outfits, ratings, wear logs and live images |
| POST | `/account/delete` | `{password}` | `403 INCORRECT_PASSWORD` on a wrong password. Deletes every stored object, then every row owned by the user, and clears the cookie; if storage cannot be cleaned, returns `503 ACCOUNT_DELETION_FAILED` and deletes no rows |

## 2. Ingestion API

### 2.1 `POST /ingestions`

Uploads 1–10 images, with a maximum size of 10 MB per image. Multipart fields are `images[]` and optional `declared_input_kind`.

The operation MUST return HTTP `202` with `batch_id` and `status=processing`. Files MUST be stored privately before provider processing begins.

An image larger than 64 megapixels (width × height) is rejected with `422 VALIDATION_ERROR` and `details` containing `width`, `height` and `max_pixels`, before it is decoded in full. An accepted image whose longer side exceeds 4096 px is downscaled to 4096 px, keeping its format and colour profile, before it is stored. The same limits apply to `POST /tryons/avatars`.

### 2.2 `GET /ingestions/{batch_id}`

Returns current status, quality warnings, and detections for user review:

```json
{
  "batch_id": "uuid",
  "input_kind": "multi_item",
  "status": "needs_review",
  "original_media_url": "/api/v1/media/uuid",
  "detections": [
    {
      "detection_id": "uuid",
      "crop_url": "/api/v1/media/uuid",
      "bounding_box": [0.1, 0.2, 0.6, 0.8],
      "attributes": {
        "category": "top",
        "sub_category": "polo",
        "primary_color": "white",
        "style": "smart_casual",
        "formality_level": 3,
        "weather_suitability": ["warm", "cool"]
      },
      "field_confidence": {"category": 0.97, "primary_color": 0.94}
    }
  ],
  "quality_warnings": []
}
```

`original_media_url` is nullable when an original asset is unavailable. The
private media endpoint requires the requesting user's identity header.

Review also returns `source_images`, ordered by `created_at, id`, containing
`media_asset_id`, `media_url`, `width`, and `height` for every available original.
Each detection includes nullable `source_media_asset_id`. The compatibility field
`original_media_url` is populated only when exactly one original is available.
Clients MUST overlay a detection only on its matching source image. Legacy
multi-photo detections with unknown source retain null rather than guessing.
Review includes boolean `show_review_hint`, derived without mutation from the
user's confirmed upload batches according to the ingestion review cadence policy.
It controls only optional onboarding guidance; current warnings are always actionable.

A batch still `processing` when the API process restarts can never finish, because processing runs inside that process. At startup the API marks every such batch `failed` and appends the quality warning `Quá trình xử lý bị gián đoạn khi hệ thống khởi động lại. Vui lòng tải ảnh lên lại.`

### 2.2.1 `PATCH /ingestions/{batch_id}/detections/{detection_id}/crop`

Review `bounding_box` describes the effective source rectangle used for the saved
crop. Initial isolated, confidently detected footwear may include the conservative
margin defined in the ingestion specification. Manual PATCH requests are applied
exactly, without an additional margin; the response rectangle and image agree.

Accepts `{"bounding_box":[0.1,0.2,0.8,0.9]}` in normalized source coordinates.
Bounds MUST satisfy `0 <= left < right <= 1` and `0 <= top < bottom <= 1`.
The service verifies ownership and batch/source membership, then atomically
regenerates the private crop and thumbnail while serializing with confirmation
and expiration cleanup. Only unexpired `needs_review` batches are editable;
otherwise return HTTP 409 `INGESTION_NOT_READY`. Invalid bounds return HTTP 422.
Unknown or unowned detections return HTTP 404. Missing legacy sources return
HTTP 422. Success returns the complete updated review response with HTTP 200.
Attribute proposals remain available for user correction; their confidence is
lowered below the review threshold after changing the region. Storage failure
preserves the prior crop; committed orphan manifests make new failed uploads
eligible for scheduled cleanup. Old unlinked crops expire normally after 24h.

### 2.3 `POST /ingestions/{batch_id}/confirm`

Accepts selected detections and user-corrected attributes. It MUST return the created `wardrobe_item_id` values. Repeated submission of the same confirmation MUST be idempotent.
The optional `idempotency_token` is at most 64 characters. A retry with the same
confirmation payload returns the persisted item IDs. A different payload after
confirmation returns HTTP 409 `IDEMPOTENCY_CONFLICT`, even when the token is reused.
Confirmation and cancellation MUST claim the batch status atomically before
creating wardrobe items or deleting media.
Confirmation of an expired unconfirmed batch MUST return HTTP 409
`INGESTION_NOT_READY`, including when scheduled cleanup is still retrying.
Expiration cleanup MUST serialize with confirmation before checking media links
or deleting objects, and refresh batch status after acquiring that database lock.

### 2.4 `DELETE /ingestions/{batch_id}`

Cancels an unconfirmed batch and schedules its temporary assets for cleanup.

## 3. Wardrobe API

| Method | Endpoint | Purpose |
| :---: | :--- | :--- |
| GET | `/wardrobe/items` | Paginated list/filter by category, item_group, style, color, and text |
| GET | `/wardrobe/items/taxonomy` | Shared display groups, subtype labels, aliases, and composition categories |
| POST | `/wardrobe/items` | Manual item creation from an already uploaded asset |
| GET | `/wardrobe/items/{item_id}` | Item detail |
| PATCH | `/wardrobe/items/{item_id}` | Partial update and retrieval-document refresh |
| DELETE | `/wardrobe/items/{item_id}` | Soft delete and active-index removal |

An item response MUST include a short-lived media URL, normalized metadata, per-field confidence, `is_user_confirmed`, `times_worn`, and `last_worn_at`. Normalized metadata includes `comfort_level` and `silhouette_level` as integers from 1–5, `length` as `cropped | waist | hip | long`, and canonical `functional_flags`. Create, update, and ingestion-confirmation requests use the same bounds and taxonomy.

`item_group` optionally accepts `top | pants | skirt | dress | shoes | sandals | outerwear | accessory`; invalid values return 422. It combines with category/style/color/text using AND. Item responses add computed `item_group` (nullable), `group_label_vi`, and `display_name_vi`. Unrecognized bottom/footwear subtypes have a null group and remain visible in the unfiltered inventory. Custom subtype text is preserved.

The taxonomy endpoint requires the same user header as other wardrobe endpoints. Its data contains `groups`; each group has `value`, `label`, `category`, `aliases`, and `types`. Each type has `value`, `label`, and `aliases`. Clients MUST use this catalog for inventory filters and ingestion subtype suggestions.

`text` is case/accent insensitive and accepts Vietnamese or English aliases. Longest known phrases identify groups, subtypes, and colors; all recognized terms and remaining metadata words/prefixes must match. Examples: `giày`/`giay` finds sneakers and Derby; `giày đen` combines shoes with black; `quần` excludes skirts; `chân váy` excludes dresses; `giày dép` includes both footwear groups. Bare `váy` includes skirts and dresses. Single-character terms match whole words only; `%` and `_` have no wildcard semantics. Text/group filtering occurs before total and pagination, after SQL ownership/active/confirmed filtering. Whitespace-only text acts as no text filter; punctuation-only text returns no matches.

## 4. Stylist Chat API

### 4.1 `POST /stylist/chat`

Request payload constraints:
- `query` (string, required): 1–1000 characters, user's Vietnamese styling request.
- `location` (string | null, optional): 1–200 characters if provided, representing user's location.
- `client_session_id` (string | null, optional): Valid UUID v4 string (max 64 chars).
- `idempotency_key` (string | null, optional): Valid unique string (max 64 chars) for safely retrying recommendation requests.
- The optional `X-Idempotency-Key` header takes precedence over the body field and has the same 64-character limit; a longer header value returns HTTP 422 `VALIDATION_ERROR`.

Request example; the user query MUST remain Vietnamese:

```json
{
  "query": "Tối nay đi cafe ngoài trời ở Đà Lạt, hơi lạnh, muốn lịch sự nhẹ",
  "location": null,
  "client_session_id": "550e8400-e29b-41d4-a716-446655440000"
}
```

Response data:

```json
{
  "request_id": "uuid",
  "needs_clarification": false,
  "clarification_question": null,
  "context": {
    "occasion": "cafe",
    "time_of_day": "evening",
    "event_date": "2026-09-03",
    "location_text": "Đà Lạt",
    "environment": "outdoor",
    "weather_condition": "cold",
    "temperature_celsius": null,
    "target_formality_range": [2, 3],
    "style_hints": ["smart_casual"],
    "vibe_keywords": ["lịch sự nhẹ"],
    "must_have": [],
    "must_avoid": [],
    "weather_source": "user",
    "weight_profile": "comfort"
  },
  "recommendations": [
    {
      "outfit_id": "persisted-uuid",
      "rank": 1,
      "composite_score": 0.91,
      "items": [
        {"slot": "top", "item_id": "item-top-01", "name": "Áo polo trắng", "image_url": "/api/v1/media/uuid"}
      ],
      "explanation_vi": "Bộ trang phục phù hợp với thời tiết se lạnh và không gian ngoài trời.",
      "applied_preferences": ["Phù hợp phong cách smart casual đã chọn"]
    }
  ],
  "feedback_prompt_eligible": false,
  "feedback_target_outfit_id": null,
  "warnings": [],
  "agent_trace": [
    {
      "round": 0,
      "sender": "context",
      "receiver": "wardrobe",
      "event_type": "CONTEXT_EXTRACTED",
      "summary_vi": "Đã phân tích ngữ cảnh và ràng buộc yêu cầu."
    }
  ]
}
```

If `needs_clarification=true`, `recommendations` MUST be empty, `clarification_question` MUST contain a concise Vietnamese user-facing question, and the request MUST NOT increment feedback cadence.

A retry with a persisted idempotency key MUST revalidate active item ownership,
confirmation, and slot/category consistency. If any item has become inactive,
deleted, or incompatible, return HTTP 409 `STALE_RECOMMENDATION`; the client must
submit a new request with a new key. Historical outfit detail remains readable.
Concurrent persistence for the same user/request MUST return one set of outfit
identifiers. Session reconciliation applies before cache lookup as well.

The effective idempotency key is bound to the validated query and location. Reusing it with different content returns HTTP 409 `IDEMPOTENCY_KEY_REUSED`. Successful persisted recommendation retries retain context, explanations, applied preferences, warnings, and the original feedback decision without incrementing cadence again. A prompt is suppressed if its target has since been rated or the current session is suppressed. Legacy rows without a recoverable original raw location reject non-null location retries; submit a new key. Clarification responses are not cached as successful recommendations.

Review detections also return nullable `raw_bounding_box`, the detector rectangle before margin/manual edits. Historical/fallback detections may return null. Crop PATCH updates only the effective `bounding_box`; restoring the raw rectangle requires the same explicit PATCH/save action.

Wardrobe PATCH rejects explicit null for required attributes with HTTP 422; omitting an attribute leaves it unchanged. `secondary_color` may explicitly be null. Chat recommendation items and outfit-detail items include nullable `group_label_vi`, computed from the shared category/subtype taxonomy for display (for example, Quần, Chân váy, Giày dép).

Weather enrichment preserves the existing context response schema. `weather_source=api` means a configured forecast adapter successfully resolved the requested city/date/time bucket; it cannot be supplied by the LLM. Explicit query weather/temperature takes precedence. Missing timing/location skips lookup; unknown/ambiguous places, unavailable forecast dates, malformed responses, and provider/network failures preserve user/default context and add a Vietnamese warning. ISO dates, `dd/mm[/yyyy]`, `ngày kia`, numeric hours (mapped to a time-of-day bucket), and Celsius temperatures are recognized. A clothing preference such as `ưu tiên đồ thoáng mát` is not itself weather.

## 5. Profile and Personalization API

| Method | Endpoint | Purpose |
| :---: | :--- | :--- |
| GET | `/user/profile` | Retrieve the user profile and selected options |
| PUT | `/user/profile/preferences` | Replace validated onboarding choices |
| GET | `/user/profile/preference-options` | Retrieve the canonical options rendered by the UI |

The API MUST NOT accept free-form text as a mechanism for inferring sensitive traits.

`PUT /user/profile/preferences` replaces all onboarding selections. Omitted groups are
stored as empty selections. The request and the `preferences` field returned by profile
responses use this shape:

```json
{
  "styles": ["minimalist", "smart_casual"],
  "color_palettes": ["neutral"],
  "priorities": ["comfort"],
  "avoid_colors": ["orange"],
  "avoid_styles": ["streetwear"],
  "fit_preferences": ["regular"]
}
```

Style, color-palette, and priority groups accept at most three options. Fit accepts at
most one. Values MUST come from `GET /user/profile/preference-options`; duplicate and
unknown values MUST return `VALIDATION_ERROR`. A profile response also includes
`user_id`, `email`, `full_name`, versioned `feature_weights`, and `ratings_count`.

## 6. Outfit Actions API

All endpoints in this section require the `X-User-Id` header and verify ownership against `outfit_recommendations.user_id`.

| Method | Endpoint | Purpose |
| :---: | :--- | :--- |
| GET | `/outfits/{outfit_id}` | Retrieve a persisted outfit with ordered items and metadata |
| PUT | `/outfits/{outfit_id}/rating` | Idempotently create or update a 1–5 rating |
| POST | `/outfits/{outfit_id}/worn` | Confirm wear, requiring `idempotency_key` (UUID v4) and optional `worn_at` |
| PUT | `/outfits/{outfit_id}/bookmark` | Set `{ "is_bookmarked": true/false }` |
| GET | `/outfits/saved` | Retrieve paginated bookmarked outfits |

### 6.1 `GET /outfits/{outfit_id}`

Retrieves a persisted outfit belonging to the authenticated user. If wardrobe items in the outfit were later deactivated or deleted, their historical attributes remain readable with `is_active: false`.

`request_id` is the idempotency key the outfit was created with (1–64 characters) or a generated UUID when the request had none.

Response `data`:
```json
{
  "id": "uuid",
  "request_id": "uuid",
  "user_query": "Tối nay tôi đi cafe với bạn, trời mát, nên mặc gì?",
  "explanation_vi": "Set đồ trẻ trung, thoải mái cho buổi cafe...",
  "fashion_score": 0.85,
  "personalization_score": 0.80,
  "composite_score": 0.83,
  "rank": 1,
  "is_bookmarked": false,
  "times_worn": 0,
  "last_worn_at": null,
  "user_rating": null,
  "items": [
    {
      "slot_role": "top",
      "wardrobe_item_id": "uuid",
      "name": "Áo polo trắng",
      "category": "top",
      "sub_category": "polo",
      "primary_color": "white",
      "secondary_color": null,
      "pattern": "solid",
      "material": "cotton",
      "style": "smart_casual",
      "image_url": "/api/v1/media/uuid",
      "is_active": true
    }
  ],
  "created_at": "2026-09-14T03:00:00Z"
}
```

### 6.2 `GET /outfits/saved`

Retrieves a paginated list of bookmarked outfits for the requesting user, sorted deterministically by `created_at DESC, id DESC`.

Query parameters:
- `page`: integer >= 1 (default `1`)
- `page_size`: integer between 1 and 50 (default `10`)

Response `data`:
```json
{
  "items": [],
  "page": 1,
  "page_size": 10,
  "total": 0
}
```

### 6.3 `PUT /outfits/{outfit_id}/bookmark`

Sets or updates the bookmark state of an outfit. Repeated calls with the same boolean are idempotent and do not create duplicate records.

Request:
```json
{
  "is_bookmarked": true
}
```

Response `data`:
```json
{
  "outfit_id": "uuid",
  "is_bookmarked": true,
  "updated_at": "2026-09-14T03:05:00Z"
}
```

### 6.4 `POST /outfits/{outfit_id}/worn`

Confirms that the user has worn the outfit.
- `idempotency_key` (UUID v4 string) is REQUIRED. Retrying with the same `(user_id, idempotency_key)` returns the existing wear record with `already_processed: true` without creating a second wear log or incrementing `times_worn` again.
- If the same `idempotency_key` is reused with a different `outfit_id` or conflicting payload, the API MUST return HTTP 409 `IDEMPOTENCY_CONFLICT`.
- `worn_at` is optional (ISO 8601 UTC). Defaults to current server time if omitted. Must be timezone-aware UTC and must not be in the future.
- Viewing or bookmarking an outfit DOES NOT create a wear log.

Request:
```json
{
  "idempotency_key": "550e8400-e29b-41d4-a716-446655440000",
  "worn_at": "2026-09-14T03:10:00Z"
}
```

Response `data`:
```json
{
  "wear_log_id": "uuid",
  "outfit_id": "uuid",
  "worn_at": "2026-09-14T03:10:00Z",
  "times_worn": 1,
  "already_processed": false
}
```

### 6.5 `PUT /outfits/{outfit_id}/rating`

Idempotently creates or updates a rating (integer 1 to 5 only).
- `stars`: integer between 1 and 5 (strict integer: booleans and floats MUST be rejected with `VALIDATION_ERROR`).
- `source`: `"prompted"` or `"manual"`.
- `client_session_id`: UUID v4 string. REQUIRED when `source="prompted"`; optional when `source="manual"`. If provided, backend records this session in `feedback_suppressed_sessions` so no further proactive feedback prompts are shown in the same session.
- `ratings_count` in response reflects the number of *distinct* outfits rated by this user. Updating an existing rating does not increment `ratings_count`.
- The MVP MUST NOT expose Like/Dislike endpoints or fields.

Request:
```json
{
  "stars": 4,
  "source": "prompted",
  "client_session_id": "550e8400-e29b-41d4-a716-446655440000"
}
```

Response `data`:
```json
{
  "rating_id": "uuid",
  "outfit_id": "uuid",
  "stars": 4,
  "source": "prompted",
  "ratings_count": 5,
  "created_at": "2026-09-14T03:15:00Z",
  "updated_at": "2026-09-14T03:15:00Z"
}
```

## 7. Feedback Lifecycle API

### 7.1 `POST /feedback/prompts/dismiss`

Dismisses the proactive feedback rating prompt.
- Increments or sets `cooldown_remaining` (minimum 3 eligible outfits) so the prompt is not shown again immediately.
- `client_session_id`: optional client session UUID stored in `sessionStorage`.
- Dismissal MUST NOT add the session to `feedback_suppressed_sessions`; after cooldown and the normal cadence threshold, a prompt MAY appear again in the same session. Session-wide suppression is created only by a successful rating.

Request:
```json
{
  "client_session_id": "550e8400-e29b-41d4-a716-446655440000"
}
```

Response `data`:
```json
{
  "cooldown_remaining": 3,
  "dismissed": true
}
```

## 8. Try-On API

### 8.1 `POST /tryons`

Request:

```json
{
  "outfit_id": "uuid",
  "avatar_id": "uuid (optional)",
  "item_ids": ["uuid"],
  "force_refresh": false
}
```

`force_refresh` (optional, default `false`) bypasses the render cache for the same outfit, avatar and item selection and produces a new render.

The operation is synchronous. It MUST return HTTP `200` on a cache hit or when the try-on, lookbook, or moodboard fallback completes:

```json
{
  "tryon_id": "uuid",
  "outfit_id": "uuid",
  "image_url": "/api/v1/media/uuid",
  "render_kind": "virtual_tryon",
  "fallback_used": false,
  "duration_ms": 4200,
  "status": "ready",
  "rendered_item_ids": ["uuid", "uuid"]
}
```

`rendered_item_ids` lists the wardrobe items actually worn in a `virtual_tryon` render, including footwear and headwear when the provider renders them; outfit items not listed are shown beside the image. It is empty for `generated_lookbook` and `moodboard`. When `item_ids` names both a top and an outerwear item, a provider that renders layers wears both, and a provider that renders one upper garment wears the outerwear; a client offers the inner-top choice only when the response does not list both.

`render_kind` MUST be `virtual_tryon`, `generated_lookbook`, or `moodboard`. The API MUST return `504 TRYON_FAILED` only when both the external provider and the fallback fail.

### 8.2 `GET /tryons/{tryon_id}`

Retrieves a stored try-on render owned by the caller. The response has the fields of section 8.1 plus a nullable `error_code`. Stored renders have `status: "ready"`; `image_url` points to the rendered media asset and `rendered_item_ids` is set as in section 8.1. A render that is missing or owned by another user returns `404`.

### 8.3 `GET /tryons/avatars`

Lists available try-on avatars for the authenticated user, including built-in preset models and uploaded personal avatars:

```json
[
  {
    "id": "preset-male",
    "name": "Nam mẫu (Chuẩn)",
    "is_preset": true,
    "preset_gender": "male",
    "is_default": false,
    "image_url": "/api/v1/tryons/presets/male",
    "created_at": "2026-01-01T00:00:00Z"
  }
]
```

### 8.4 `POST /tryons/avatars`

Multipart form upload of a user full-body photo with these fields:

| Field | Required | Description |
| :--- | :---: | :--- |
| `file` | Yes | PNG, JPEG, or WebP image, at most 10 MB |
| `consent` | Yes | MUST be `true`: the user explicitly agreed that the photo is sent to the configured external try-on provider |
| `name` | No | Display name; defaults to `Ảnh của tôi` |

A missing or `false` `consent` MUST return `422 VALIDATION_ERROR` with `details.field = "consent"`, and nothing is stored. Another image format or an unreadable image returns `422 VALIDATION_ERROR`. A file over 10 MB returns `422 VALIDATION_ERROR` with `details.reason = "file_too_large"` as soon as the read passes the limit, before any image processing or detection. The photo's EXIF orientation is applied and its metadata, including GPS location, is removed before it is stored or sent to any service. The photo MUST be verified by a person detector: a photo without a person returns `422 VALIDATION_ERROR`, and when no detector is configured or the detector fails the request returns `503 AVATAR_CHECK_UNAVAILABLE`. In both cases nothing is stored. Returns HTTP `201 Created` with avatar metadata.

### 8.5 `DELETE /tryons/avatars/{avatar_id}`

Soft-deletes a user's uploaded avatar. Returns HTTP `204 No Content`. Users MUST NOT be able to delete built-in presets or other users' avatars.

Deleting an avatar MUST also remove every try-on render made from it: afterwards `GET /tryons/{tryon_id}` and `GET /media/{asset_id}` for those renders return `404`. Renders made from built-in presets are kept. A try-on request whose avatar is deleted before the render is stored returns `422 VALIDATION_ERROR` and stores nothing.

## 9. Media API

### 9.1 `GET /media/{media_asset_id}`

The operation MUST verify ownership, then redirect to a short-lived signed URL or stream the asset. A client MUST NOT supply a raw object key.
When streaming through this endpoint, browser clients MUST fetch the bytes with
their identity (the session cookie, or `X-User-Id` in header mode) and use a
local blob URL for an image element.

A streamed response carries `Cache-Control: no-store` for media of kind `tryon` and `moodboard` (personal avatars, try-on renders and moodboards), which show the user's likeness, so a browser or proxy keeps no copy after the asset is deleted. Other assets carry `Cache-Control: private, max-age=3600`.

### 9.2 Public and operational endpoints

These operations carry no per-user data and do not read `X-User-Id`. In session mode the first two still require a valid session; Caddy also answers `/api/v1/system/*` with 404 in production:

| Method | Path | Purpose |
| :--- | :--- | :--- |
| GET | `/tryons/presets/{preset_gender}` | WebP image of a built-in preset model; `preset_gender` is `male` or `female`, anything else returns `422` |
| GET | `/system/cleanup-metrics` | Counters of the transient-media cleanup job, wrapped in the success envelope |
| GET | `/health` (outside `/api/v1`) | Liveness check returning `{"status": "ok"}` without an envelope |

## 10. Error Codes

All `message` values below are normative user-facing Vietnamese copy.

| Code | HTTP | User-facing message |
| :--- | :---: | :--- |
| `VALIDATION_ERROR` | 422 | `Dữ liệu không hợp lệ. Vui lòng kiểm tra lại.` |
| `FORBIDDEN_ASSET` | 403 | `Bạn không có quyền truy cập ảnh này.` |
| `INGESTION_NOT_READY` | 409 | `Ảnh vẫn đang được xử lý. Vui lòng thử lại sau.` |
| `IDEMPOTENCY_CONFLICT` | 409 | `Idempotency key đã được sử dụng cho một yêu cầu khác.` |
| `STALE_RECOMMENDATION` | 409 | `Gợi ý đã thay đổi. Vui lòng gửi yêu cầu phối đồ mới.` |
| `WARDROBE_EMPTY` | 404 | `Tủ đồ của bạn chưa có trang phục. Hãy thêm quần áo trước nhé.` |
| `NO_COMPLETE_OUTFIT` | 422 | `Tủ đồ hiện chưa đủ món để tạo một bộ trang phục hoàn chỉnh.` |
| `ITEM_NOT_FOUND` | 404 | `Không tìm thấy món đồ này.` |
| `OUTFIT_NOT_FOUND` | 404 | `Không tìm thấy bộ trang phục này.` |
| `NOT_IMPLEMENTED` | 501 | `Chức năng đang được phát triển trong task tiếp theo.` |
| `PROVIDER_ERROR` | 502 | `Dịch vụ tạm thời không khả dụng. Vui lòng thử lại sau.` |
| `TRYON_FAILED` | 504 | `Không thể tạo ảnh minh họa lúc này. Vui lòng thử lại sau.` |
| `MEDIA_NOT_FOUND` | 404 | `Không tìm thấy tệp phương tiện này.` |
| `BATCH_ALREADY_CONFIRMED` | 400 | `Không thể hủy lượt tải lên đã được xác nhận vào tủ đồ.` |
| `IDEMPOTENCY_KEY_REUSED` | 409 | `Mã yêu cầu đã dùng cho nội dung khác. Vui lòng gửi yêu cầu mới.` |
| `INGESTION_UPLOAD_FAILED` | 500 | `Không thể xử lý yêu cầu tải ảnh lên. Vui lòng thử lại sau.` |
| `UNAUTHENTICATED` | 401 | `Vui lòng đăng nhập để tiếp tục.` |
| `INVALID_CREDENTIALS` | 401 | `Email hoặc mật khẩu không đúng.` |
| `INVALID_INVITE_CODE` | 422 | `Mã mời không hợp lệ hoặc đã hết lượt dùng.` |
| `EMAIL_UNAVAILABLE` | 409 | `Email này không dùng được để đăng ký. Vui lòng dùng email khác.` |
| `TOO_MANY_LOGIN_ATTEMPTS` | 429 | `Bạn đã thử đăng nhập quá nhiều lần. Vui lòng thử lại sau ít phút.` |
| `CROSS_SITE_REQUEST` | 403 | `Yêu cầu không hợp lệ. Vui lòng tải lại trang và thử lại.` |
| `EMAIL_NOT_VERIFIED` | 403 | `Vui lòng xác nhận email trước khi đăng nhập. Hãy kiểm tra hộp thư của bạn.` |
| `INVALID_OR_EXPIRED_TOKEN` | 400 | `Liên kết không hợp lệ hoặc đã hết hạn. Vui lòng yêu cầu liên kết mới.` |
| `INCORRECT_PASSWORD` | 403 | `Mật khẩu hiện tại không đúng.` |
| `AVATAR_CHECK_UNAVAILABLE` | 503 | `Chưa kiểm tra được ảnh lúc này nên ảnh chưa được lưu. Vui lòng thử lại sau.` |
| `ACCOUNT_DELETION_FAILED` | 503 | `Chưa xóa được tài khoản vì hệ thống lưu trữ đang gặp sự cố. Vui lòng thử lại sau.` |
| `QUOTA_EXCEEDED` | 429 | Per user: `Bạn đã dùng hết lượt cho hôm nay. Vui lòng quay lại vào ngày mai.` Service-wide: `Hệ thống đã đạt giới hạn sử dụng trong hôm nay. Vui lòng quay lại vào ngày mai.` |

Application-wide exception handlers (`backend/app/main.py`) map infrastructure failures to these codes:

| Code | HTTP | Cause |
| :--- | :---: | :--- |
| `OBJECT_NOT_FOUND` | 404 | A storage object referenced by the database is missing |
| `STORAGE_ERROR` | 503 | Object storage is unavailable |
| `DATA_CONFLICT` | 409 | A database integrity constraint was violated |
| `DATABASE_ERROR` | 500 | Any other database error |
| `INTERNAL_SERVER_ERROR` | 500 | An unhandled exception; `details.request_id` identifies the log entry |

For every error with an HTTP status of 500 or above (including `PROVIDER_ERROR`, `TRYON_FAILED` and the codes above), `details` is exactly `{"request_id": "..."}`, equal to the `X-Request-Id` header. Internal context such as graph errors, recommendation identifiers or provider messages is written only to the server log under that id. Errors below 500 keep their documented `details`.

## 11. API Invariants

- **INVARIANT:** OpenAPI generated from code matches every endpoint and response field in this contract.
- **INVARIANT:** A successful stylist response returns persisted, user-owned outfit IDs only.
- **INVARIANT:** Every private endpoint uses the same resolved user identity for database and media ownership checks.
- **INVARIANT:** In session mode a request can act only as the account of its valid session; `X-User-Id` never changes the resolved user.
- **INVARIANT:** A request rejected with `QUOTA_EXCEEDED` makes no paid provider call.
- **INVARIANT:** Idempotent endpoints remain idempotent under client retries.
