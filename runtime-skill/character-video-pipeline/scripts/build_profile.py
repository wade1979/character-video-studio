#!/usr/bin/env python3
"""
Character Profile Builder — Creates character_profile.json from inputs.

Usage:
    # From a JSON input file (for programmatic use)
    python3 build_profile.py --from-json input.json --output output/character_profile.json

    # Quick build with inline args
    python3 build_profile.py \
        --name "Aria" \
        --ethnicity "East Asian" \
        --appearance "Long black hair, dark eyes, slim build, mid-20s" \
        --personality "Calm, witty, slightly sarcastic" \
        --clothing "White oversized hoodie, black leggings" \
        --art-style "Anime semi-realistic" \
        --interaction-style "Speaks directly to camera" \
        --relationship "Close friend" \
        --scenes late_night_office,outdoor_grassland,bedroom \
        --output output/character_profile.json
"""

import json
import os
import sys
import argparse
from datetime import datetime, timezone

# =============================================================================
# SCENE PRESETS
# =============================================================================

SCENE_PRESETS = {
    "late_night_office": {
        "scene_id": "late_night_office",
        "scene_name": "Late Night Office",
        "description": "Dimly lit office, warm desk lamp glow, city skyline visible through window, papers and coffee on desk",
        "mood": "Focused, slightly tired",
        "time_of_day": "Night",
        "camera_angle": "Medium close-up, eye level",
    },
    "outdoor_grassland": {
        "scene_id": "outdoor_grassland",
        "scene_name": "Outdoor Grassland",
        "description": "Open meadow with tall grass and wildflowers, golden hour sunlight, gentle breeze",
        "mood": "Peaceful, free-spirited",
        "time_of_day": "Golden hour",
        "camera_angle": "Medium shot, slightly low angle",
    },
    "bedroom": {
        "scene_id": "bedroom",
        "scene_name": "Bedroom",
        "description": "Cozy bedroom with soft ambient lighting, comfortable bed, personal items on nightstand",
        "mood": "Relaxed, intimate",
        "time_of_day": "Evening",
        "camera_angle": "Medium close-up, eye level",
    },
    "cafe": {
        "scene_id": "cafe",
        "scene_name": "Café",
        "description": "Warm café interior, wooden tables, coffee and pastries, people in background, soft chatter",
        "mood": "Social, warm",
        "time_of_day": "Afternoon",
        "camera_angle": "Medium shot, across table angle",
    },
    "rooftop": {
        "scene_id": "rooftop",
        "scene_name": "Rooftop",
        "description": "Urban rooftop with city panorama, railing, scattered potted plants, open sky",
        "mood": "Contemplative, expansive",
        "time_of_day": "Sunset",
        "camera_angle": "Medium shot, slightly low angle with sky visible",
    },
    "rain_window": {
        "scene_id": "rain_window",
        "scene_name": "Rainy Window",
        "description": "Sitting by large window, rain streaking down glass, moody interior with warm lamp, cushions",
        "mood": "Melancholic, cozy",
        "time_of_day": "Overcast afternoon",
        "camera_angle": "Medium close-up, side profile with window light",
    },
}


def build_character(args_dict):
    """Build character dict from provided args, filling in defaults."""
    character = {
        "name": args_dict.get("name", ""),
        "ethnicity": args_dict.get("ethnicity", ""),
        "personality": args_dict.get("personality", "Friendly and curious"),
        "appearance": args_dict.get("appearance", ""),
        "clothing": args_dict.get("clothing", "Casual modern outfit"),
        "interaction_style": args_dict.get("interaction_style", "Natural, candid"),
        "relationship": args_dict.get("relationship", "Acquaintance"),
        "art_style": args_dict.get("art_style", "Photorealistic"),
    }

    # Validate required fields
    missing = [k for k in ["name", "ethnicity", "appearance"] if not character[k]]
    if missing:
        print(f"ERROR: Missing required fields: {', '.join(missing)}", file=sys.stderr)
        sys.exit(1)

    return character


def resolve_scenes(scene_ids):
    """Resolve scene IDs to full scene dicts. Supports presets and custom JSON."""
    scenes = []
    for sid in scene_ids:
        sid = sid.strip()
        if sid in SCENE_PRESETS:
            scenes.append(SCENE_PRESETS[sid].copy())
        else:
            # Check if it's a path to a custom scene JSON
            if os.path.isfile(sid):
                with open(sid, "r", encoding="utf-8") as f:
                    custom = json.load(f)
                    if isinstance(custom, list):
                        scenes.extend(custom)
                    else:
                        scenes.append(custom)
            else:
                print(f"WARNING: Unknown scene '{sid}', creating minimal entry.", file=sys.stderr)
                scenes.append({
                    "scene_id": sid,
                    "scene_name": sid.replace("_", " ").title(),
                    "description": f"Custom scene: {sid}",
                    "mood": "Neutral",
                    "time_of_day": "Day",
                    "camera_angle": "Medium shot, eye level",
                })
    return scenes


def build_profile(character, scenes, reference_image_url=None):
    """Assemble the full profile dict."""
    profile = {
        "character": character,
        "scenes": scenes,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if reference_image_url:
        profile["reference_image_url"] = reference_image_url
    return profile


def main():
    parser = argparse.ArgumentParser(description="Build a character profile for the video pipeline")

    # Input modes
    parser.add_argument("--from-json", help="Load character + scenes from a JSON file")

    # Character fields
    parser.add_argument("--name", help="Character name")
    parser.add_argument("--ethnicity", help="Ethnic/racial appearance")
    parser.add_argument("--personality", default="Friendly and curious")
    parser.add_argument("--appearance", help="Physical description")
    parser.add_argument("--clothing", default="Casual modern outfit")
    parser.add_argument("--art-style", default="Photorealistic", dest="art_style")
    parser.add_argument("--interaction-style", default="Natural, candid", dest="interaction_style")
    parser.add_argument("--relationship", default="Acquaintance")

    # Scenes
    parser.add_argument("--scenes", help="Comma-separated scene IDs or paths to custom scene JSON files")

    # Reference image
    parser.add_argument("--reference-image", help="URL of character reference image", dest="reference_image")

    # Output
    parser.add_argument("--output", default="output/character_profile.json", help="Output path")

    # Utility
    parser.add_argument("--list-presets", action="store_true", help="List available scene presets and exit")

    args = parser.parse_args()

    if args.list_presets:
        print("Available scene presets:")
        for sid, scene in SCENE_PRESETS.items():
            print(f"  {sid:25s} — {scene['scene_name']}: {scene['description'][:60]}...")
        sys.exit(0)

    if args.from_json:
        with open(args.from_json, "r", encoding="utf-8") as f:
            data = json.load(f)
        character = build_character(data.get("character", data))
        if "scenes" in data:
            scenes = data["scenes"] if isinstance(data["scenes"][0], dict) else resolve_scenes(data["scenes"])
        else:
            print("ERROR: JSON input must contain 'scenes'", file=sys.stderr)
            sys.exit(1)
        reference_url = data.get("reference_image_url", args.reference_image)
    else:
        if not args.scenes:
            parser.error("Must specify --scenes or --from-json")
        character = build_character(vars(args))
        scene_ids = [s.strip() for s in args.scenes.split(",")]
        scenes = resolve_scenes(scene_ids)
        reference_url = args.reference_image

    profile = build_profile(character, scenes, reference_url)

    # Save
    os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)

    print(f"Profile saved: {args.output}")
    print(f"  Character: {character['name']} ({character['art_style']})")
    print(f"  Scenes: {len(scenes)} — {', '.join(s['scene_id'] for s in scenes)}")


if __name__ == "__main__":
    main()
