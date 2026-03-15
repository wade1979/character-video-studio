#!/usr/bin/env python3
"""
Replicate API Client — Shared utility for image and video generation.

Uses Replicate's HTTP API directly (no pip dependencies).
Set REPLICATE_API_TOKEN environment variable before use.

Image model: google/nano-banana
Video model: bytedance/seedance-1-pro-fast

Both are configurable — swap models by changing the constants below.
"""

import json
import os
import sys
import time
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError

API_BASE = "https://api.replicate.com/v1"


def _format_http_error(e):
    code = getattr(e, "code", None)
    reason = getattr(e, "reason", "")
    body = ""
    try:
        raw = e.read()
        body = raw.decode("utf-8", errors="replace") if raw else ""
    except Exception:
        body = ""
    if body:
        body = body.strip().replace("\n", " ")
        if len(body) > 1200:
            body = body[:1200] + "...(truncated)"
    parts = [f"HTTP {code}" if code else "HTTP error"]
    if reason:
        parts.append(str(reason))
    if body:
        parts.append(f"body={body}")
    return " | ".join(parts)

# ---------------------------------------------------------------------------
# Model configuration — change these to swap models
# ---------------------------------------------------------------------------
IMAGE_MODEL = os.environ.get("REPLICATE_IMAGE_MODEL", "google/nano-banana")
VIDEO_MODEL = os.environ.get("REPLICATE_VIDEO_MODEL", "bytedance/seedance-1-pro-fast")

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------
def _get_token():
    token = os.environ.get("REPLICATE_API_TOKEN")
    if not token:
        print("ERROR: Set REPLICATE_API_TOKEN environment variable.", file=sys.stderr)
        sys.exit(1)
    return token


def _headers(token=None):
    token = token or _get_token()
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Prefer": "wait",  # sync mode — wait up to 60s
    }


def _headers_async(token=None):
    """Headers without Prefer: wait — for long-running predictions."""
    token = token or _get_token()
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


# ---------------------------------------------------------------------------
# Core API helpers
# ---------------------------------------------------------------------------
def _post(url, payload, headers, timeout=120):
    data = json.dumps(payload).encode("utf-8")
    req = Request(url, data=data, headers=headers, method="POST")
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get(url, token=None, timeout=30):
    token = token or _get_token()
    req = Request(url, headers={"Authorization": f"Bearer {token}"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download_file(url, output_path, timeout=120):
    """Download a file from a URL to a local path."""
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    req = Request(url)
    with urlopen(req, timeout=timeout) as resp:
        with open(output_path, "wb") as f:
            while True:
                chunk = resp.read(8192)
                if not chunk:
                    break
                f.write(chunk)
    return output_path


# ---------------------------------------------------------------------------
# Polling for async predictions
# ---------------------------------------------------------------------------
def _poll_prediction(prediction_url, timeout=600, interval=10):
    """Poll a prediction until it reaches a terminal state."""
    elapsed = 0
    while elapsed < timeout:
        result = _get(prediction_url)
        status = result.get("status", "")
        if status == "succeeded":
            return result
        elif status in ("failed", "canceled"):
            return result
        print(f"    ⏳ Status: {status} ({elapsed}s elapsed)...")
        time.sleep(interval)
        elapsed += interval
    return {"status": "timeout", "error": f"Timed out after {timeout}s"}


# ---------------------------------------------------------------------------
# Image generation (google/nano-banana)
# ---------------------------------------------------------------------------
def generate_image(
    prompt,
    aspect_ratio="16:9",
    output_path=None,
    model=None,
    timeout=600,
    image_input=None,
    safety_filter_level="block_only_high",
):
    """
    Generate an image using Replicate's official model endpoint.

    Args:
        prompt: Text description of the image to generate
        aspect_ratio: e.g. "16:9", "9:16", "1:1", "3:4", etc.
        output_path: If provided, download the image to this path
        model: Override the default image model
        timeout: Max seconds to wait
        image_input: List of reference image URLs for style/character consistency
        safety_filter_level: "block_only_high" (most permissive), "block_medium_and_above", "block_low_and_above" (strictest)

    Returns:
        dict with keys: success, url, local_path (if downloaded), error
    """
    model = model or IMAGE_MODEL
    url = f"{API_BASE}/models/{model}/predictions"

    input_params = {
        "prompt": prompt,
        "aspect_ratio": aspect_ratio,
        "safety_filter_level": safety_filter_level,
    }

    if image_input:
        input_params["image_input"] = image_input

    payload = {"input": input_params}

    try:
        # Try sync mode first (up to 60s)
        result = _post(url, payload, _headers(), timeout=70)

        # If still processing, fall back to polling
        if result.get("status") not in ("succeeded",):
            get_url = result.get("urls", {}).get("get")
            if get_url:
                result = _poll_prediction(get_url, timeout=timeout)

        if result.get("status") == "succeeded":
            output = result.get("output")
            # nano-banana returns output as a URL string or list
            image_url = output if isinstance(output, str) else (output[0] if isinstance(output, list) else None)

            local_path = None
            if image_url and output_path:
                local_path = _download_file(image_url, output_path)

            return {
                "success": True,
                "url": image_url,
                "local_path": local_path,
                "error": None,
                "model": model,
                "prediction_id": result.get("id"),
            }
        else:
            return {
                "success": False,
                "url": None,
                "local_path": None,
                "error": result.get("error") or f"Status: {result.get('status')}",
                "model": model,
                "prediction_id": result.get("id"),
            }

    except HTTPError as e:
        return {
            "success": False,
            "url": None,
            "local_path": None,
            "error": _format_http_error(e),
            "model": model,
            "prediction_id": None,
        }
    except URLError as e:
        return {
            "success": False,
            "url": None,
            "local_path": None,
            "error": str(e),
            "model": model,
            "prediction_id": None,
        }


# ---------------------------------------------------------------------------
# Video generation (bytedance/seedance-1-pro-fast)
# ---------------------------------------------------------------------------
def generate_video(
    prompt,
    duration=5,
    aspect_ratio="16:9",
    image_url=None,
    seed=-1,
    output_path=None,
    model=None,
    timeout=600,
    generate_audio=False,
    negative_prompt="",
):
    """
    Generate a video using Replicate's official model endpoint.

    Supports multiple backends:
      - bytedance/seedance-1-pro-fast: uses "image" for I2V, no audio
      - kwaivgi/kling-v2.6: uses "start_image" for I2V, supports audio

    Args:
        prompt: Text description / motion direction
        duration: Video duration in seconds (5 or 10)
        aspect_ratio: e.g. "16:9", "9:16", "1:1"
        image_url: Optional reference image URL for image-to-video
        seed: Random seed (-1 for random)
        output_path: If provided, download the video to this path
        model: Override the default video model
        timeout: Max seconds to wait (video gen is slow, default 600s)
        generate_audio: Enable audio generation (Kling v2.6+)
        negative_prompt: Things to exclude from the video (Kling v2.6+)

    Returns:
        dict with keys: success, url, local_path, error, model, prediction_id
    """
    model = model or VIDEO_MODEL
    url = f"{API_BASE}/models/{model}/predictions"

    input_params = {
        "prompt": prompt,
        "duration": duration,
        "aspect_ratio": aspect_ratio,
    }

    if seed and seed != -1:
        input_params["seed"] = seed

    # Model-specific parameter names for image-to-video
    is_kling = "kling" in model.lower()

    if image_url:
        if is_kling:
            input_params["start_image"] = image_url
        else:
            input_params["image"] = image_url

    if is_kling:
        input_params["generate_audio"] = generate_audio
        if negative_prompt:
            input_params["negative_prompt"] = negative_prompt

    payload = {"input": input_params}

    try:
        # Use async mode — video generation takes minutes
        result = _post(url, payload, _headers_async(), timeout=30)

        # Poll until complete
        get_url = result.get("urls", {}).get("get")
        if get_url and result.get("status") not in ("succeeded", "failed", "canceled"):
            result = _poll_prediction(get_url, timeout=timeout, interval=15)

        if result.get("status") == "succeeded":
            output = result.get("output")
            video_url = output if isinstance(output, str) else (output[0] if isinstance(output, list) else None)

            local_path = None
            if video_url and output_path:
                local_path = _download_file(video_url, output_path)

            metrics = result.get("metrics", {})

            return {
                "success": True,
                "url": video_url,
                "local_path": local_path,
                "error": None,
                "model": model,
                "prediction_id": result.get("id"),
                "predict_time": metrics.get("predict_time"),
            }
        else:
            return {
                "success": False,
                "url": None,
                "local_path": None,
                "error": result.get("error") or f"Status: {result.get('status')}",
                "model": model,
                "prediction_id": result.get("id"),
            }

    except HTTPError as e:
        return {
            "success": False,
            "url": None,
            "local_path": None,
            "error": _format_http_error(e),
            "model": model,
            "prediction_id": None,
        }
    except URLError as e:
        return {
            "success": False,
            "url": None,
            "local_path": None,
            "error": str(e),
            "model": model,
            "prediction_id": None,
        }


# ---------------------------------------------------------------------------
# CLI for quick testing
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Replicate API Client — test image/video generation")
    sub = parser.add_subparsers(dest="command")

    # Image subcommand
    img = sub.add_parser("image", help="Generate an image")
    img.add_argument("--prompt", required=True)
    img.add_argument("--aspect-ratio", default="16:9")
    img.add_argument("--output", default=None, help="Download path")
    img.add_argument("--model", default=None)
    img.add_argument("--image-input", nargs="*", default=None, help="Reference image URLs")

    # Video subcommand
    vid = sub.add_parser("video", help="Generate a video")
    vid.add_argument("--prompt", required=True)
    vid.add_argument("--duration", type=int, default=5)
    vid.add_argument("--aspect-ratio", default="16:9")
    vid.add_argument("--image-url", default=None, help="Reference image for I2V")
    vid.add_argument("--seed", type=int, default=-1)
    vid.add_argument("--output", default=None, help="Download path")
    vid.add_argument("--model", default=None)
    vid.add_argument("--audio", action="store_true", help="Enable audio generation (Kling v2.6+)")
    vid.add_argument("--negative-prompt", default="", help="Negative prompt (Kling v2.6+)")

    args = parser.parse_args()

    if args.command == "image":
        print(f"Generating image with {IMAGE_MODEL}...")
        result = generate_image(
            prompt=args.prompt,
            aspect_ratio=args.aspect_ratio,
            output_path=args.output,
            model=args.model,
            image_input=args.image_input,
        )
        print(json.dumps(result, indent=2))

    elif args.command == "video":
        print(f"Generating video with {VIDEO_MODEL}...")
        result = generate_video(
            prompt=args.prompt,
            duration=args.duration,
            aspect_ratio=args.aspect_ratio,
            image_url=args.image_url,
            seed=args.seed,
            output_path=args.output,
            model=args.model,
            generate_audio=args.audio,
            negative_prompt=args.negative_prompt,
        )
        print(json.dumps(result, indent=2))

    else:
        parser.print_help()
