---
name: character-video-pipeline
description: "Automated character-driven short video content pipeline. Interactively collects user preferences (character appearance, personality, style, scenes), generates a consistent character reference image, then batch-produces 5-10 second video clips with rich JSON metadata. Uses Replicate API (google/nano-banana for images, bytedance/seedance-1-pro-fast for video). Use this skill whenever the user wants to create AI character videos, generate character-based short clips, build a video asset library for a virtual character, batch-produce character content, or mentions 'character video', 'virtual character clips', 'AI avatar videos', 'character asset pipeline', or 'batch video generation'. Also trigger when user provides character descriptions and scene lists and wants video output."
---

# Character Video Pipeline

Interactively create a virtual character and generate a library of short video clips with consistent style and rich metadata.

## Prerequisites

The user must have a Replicate API token. If they haven't provided one, ask for it before proceeding. Set it via:

```bash
export REPLICATE_API_TOKEN=<user_token>
```

**API Models (defaults, swappable via env vars):**
- Image: `google/nano-banana` (override: `REPLICATE_IMAGE_MODEL`)
- Video: `bytedance/seedance-1-pro-fast` (override: `REPLICATE_VIDEO_MODEL`)

---

## Step 1: Collect User Preferences (Interactive)

When the user triggers this skill, gather their character and production preferences. Use `ask_user_input` for structured choices. Ask conversationally for open-ended fields. Collect everything you need before running any scripts.

### 1a. Character Details

| Field | Required? | Default | How to collect |
|-------|-----------|---------|----------------|
| `name` | YES | — | Ask directly |
| `ethnicity` | YES | — | Ask directly |
| `appearance` | YES | — | Ask: "Describe their look — hair, eyes, build, age" |
| `personality` | no | "Friendly and curious" | Ask or infer from context |
| `clothing` | no | "Casual modern outfit" | Ask or infer |
| `interaction_style` | no | "Natural, candid" | Ask: "How do they engage with the camera?" |
| `relationship` | no | "Acquaintance" | Ask: "What's their relationship to the viewer?" |
| `art_style` | no | "Photorealistic" | Use `ask_user_input` with options |

If the user gives a brief description (e.g., "an asian girl called Jenny"), infer what you can and fill reasonable defaults. Show the user a summary of all fields and confirm before proceeding.

### 1b. Scene Selection

Use `ask_user_input` (multi-select) for preset scenes, minimum 3:

- `late_night_office` — Dimly lit office, warm desk lamp, city skyline
- `outdoor_grassland` — Open meadow, golden hour, gentle breeze
- `bedroom` — Cozy bedroom, soft ambient light
- `cafe` — Busy café, warm tones, coffee and pastries
- `rooftop` — Urban rooftop, sunset/sunrise, city panorama
- `rain_window` — By window, rain on glass, moody interior

Users can also describe custom scenes.

### 1c. Production Settings

Use `ask_user_input` for:
- **Aspect ratio**: 9:16 (vertical/short-form), 16:9 (horizontal/cinematic), 1:1 (square)
- **Clips per scene**: default 3

### 1d. API Token

If `REPLICATE_API_TOKEN` is not set in the environment, ask the user to provide it. Set it for the session.

---

## Step 2: Build Character Profile

Run the profile builder with collected info:

```bash
export REPLICATE_API_TOKEN=<token>
python3 scripts/build_profile.py \
    --name "<name>" \
    --ethnicity "<ethnicity>" \
    --appearance "<appearance>" \
    --personality "<personality>" \
    --clothing "<clothing>" \
    --art-style "<art_style>" \
    --interaction-style "<interaction_style>" \
    --relationship "<relationship>" \
    --scenes <scene1>,<scene2>,<scene3> \
    --output output/character_profile.json
```

This creates `output/character_profile.json`.

---

## Step 3: Generate Character Reference Image

Generate a character design sheet using `google/nano-banana` via Replicate:

```bash
python3 scripts/replicate_client.py image \
    --prompt "Photorealistic character reference sheet for <name>: <ethnicity> <appearance>, wearing <clothing>. Art style: <art_style>. Show front view, 3/4 view, and side profile on clean white background. Consistent proportions, professional character reference sheet layout, studio lighting, high detail. Expression: neutral with hint of <personality keywords>." \
    --aspect-ratio 16:9 \
    --output output/character_reference.png
```

After generating:
1. Present the image to the user with `present_files`
2. Ask if they're happy or want to regenerate with a tweaked prompt
3. Once approved, update the profile: add `reference_image_url` field to the JSON

---

## Step 4: Generate Video Clips

### 4a. Test clip first

Generate 1 clip from the first scene to verify quality:

```bash
python3 scripts/generate_video.py \
    --profile output/character_profile.json \
    --scene <first_scene_id> \
    --clips 1 \
    --duration 5-10 \
    --aspect-ratio <aspect_ratio> \
    --output-dir output/clips/
```

Present the test clip and metadata to the user. Ask for confirmation before batching.

**Important**: Warn the user that video generation takes 1-5 min per clip.

### 4b. Batch all scenes

```bash
python3 scripts/generate_video.py \
    --profile output/character_profile.json \
    --all-scenes \
    --clips-per-scene <clips_count> \
    --duration 5-10 \
    --aspect-ratio <aspect_ratio> \
    --output-dir output/clips/
```

For 9 clips (3 scenes × 3 clips), expect ~10-30 minutes total.

---

## Step 5: Present Results

After generation, present to the user:
1. Character reference image
2. Summary: clips per scene, total count, estimated cost
3. Sample video clips and metadata via `present_files`
4. The manifest.json

---

## Script Reference

All scripts use **zero pip dependencies** (Python stdlib only). Located in `scripts/`.

| Script | Purpose |
|--------|---------|
| `replicate_client.py` | Replicate HTTP API client — image + video generation |
| `build_profile.py` | Builds character_profile.json from CLI args or JSON input |
| `generate_video.py` | Batch pipeline — prompt construction, generation, metadata, manifest |

### Key CLI commands

```bash
# List scene presets
python3 scripts/build_profile.py --list-presets

# Image generation
python3 scripts/replicate_client.py image --prompt "..." --aspect-ratio 16:9 --output out.png

# Video generation (single test)
python3 scripts/replicate_client.py video --prompt "..." --duration 5 --aspect-ratio 16:9 --output out.mp4

# Batch pipeline
python3 scripts/generate_video.py --profile output/character_profile.json --all-scenes --clips-per-scene 3 --output-dir output/clips/

# Metadata-only mode (no API calls, good for testing)
python3 scripts/generate_video.py --profile output/character_profile.json --all-scenes --metadata-only --output-dir output/clips/
```

---

## Fallback Behavior

- If `REPLICATE_API_TOKEN` is not set → pipeline runs in **placeholder mode**: generates all prompts, metadata, and manifest without making API calls. The user gets the full structure to inspect before committing real API calls.
- If image generation fails → retry once with simplified prompt, then continue to video step.
- If a video clip fails → log error in metadata sidecar, continue with remaining clips.
- Always save partial results.

## Swapping Models

```bash
export REPLICATE_IMAGE_MODEL=google/nano-banana-pro     # higher quality
export REPLICATE_VIDEO_MODEL=kwaivgi/kling-v2.1-pro     # switch to Kling
```

## Important Rules

- All output goes to `output/` or user-specified dir, NOT inside the skill directory
- Always confirm the reference image with the user BEFORE batching video clips
- Always warn about generation time and cost before starting batch runs
- Present files to user with `present_files` tool at each major step
