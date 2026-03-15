#!/usr/bin/env python3
"""
Character Video Pipeline — Video Generation Script (Model-Agnostic)

This script orchestrates batch video clip generation for a character across scenes.
The actual video generation backend is pluggable — swap VIDEO_API_ENDPOINT and
adapt _call_video_api() for your provider (Kling, Runway, Pika, etc.).

Usage:
    # Single scene
    python3 generate_video.py --profile output/character_profile.json \
        --scene late_night_office --clips 3 --output-dir output/clips/

    # All scenes
    python3 generate_video.py --profile output/character_profile.json \
        --all-scenes --clips-per-scene 3 --output-dir output/clips/

    # Generate metadata only (no video API calls)
    python3 generate_video.py --profile output/character_profile.json \
        --all-scenes --metadata-only --output-dir output/clips/
"""

import json
import os
import sys
import time
import argparse
import random
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError

# =============================================================================
# BACKEND CONFIGURATION — Replicate API
#
# Image model: google/nano-banana  (character reference sheet)
# Video model: bytedance/seedance-1-pro-fast  (clip generation)
#
# Set REPLICATE_API_TOKEN env var. Swap models via env vars:
#   REPLICATE_IMAGE_MODEL, REPLICATE_VIDEO_MODEL
# =============================================================================

# Add scripts dir to path so we can import replicate_client
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    from replicate_client import generate_video as _replicate_generate_video
    from replicate_client import generate_image as _replicate_generate_image
    REPLICATE_AVAILABLE = True
except ImportError:
    REPLICATE_AVAILABLE = False

VIDEO_BACKEND_NAME = os.environ.get("REPLICATE_VIDEO_MODEL", "kwaivgi/kling-v2.6")

# Cost estimate per clip in CNY (Seedance fast ≈ $0.06-0.30/clip ≈ ¥0.4-2.2)
COST_PER_CLIP_CNY = 2.0


def _is_http_url(value):
    if not value:
        return False
    v = str(value).strip().lower()
    return v.startswith("http://") or v.startswith("https://")


def _call_video_api(prompt, duration, aspect_ratio, reference_image_url, output_path, metadata_only=False, generate_audio=False):
    """
    Call Replicate's video generation API.

    Supports multiple backends (Seedance, Kling, etc.) via REPLICATE_VIDEO_MODEL env var.

    Falls back to placeholder mode if:
      - REPLICATE_API_TOKEN is not set
      - replicate_client import fails
      - --metadata-only flag is set

    Returns dict with: video_url, success, error, backend
    """
    if metadata_only or not REPLICATE_AVAILABLE or not os.environ.get("REPLICATE_API_TOKEN"):
        reason = "metadata-only mode" if metadata_only else (
            "replicate_client not found" if not REPLICATE_AVAILABLE else
            "REPLICATE_API_TOKEN not set"
        )
        return {
            "video_url": output_path,
            "success": True,
            "error": None,
            "backend": f"placeholder ({reason})",
            "note": f"Skipped real generation: {reason}."
        }

    # Clamp duration to supported values (5 or 10)
    clamped_duration = 5 if duration <= 7 else 10

    result = _replicate_generate_video(
        prompt=prompt,
        duration=clamped_duration,
        aspect_ratio=aspect_ratio,
        image_url=reference_image_url if reference_image_url else None,
        output_path=output_path,
        timeout=600,
        generate_audio=generate_audio,
    )

    return {
        "video_url": result.get("url") or output_path,
        "success": result.get("success", False),
        "error": result.get("error"),
        "backend": result.get("model", VIDEO_BACKEND_NAME),
        "prediction_id": result.get("prediction_id"),
        "predict_time": result.get("predict_time"),
    }


# =============================================================================
# FRAME EXTRACTION & START IMAGE GENERATION
# =============================================================================

def extract_last_frame(video_path, output_image_path):
    """Extract the last frame of a video using ffmpeg. Returns the output path or None on failure."""
    import subprocess
    try:
        # Get duration first
        probe = subprocess.run(
            ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", video_path],
            capture_output=True, text=True, timeout=30,
        )
        duration = float(probe.stdout.strip())
        # Seek to near the end and grab the last frame
        seek_time = max(0, duration - 0.1)
        subprocess.run(
            ["ffmpeg", "-y", "-ss", str(seek_time), "-i", video_path,
             "-frames:v", "1", "-q:v", "2", output_image_path],
            capture_output=True, text=True, timeout=30, check=True,
        )
        if os.path.exists(output_image_path):
            return output_image_path
    except Exception as e:
        print(f"    ⚠ Failed to extract last frame: {e}")
    return None


def generate_start_image(character, scene, first_frame_desc, aspect_ratio, output_path, reference_image_url=None, metadata_only=False):
    """Generate a single image for the start clip's first frame using the image model.

    If reference_image_url is provided, it's passed as image_input so the model
    matches the character's appearance from the reference sheet.

    Returns dict with 'url' and 'local_path', or None if skipped/failed.
    """
    if metadata_only or not REPLICATE_AVAILABLE or not os.environ.get("REPLICATE_API_TOKEN"):
        return None

    prompt = (
        f"Use the exact same person from the reference image. "
        f"Keep her exact face, exact hair, exact body, exact skin tone — identical person. "
        f"Place her in this scene: {first_frame_desc}. "
        f"Scene setting: {scene['description']}. Mood: {scene['mood']}. "
        f"Time of day: {scene.get('time_of_day', 'Day')}. "
        f"She is wearing {character['clothing']}. "
        f"Photorealistic, cinematic still frame, high detail, natural lighting."
    )

    image_input = None
    if reference_image_url:
        if _is_http_url(reference_image_url):
            image_input = [reference_image_url]
        elif os.path.isfile(str(reference_image_url)):
            local_ref_uri = local_image_to_data_uri(str(reference_image_url))
            if local_ref_uri:
                image_input = [local_ref_uri]

    print(f"    📸 Generating start frame image{' (with character ref)' if image_input else ''}...")
    result = _replicate_generate_image(
        prompt=prompt,
        aspect_ratio=aspect_ratio,
        output_path=output_path,
        image_input=image_input,
    )
    if result.get("success") and result.get("url"):
        print(f"    ✓ Start frame ready")
        return {"url": result["url"], "local_path": output_path}
    else:
        error = result.get("error", "unknown error")
        if "flagged as sensitive" in str(error).lower() or "E005" in str(error):
            print(f"\n    ✗ BLOCKED: Safety filter rejected the start frame generation.")
            print(f"      Error: {error}")
            print(f"      Please modify your character description, clothing, or scene to avoid triggering the filter.")
            sys.exit(1)
        else:
            print(f"    ⚠ Start frame generation failed: {error}, proceeding without")
            return None


def local_image_to_data_uri(local_path):
    """Convert a local image to a base64 data URI for passing to Replicate.
    Recommended for files under 1MB."""
    import base64
    import mimetypes

    if not os.path.exists(local_path):
        return None

    content_type = mimetypes.guess_type(local_path)[0] or "image/jpeg"

    try:
        with open(local_path, "rb") as f:
            image_data = f.read()
        b64 = base64.b64encode(image_data).decode("utf-8")
        return f"data:{content_type};base64,{b64}"
    except Exception as e:
        print(f"    ⚠ Failed to encode frame: {e}")
    return None


# =============================================================================
# ACTION ARCS — 3-stage sequences (start → middle → finish) per scene
#
# Each arc is a continuous narrative. The last_frame of one stage matches
# the first_frame of the next, enabling seamless stitching.
# =============================================================================

STAGES = ["start", "middle", "finish"]

CLIPS_PER_STAGE = 1

SCENE_ACTION_ARCS = {
    "late_night_office": [
        {
            "start": {
                "actions": [
                    "Typing on laptop, pauses, leans back and stretches arms above head alluringly, oversized shirt riding up slightly, glances at camera with a tired but flirty smile",
                    "Writing notes under desk lamp, looks up through her lashes at the camera, smiles playfully, reaches slowly for coffee cup",
                ],
                "first_frame": "Seated at desk, soft lamplight on face, laptop glow illuminating her, legs crossed, city skyline through window",
                "last_frame": "Holding coffee cup near her lips, looking directly at camera with a playful tired smile",
            },
            "middle": {
                "actions": [
                    "Sips coffee slowly while maintaining eye contact with camera, sets cup down, tilts head and runs fingers through hair, leans back with a teasing stretch",
                    "Takes a slow sip of coffee, lowers cup revealing a coy smile, stretches her neck to the side exposing her collarbone, runs hand through hair",
                ],
                "first_frame": "Holding coffee cup near her lips, looking directly at camera with a playful tired smile",
                "last_frame": "Leaning back in chair, one hand in hair, head tilted, relaxed alluring expression",
            },
            "finish": {
                "actions": [
                    "Drops hand from hair, turns to look out window at city lights, then looks back at camera with a soft inviting smile, rests chin on hand",
                    "Lowers hand slowly, gazes out at the city skyline, turns back to camera with a warm intimate look, leans forward slightly",
                ],
                "first_frame": "Leaning back in chair, one hand in hair, head tilted, relaxed alluring expression",
                "last_frame": "Looking at camera with soft intimate smile, chin resting on hand, warm lamplight on face, city lights behind",
            },
        },
    ],
    "outdoor_grassland": [
        {
            "start": {
                "actions": [
                    "Walking slowly through tall grass, trailing fingers across the blades, glances back at camera over her shoulder with a playful inviting look",
                    "Strolling barefoot through the meadow, wind catching her hair and clothes, looks at camera with a teasing smile, beckons subtly",
                ],
                "first_frame": "Walking through golden meadow, golden hour backlighting her silhouette, hair glowing, looking over shoulder at camera",
                "last_frame": "Standing still in grass, turned halfway toward camera, wind in hair, playful knowing smile",
            },
            "middle": {
                "actions": [
                    "Turns to face camera, kneels down gracefully to pick a wildflower, holds it up near her face, smells it with eyes closed, peaceful expression",
                    "Faces camera, bends down slowly and plucks a flower, brings it close to her face, inhales with eyes fluttering closed, serene and alluring",
                ],
                "first_frame": "Standing still in grass, turned halfway toward camera, wind in hair, playful knowing smile",
                "last_frame": "Kneeling in golden grass, flower near her face, eyes closed, peaceful expression, golden light on skin",
            },
            "finish": {
                "actions": [
                    "Opens eyes slowly, tucks flower behind her ear, stands up and faces the breeze with arms slightly out, spins gently, looks at camera with a radiant carefree smile",
                    "Eyes open with a dreamy look, places flower behind ear, rises gracefully, tilts face to the sunset, hair blowing, turns to camera with a warm glowing smile",
                ],
                "first_frame": "Kneeling in golden grass, flower near her face, eyes closed, peaceful expression, golden light on skin",
                "last_frame": "Standing in meadow, flower behind ear, golden sunset backlighting her, looking at camera with radiant smile, wind in hair",
            },
        },
    ],
    "bedroom": [
        {
            "start": {
                "actions": [
                    "Lying in bed, stretches slowly with arms above head, rolls to face camera with sleepy eyes and a soft cute smile, runs fingers through messy hair",
                    "Eyes flutter open, stretches lazily, props herself up on one elbow facing camera, gives a slow sleepy smile, tucks messy hair behind ear",
                ],
                "first_frame": "Lying in bed on her side, soft warm ambient light, messy hair on pillow, eyes half open, looking at camera",
                "last_frame": "Propped up on elbow in bed, messy hair, looking at camera with a warm sleepy smile, hand in hair",
            },
            "middle": {
                "actions": [
                    "Sits up slowly, reaches for phone on nightstand, reads a message, smiles shyly, hugs knees to chest looking at camera with a playful expression",
                    "Pushes herself up to sit, grabs phone, reads something that makes her smile, looks at camera with a knowing grin, tucks hair behind ear",
                ],
                "first_frame": "Propped up on elbow in bed, messy hair, looking at camera with a warm sleepy smile, hand in hair",
                "last_frame": "Sitting on bed hugging knees, phone in hand, looking at camera with shy playful smile, hair tucked behind ear",
            },
            "finish": {
                "actions": [
                    "Puts phone down, swings legs off bed, stands and walks to the window, turns back toward camera with a soft warm look, morning light on her face",
                    "Sets phone aside, stretches once more, pads to the window, pulls curtain open letting light wash over her, looks back at camera with a warm gentle smile",
                ],
                "first_frame": "Sitting on bed hugging knees, phone in hand, looking at camera with shy playful smile, hair tucked behind ear",
                "last_frame": "Standing at window, morning light on her face, looking back at camera over shoulder with soft warm smile",
            },
        },
    ],
    "cafe": [
        {
            "start": {
                "actions": [
                    "Sitting by the window, notices camera, gives a surprised then delighted smile, tucks hair behind ear, leans forward on the table with both hands under chin",
                    "Seated at café table, spots camera, lights up with a warm flirty smile, props chin on hand, tilts head playfully",
                ],
                "first_frame": "Sitting at café window seat, warm afternoon light on her face, looking up at camera with a bright surprised smile",
                "last_frame": "Leaning forward on table, chin on hands, looking at camera with flirty tilted-head smile, soft window light",
            },
            "middle": {
                "actions": [
                    "Picks up latte, wraps both hands around the cup, takes a slow sip while looking at camera over the rim, lowers cup to reveal a teasing smile, smiles warmly",
                    "Reaches for her latte, holds it close with both hands, takes a delicate sip while maintaining eye contact through the steam, lowers cup with a coy smile",
                ],
                "first_frame": "Leaning forward on table, chin on hands, looking at camera with flirty tilted-head smile, soft window light",
                "last_frame": "Holding latte near her lips, looking at camera with playful eyes over the rim, steam rising, warm lighting",
            },
            "finish": {
                "actions": [
                    "Sets cup down, leans back relaxed, gazes out window dreamily, then looks back at camera with a warm lingering smile, rests cheek on hand",
                    "Puts latte down slowly, glances out the window at passersby, turns back to camera with a soft intimate gaze, rests chin on palm, slight knowing smile",
                ],
                "first_frame": "Holding latte near her lips, looking at camera with playful eyes over the rim, steam rising, warm lighting",
                "last_frame": "Cheek resting on hand, gazing at camera with warm dreamy intimate smile, soft café lighting, window behind",
            },
        },
    ],
    "rooftop": [
        {
            "start": {
                "actions": [
                    "Walking toward the railing, wind catching her hair and clothes, reaches the edge, turns to look at camera over her shoulder with a confident alluring smile",
                    "Strolling across the rooftop, silhouetted against the skyline, reaches the railing, leans on it and turns to camera with a playful wind-swept look",
                ],
                "first_frame": "Walking across rooftop toward railing, city skyline and golden hour light behind her, hair blowing, looking at camera",
                "last_frame": "Leaning on railing, turned toward camera, wind in hair, confident smile, golden sky behind",
            },
            "middle": {
                "actions": [
                    "Leans on railing facing camera, wind tousling her hair, tilts head back slightly feeling the breeze on her neck, closes eyes with a serene alluring expression",
                    "Rests against railing, faces camera, lets the wind play with her hair, lifts chin to the sky, eyes closed, peaceful and alluring expression",
                ],
                "first_frame": "Leaning on railing, turned toward camera, wind in hair, confident smile, golden sky behind",
                "last_frame": "Against railing, chin tilted up, eyes closed, wind in hair, serene expression, golden sunset glow on skin",
            },
            "finish": {
                "actions": [
                    "Opens eyes slowly, looks at camera with a warm glowing smile, pushes off railing, walks toward camera, hair blowing, sunset behind her",
                    "Eyes open gently, meets camera with a radiant intimate look, steps away from railing toward camera, sunset backlighting her silhouette, soft smile",
                ],
                "first_frame": "Against railing, chin tilted up, eyes closed, wind in hair, serene expression, golden sunset glow on skin",
                "last_frame": "Walking toward camera, sunset framing her silhouette, hair flowing, warm radiant smile, golden light",
            },
        },
    ],
    "rain_window": [
        {
            "start": {
                "actions": [
                    "Curled up on windowsill with warm mug, watching rain, notices camera, gives a soft shy smile, shifts to face camera, pulls knees closer",
                    "Seated on windowsill hugging her knees, mug beside her, rain on glass, turns to camera with a gentle intimate look, tucks hair behind ear",
                ],
                "first_frame": "Curled up on windowsill, warm mug nearby, rain streaking down glass, soft moody light, looking at camera with gentle eyes",
                "last_frame": "Facing camera on windowsill, knees pulled up, hair tucked behind ear, soft shy smile, rain on glass behind",
            },
            "middle": {
                "actions": [
                    "Reaches out and traces a raindrop down the glass with her fingertip, turns back to camera with a dreamy thoughtful look, gives a soft dreamy smile",
                    "Leans toward the glass, follows a raindrop with her finger, presses palm to the cold window, looks at camera with vulnerable tender eyes",
                ],
                "first_frame": "Facing camera on windowsill, knees pulled up, hair tucked behind ear, soft shy smile, rain on glass behind",
                "last_frame": "Hand pressed against rainy window, head slightly tilted, looking at camera with tender dreamy expression, moody lighting",
            },
            "finish": {
                "actions": [
                    "Pulls hand from glass, reaches for blanket and wraps it around her shoulders, picks up mug, takes a sip, looks at camera with a warm cozy intimate smile",
                    "Lowers hand from window, grabs blanket and snuggles into it, cradles mug close, meets camera with a soft contented inviting look, eyes gentle",
                ],
                "first_frame": "Hand pressed against rainy window, head slightly tilted, looking at camera with tender dreamy expression, moody lighting",
                "last_frame": "Wrapped in blanket on windowsill, cradling mug, looking at camera with warm intimate gentle smile, rain outside, cozy glow",
            },
        },
    ],
}

DEFAULT_ACTION_ARC = {
    "start": {
        "actions": [
            "Notices camera, gives a surprised then delighted smile, tucks hair behind ear, tilts head playfully",
            "Looks up at camera, eyes brighten, shifts posture to face camera directly, gives a flirty wave",
        ],
        "first_frame": "In scene, noticing camera, soft flattering light on face, beginning to smile",
        "last_frame": "Facing camera, hair tucked behind ear, playful tilted-head smile, engaged expression",
    },
    "middle": {
        "actions": [
            "Leans toward camera with a teasing smile, runs fingers through hair, gives a coy smile, holds eye contact",
            "Steps closer, maintains eye contact, tilts chin down looking up through lashes, slow confident smile forming",
        ],
        "first_frame": "Facing camera, hair tucked behind ear, playful tilted-head smile, engaged expression",
        "last_frame": "Leaning slightly forward, hand in hair, looking at camera with flirty confident gaze",
    },
    "finish": {
        "actions": [
            "Relaxes into a warm intimate smile, settles into a comfortable pose, gives camera a soft lingering look",
            "Eases back with a contented sigh, meets camera with a warm inviting gaze, rests chin on hand",
        ],
        "first_frame": "Leaning slightly forward, hand in hair, looking at camera with flirty confident gaze",
        "last_frame": "Relaxed alluring pose, warm intimate smile at camera, soft flattering light",
    },
}


def get_arc_for_scene(scene_id):
    """Pick a random 3-stage action arc for a scene."""
    arcs = SCENE_ACTION_ARCS.get(scene_id)
    if arcs:
        return random.choice(arcs)
    return DEFAULT_ACTION_ARC


# =============================================================================
# PROMPT BUILDER
# =============================================================================

def build_clip_prompt(character, scene, action, duration):
    """Construct a detailed generation prompt from character profile + scene + action."""
    parts = [
        f"{character['art_style']} video clip, {duration}s.",
        f"Character: {character['name']}, {character['appearance']}, wearing {character['clothing']}.",
        f"She is flirty and confident, making subtle eye contact with the camera.",
        f"Scene: {scene['description']}.",
        f"Mood: {scene['mood']}. Time of day: {scene.get('time_of_day', 'Day')}.",
        f"Camera: {scene.get('camera_angle', 'Medium shot, eye level')}.",
        f"Action: {action}.",
        "Flattering angles, soft cinematic lighting. Smooth, graceful motion. Consistent character appearance throughout.",
    ]
    return " ".join(parts)


# =============================================================================
# METADATA GENERATOR
# =============================================================================

def generate_emotion_tags(mood, action):
    """Derive emotion tags from mood and action text."""
    tags = set()
    mood_lower = mood.lower()
    action_lower = action.lower()

    emotion_keywords = {
        "calm": ["calm", "peaceful", "serene", "relaxed", "gentle"],
        "focused": ["typing", "writing", "reading", "work", "screen", "focused"],
        "contemplative": ["thinking", "thoughtful", "looking out", "lost in thought", "reflective"],
        "happy": ["smile", "smiling", "laughing", "joyful", "happy", "cheerful"],
        "tired": ["tired", "yawn", "rubbing eyes", "sleepy", "drowsy"],
        "playful": ["playful", "twirling", "dangling", "gesturing"],
        "melancholic": ["rain", "moody", "melancholy", "sad", "lonely"],
        "energetic": ["stretch", "walking", "breeze", "sunrise"],
        "cozy": ["warm", "blanket", "mug", "cozy", "curled"],
    }

    combined = mood_lower + " " + action_lower
    for tag, keywords in emotion_keywords.items():
        if any(kw in combined for kw in keywords):
            tags.add(tag)

    return sorted(tags) if tags else ["neutral"]


def generate_style_tags(character, scene):
    """Derive style tags from character and scene info."""
    tags = set()
    art = character.get("art_style", "").lower()
    desc = scene.get("description", "").lower()
    time = scene.get("time_of_day", "").lower()

    # Art style
    for token in art.split():
        if token not in ("style", "art", "and", "the", "a"):
            tags.add(token)

    # Lighting from time of day
    time_tags = {
        "night": "night scene",
        "evening": "evening light",
        "sunset": "golden hour",
        "sunrise": "golden hour",
        "golden hour": "golden hour",
        "morning": "morning light",
        "day": "daylight",
        "afternoon": "afternoon light",
    }
    for key, val in time_tags.items():
        if key in time:
            tags.add(val)

    # Scene atmosphere
    if "dim" in desc or "lamp" in desc:
        tags.add("warm lighting")
    if "rain" in desc:
        tags.add("rainy atmosphere")
    if "city" in desc or "urban" in desc:
        tags.add("urban")
    if "grass" in desc or "meadow" in desc or "outdoor" in desc:
        tags.add("natural setting")

    return sorted(tags) if tags else ["standard"]


def build_clip_metadata(
    clip_id,
    character,
    scene,
    action,
    prompt,
    duration,
    aspect_ratio,
    reference_url,
    output_path,
    backend_result,
    stage="start",
    first_frame="",
    last_frame="",
    start_frame_image="",
    end_frame_image="",
):
    """Build the full metadata dict for a single clip."""
    return {
        "clip_id": clip_id,
        "character_name": character["name"],
        "scene_id": scene["scene_id"],
        "scene_name": scene["scene_name"],
        "stage": stage,
        "prompt_used": prompt,
        "duration_seconds": duration,
        "aspect_ratio": aspect_ratio,
        "action": action,
        "mood": scene["mood"],
        "emotion_tags": generate_emotion_tags(scene["mood"], action),
        "style_tags": generate_style_tags(character, scene),
        "camera_angle": scene.get("camera_angle", "Medium shot, eye level"),
        "first_frame_description": f"{character['name']}: {first_frame}",
        "last_frame_description": f"{character['name']}: {last_frame}",
        "start_frame_image": start_frame_image,
        "end_frame_image": end_frame_image,
        "reference_image_url": reference_url or "",
        "video_url": backend_result.get("video_url", output_path),
        "video_local_path": output_path,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "backend": backend_result.get("backend", VIDEO_BACKEND_NAME),
        "estimated_cost_cny": COST_PER_CLIP_CNY,
        "generation_success": backend_result.get("success", False),
        "error": backend_result.get("error"),
    }


# =============================================================================
# PIPELINE ORCHESTRATION
# =============================================================================

def load_profile(profile_path):
    """Load and validate the character profile JSON."""
    with open(profile_path, "r", encoding="utf-8") as f:
        profile = json.load(f)

    character = profile.get("character")
    scenes = profile.get("scenes", [])

    if not character:
        print("ERROR: character_profile.json must contain a 'character' object.", file=sys.stderr)
        sys.exit(1)
    if not scenes:
        print("ERROR: character_profile.json must contain at least one scene.", file=sys.stderr)
        sys.exit(1)

    # Fill defaults
    character.setdefault("personality", "Friendly and curious")
    character.setdefault("clothing", "Casual modern outfit")
    character.setdefault("interaction_style", "Natural, candid")
    character.setdefault("relationship", "Acquaintance")
    character.setdefault("art_style", "Photorealistic")

    return character, scenes, profile


def generate_clips_for_scene(character, scene, clips_count, duration_range, aspect_ratio, reference_url, output_dir, clip_counter_start=0, metadata_only=False, generate_audio=False):
    """Generate 3 clips (1 per stage × 3 stages) for a single scene using a continuous action arc.

    Frame chaining:
      - start: generates a start-frame image from the first_frame description, uses it as start_image
      - middle: extracts last frame from start clip, uses it as start_image
      - finish: extracts last frame from middle clip, uses it as start_image
    """
    os.makedirs(output_dir, exist_ok=True)

    arc = get_arc_for_scene(scene["scene_id"])
    results = []
    char_name_slug = character["name"].lower().replace(" ", "_")
    prev_clip_path = None

    for i, stage in enumerate(STAGES):
        clip_num = clip_counter_start + i + 1
        stage_data = arc[stage]
        action = stage_data["actions"][0]
        first_frame = stage_data["first_frame"]
        last_frame = stage_data["last_frame"]

        clip_id = f"{char_name_slug}_{scene['scene_id']}_{clip_num:03d}"
        duration = random.randint(*duration_range)

        # Determine the start_image URL for this clip
        start_image_url = None
        start_frame_local_path = ""
        end_frame_local_path = ""

        if stage == "start":
            start_img_path = os.path.join(output_dir, f"{clip_id}_start_frame.jpg")
            start_result = generate_start_image(
                character, scene, first_frame, aspect_ratio,
                start_img_path, reference_image_url=reference_url,
                metadata_only=metadata_only,
            )
            if start_result:
                start_image_url = start_result["url"]
                start_frame_local_path = start_result["local_path"]
        else:
            if prev_clip_path and os.path.exists(prev_clip_path):
                frame_path = os.path.join(output_dir, f"{clip_id}_start_frame.jpg")
                extracted = extract_last_frame(prev_clip_path, frame_path)
                if extracted:
                    print(f"  🔗 Extracted last frame from previous clip")
                    start_frame_local_path = extracted
                    start_image_url = local_image_to_data_uri(extracted)
                    if not start_image_url:
                        print(f"  ⚠ Failed to encode frame, proceeding without")

        # Build prompt with explicit frame continuity instructions
        prompt = build_clip_prompt(character, scene, action, duration)
        prompt += f" Starting frame: {first_frame}. Ending frame: {last_frame}."

        output_path = os.path.join(output_dir, f"{clip_id}.mp4")

        print(f"  [{clip_id}] ({stage}) Generating {duration}s clip — {action[:50]}...")

        backend_result = _call_video_api(
            prompt=prompt,
            duration=duration,
            aspect_ratio=aspect_ratio,
            reference_image_url=start_image_url,
            output_path=output_path,
            metadata_only=metadata_only,
            generate_audio=generate_audio,
        )

        if backend_result.get("success") and os.path.exists(output_path):
            end_frame_path = os.path.join(output_dir, f"{clip_id}_end_frame.jpg")
            extracted_end = extract_last_frame(output_path, end_frame_path)
            if extracted_end:
                end_frame_local_path = extracted_end

        meta = build_clip_metadata(
            clip_id=clip_id,
            character=character,
            scene=scene,
            action=action,
            prompt=prompt,
            duration=duration,
            aspect_ratio=aspect_ratio,
            reference_url=reference_url,
            output_path=output_path,
            backend_result=backend_result,
            stage=stage,
            first_frame=first_frame,
            last_frame=last_frame,
            start_frame_image=start_frame_local_path,
            end_frame_image=end_frame_local_path,
        )

        # Save metadata sidecar
        meta_path = os.path.join(output_dir, f"{clip_id}_meta.json")
        with open(meta_path, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)

        results.append(meta)

        if backend_result.get("success"):
            print(f"    ✓ Success — {backend_result.get('backend', 'unknown')} backend")
            prev_clip_path = output_path
        else:
            print(f"    ✗ Failed — {backend_result.get('error', 'unknown error')}")
            prev_clip_path = None

    return results


def build_manifest(character, scenes_data, all_clips, output_dir, profile_path, reference_url):
    """Build and save the master manifest.json."""
    scenes_summary = {}
    for scene_id, clips in scenes_data.items():
        scenes_summary[scene_id] = {
            "clip_count": len(clips),
            "clips": [c["video_local_path"] for c in clips],
        }

    total_cost = sum(c.get("estimated_cost_cny", COST_PER_CLIP_CNY) for c in all_clips)

    manifest = {
        "character_profile": profile_path,
        "reference_image": reference_url or "",
        "total_clips": len(all_clips),
        "total_estimated_cost_cny": round(total_cost, 2),
        "scenes": scenes_summary,
        "all_clips": [
            {
                "clip_id": c["clip_id"],
                "stage": c["stage"],
                "path": c["video_local_path"],
                "metadata": c["video_local_path"].replace(".mp4", "_meta.json"),
                "action": c["action"],
                "duration": c["duration_seconds"],
                "success": c["generation_success"],
            }
            for c in all_clips
        ],
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }

    manifest_path = os.path.join(output_dir, "manifest.json")
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)

    print(f"\nManifest saved: {manifest_path}")
    return manifest


# =============================================================================
# CLI ENTRY POINT
# =============================================================================

def main():
    parser = argparse.ArgumentParser(description="Character Video Pipeline — Batch clip generation")
    parser.add_argument("--profile", required=True, help="Path to character_profile.json")
    parser.add_argument("--scene", help="Generate clips for a specific scene_id")
    parser.add_argument("--all-scenes", action="store_true", help="Generate clips for all scenes")
    parser.add_argument("--clips", "--clips-per-scene", type=int, default=3, dest="clips_per_scene",
                        help="Number of clips per scene (default: 3)")
    parser.add_argument("--duration", default="5-10",
                        help="Duration range 'min-max' in seconds (default: 5-10)")
    parser.add_argument("--aspect-ratio", default="9:16", choices=["9:16", "16:9", "1:1"],
                        help="Aspect ratio (default: 9:16)")
    parser.add_argument("--output-dir", default="output/clips/", help="Output directory")
    parser.add_argument("--metadata-only", action="store_true",
                        help="Generate metadata and prompts without calling video API")
    parser.add_argument("--audio", action="store_true",
                        help="Enable audio generation (Kling v2.6+)")

    args = parser.parse_args()

    if not args.scene and not args.all_scenes:
        parser.error("Must specify --scene SCENE_ID or --all-scenes")

    duration_parts = args.duration.split("-")
    duration_range = (int(duration_parts[0]), int(duration_parts[1]))

    character, scenes, profile = load_profile(args.profile)
    reference_url = profile.get("reference_image_url", "")

    # Filter scenes
    if args.scene:
        target_scenes = [s for s in scenes if s["scene_id"] == args.scene]
        if not target_scenes:
            print(f"ERROR: Scene '{args.scene}' not found in profile.", file=sys.stderr)
            sys.exit(1)
    else:
        target_scenes = scenes

    clips_per_scene = len(STAGES)
    print(f"Character: {character['name']}")
    print(f"Scenes: {len(target_scenes)}")
    print(f"Clips per scene: {clips_per_scene} (1 per stage × {len(STAGES)} stages)")
    print(f"Duration: {args.duration}s | Aspect: {args.aspect_ratio}")
    print(f"Output: {args.output_dir}")
    if args.metadata_only:
        print("MODE: Metadata only (no video API calls)")
    print("=" * 60)

    all_clips = []
    scenes_data = {}

    for scene in target_scenes:
        print(f"\n▶ Scene: {scene['scene_name']} ({scene['scene_id']})")
        scene_clips = generate_clips_for_scene(
            character=character,
            scene=scene,
            clips_count=args.clips_per_scene,
            duration_range=duration_range,
            aspect_ratio=args.aspect_ratio,
            reference_url=reference_url,
            output_dir=args.output_dir,
            metadata_only=args.metadata_only,
            generate_audio=args.audio,
        )
        scenes_data[scene["scene_id"]] = scene_clips
        all_clips.extend(scene_clips)

    # Build manifest
    output_root = os.path.dirname(args.output_dir.rstrip("/"))
    manifest = build_manifest(
        character=character,
        scenes_data=scenes_data,
        all_clips=all_clips,
        output_dir=output_root or "output",
        profile_path=args.profile,
        reference_url=reference_url,
    )

    # Summary
    success_count = sum(1 for c in all_clips if c["generation_success"])
    fail_count = len(all_clips) - success_count
    total_cost = manifest["total_estimated_cost_cny"]

    print("\n" + "=" * 60)
    print(f"DONE — {len(all_clips)} clips processed")
    print(f"  ✓ Success: {success_count} | ✗ Failed: {fail_count}")
    print(f"  Estimated cost: ¥{total_cost:.2f}")
    print(f"  Manifest: {output_root or 'output'}/manifest.json")


if __name__ == "__main__":
    main()
