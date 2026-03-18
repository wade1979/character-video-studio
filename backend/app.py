#!/usr/bin/env python3
import json
import os
import queue
import sqlite3
import subprocess
import sys
import threading
import uuid
import shutil
import re
import socket
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parents[1]
FRONTEND_DIR = BASE_DIR / "frontend"
DATA_DIR = BASE_DIR / "data"
JOBS_DIR = DATA_DIR / "jobs"
DB_PATH = DATA_DIR / "app.db"
SKILL_DIR = BASE_DIR / "runtime-skill" / "character-video-pipeline"
SCRIPTS_DIR = SKILL_DIR / "scripts"

JOBS_DIR.mkdir(parents=True, exist_ok=True)
DATA_DIR.mkdir(parents=True, exist_ok=True)

ASPECT_RATIO_MAP = {
    "1:1": "1:1",
    "3:4": "9:16",
    "4:3": "16:9",
}

PRESET_SCENES = [
    "late_night_office",
    "outdoor_grassland",
    "bedroom",
    "cafe",
    "rooftop",
    "rain_window",
]


class CreateJobRequest(BaseModel):
    name: str = Field(min_length=1)
    ethnicity: str = Field(default="Unknown")
    appearance: str = Field(min_length=1)
    clothing: str = Field(default="Casual modern outfit")
    personality: str = Field(default="Friendly and curious")
    interaction_style: str = Field(default="Natural, candid")
    relationship: str = Field(default="Acquaintance")
    art_style: str = Field(default="Photorealistic")
    preset_scene_ids: List[str] = Field(default_factory=list)
    custom_scene_texts: List[str] = Field(default_factory=list)
    requested_aspect_ratio: str = Field(default="1:1")
    clips_per_scene: int = Field(default=3, ge=1, le=10)
    duration: str = Field(default="5-10")
    enable_video_generation: bool = Field(default=False)
    enable_audio: bool = Field(default=False)


class ApproveRequest(BaseModel):
    approved: bool = True


class RetryRequest(BaseModel):
    force_stage1: bool = False


class ReplicateTokenRequest(BaseModel):
    token: str = Field(min_length=1)


class OpenRouterKeyRequest(BaseModel):
    key: str = Field(min_length=1)


class InferCharacterRequest(BaseModel):
    brief_description: str = Field(min_length=1)
    current_form: Dict[str, Any] = Field(default_factory=dict)


app = FastAPI(title="Character Video Studio API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

work_queue: "queue.Queue[str]" = queue.Queue()
runtime_secrets: Dict[str, Optional[str]] = {
    "replicate_api_token": None,
    "openrouter_api_key": None,
}
runtime_lock = threading.Lock()

OPENROUTER_API_BASE = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODEL = "qwen/qwen3.5-35b-a3b"
INFER_ALLOWED_ART_STYLES = {"Photorealistic", "Anime semi-realistic", "Cinematic"}
INFER_EXECUTOR = ThreadPoolExecutor(max_workers=4)
INFER_HARD_TIMEOUT_SECONDS = 55
INFER_OPENROUTER_TIMEOUT_SECONDS = 45
INFER_MAX_TOKENS = 280


def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db() -> None:
    conn = db()
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            stage TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            requested_aspect_ratio TEXT NOT NULL,
            effective_aspect_ratio TEXT NOT NULL,
            enable_video_generation INTEGER NOT NULL,
            output_dir TEXT NOT NULL,
            error TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS job_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL,
            level TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()
    conn.close()


def add_event(job_id: str, level: str, message: str) -> None:
    conn = db()
    conn.execute(
        "INSERT INTO job_events(job_id, level, message, created_at) VALUES(?,?,?,?)",
        (job_id, level, message, now_iso()),
    )
    conn.commit()
    conn.close()


def update_job(job_id: str, **fields: Any) -> None:
    if not fields:
        return
    fields["updated_at"] = now_iso()
    keys = ", ".join([f"{k}=?" for k in fields.keys()])
    vals = list(fields.values()) + [job_id]
    conn = db()
    conn.execute(f"UPDATE jobs SET {keys} WHERE id=?", vals)
    conn.commit()
    conn.close()


def get_job_row(job_id: str):
    conn = db()
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    conn.close()
    return row


def build_job_filters(status: Optional[str], run_mode: Optional[str], q: Optional[str]) -> Tuple[str, List[Any]]:
    where: List[str] = []
    params: List[Any] = []

    if status:
        where.append("status = ?")
        params.append(status)

    if run_mode:
        if run_mode == "dry_run":
            where.append("enable_video_generation = 0")
        elif run_mode == "full_run":
            where.append("enable_video_generation = 1")
        else:
            raise HTTPException(400, "run_mode must be dry_run or full_run")

    if q:
        where.append("LOWER(payload_json) LIKE ?")
        params.append(f"%{q.lower()}%")

    return (" AND ".join(where), params)


def query_jobs(where_sql: str, params: List[Any], page: int, page_size: int):
    offset = (page - 1) * page_size
    conn = db()

    if where_sql:
        total = conn.execute(f"SELECT COUNT(1) FROM jobs WHERE {where_sql}", params).fetchone()[0]
        rows = conn.execute(
            f"SELECT * FROM jobs WHERE {where_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?",
            [*params, page_size, offset],
        ).fetchall()
    else:
        total = conn.execute("SELECT COUNT(1) FROM jobs").fetchone()[0]
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ? OFFSET ?",
            (page_size, offset),
        ).fetchall()

    conn.close()
    return rows, int(total)


def list_events(job_id: str):
    conn = db()
    rows = conn.execute(
        "SELECT level, message, created_at FROM job_events WHERE job_id=? ORDER BY id ASC",
        (job_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def run_cmd(cmd: List[str], cwd: Path, env: Dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True)


def append_process_logs(job_id: str, phase: str, proc: subprocess.CompletedProcess, tail_lines: int = 60) -> None:
    """Append subprocess logs to job events for troubleshooting."""
    stdout_lines = (proc.stdout or "").splitlines()
    stderr_lines = (proc.stderr or "").splitlines()
    for line in stdout_lines[-tail_lines:]:
        text = line.strip()
        if text:
            add_event(job_id, "debug", f"{phase} | stdout | {text[:1000]}")
    for line in stderr_lines[-tail_lines:]:
        text = line.strip()
        if text:
            add_event(job_id, "debug", f"{phase} | stderr | {text[:1000]}")


def get_runtime_token() -> Optional[str]:
    with runtime_lock:
        return runtime_secrets.get("replicate_api_token")


def set_runtime_token(token: str) -> None:
    with runtime_lock:
        runtime_secrets["replicate_api_token"] = token.strip()


def clear_runtime_token() -> None:
    with runtime_lock:
        runtime_secrets["replicate_api_token"] = None


def get_openrouter_key() -> Optional[str]:
    with runtime_lock:
        return runtime_secrets.get("openrouter_api_key")


def set_openrouter_key(key: str) -> None:
    with runtime_lock:
        runtime_secrets["openrouter_api_key"] = key.strip()


def clear_openrouter_key() -> None:
    with runtime_lock:
        runtime_secrets["openrouter_api_key"] = None


def clear_runtime_secrets() -> None:
    clear_runtime_token()
    clear_openrouter_key()


def get_runtime_env() -> Dict[str, str]:
    env = os.environ.copy()
    token = get_runtime_token()
    if token:
        env["REPLICATE_API_TOKEN"] = token
    else:
        env.pop("REPLICATE_API_TOKEN", None)
    return env


def create_placeholder_svg(path: Path, title: str, subtitle: str) -> None:
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024">
    <rect width="100%" height="100%" fill="#f8f3ea"/>
    <rect x="40" y="40" width="944" height="944" fill="#efe4d1" stroke="#a68256" stroke-width="3"/>
    <text x="70" y="120" font-size="42" fill="#4f3b22" font-family="Georgia">{title}</text>
    <text x="70" y="180" font-size="26" fill="#6b5336" font-family="Georgia">{subtitle}</text>
    </svg>'''
    path.write_text(svg, encoding="utf-8")


def _normalize_text(value: Any, min_len: int = 2, max_len: int = 180) -> Optional[str]:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    if len(text) < min_len:
        return None
    if len(text) > max_len:
        text = text[:max_len].rstrip()
    return text


def _merge_infer_fields(current_form: Dict[str, Any], inferred: Dict[str, Any]) -> Dict[str, Any]:
    """
    Keep inference constrained to form goal:
      - only fill missing fields
      - respect user-provided values
      - bound candidate text lengths
    """
    out: Dict[str, Any] = {}
    target_fields = [
        "ethnicity",
        "appearance",
        "personality",
        "clothing",
        "interaction_style",
        "relationship",
        "art_style",
    ]

    for key in target_fields:
        existing = _normalize_text(current_form.get(key, ""), min_len=1, max_len=500)
        if existing:
            continue
        candidate = _normalize_text(inferred.get(key), min_len=2, max_len=180)
        if not candidate:
            continue
        if key == "art_style" and candidate not in INFER_ALLOWED_ART_STYLES:
            continue
        out[key] = candidate
    return out


def infer_character_with_openrouter(brief_description: str, current_form: Dict[str, Any]) -> Dict[str, Any]:
    api_key = get_openrouter_key()
    if not api_key:
        raise HTTPException(400, "OpenRouter API key is not configured in web settings")

    prompt = (
        "You are a constrained character-directing assistant for short-form character videos. "
        "Infer only missing fields from the brief description for better on-camera expressiveness. "
        "Do NOT overwrite provided values. Do NOT invent unrelated backstory. "
        "Keep output concise and production-usable.\n\n"
        "Required output JSON schema:\n"
        "{\n"
        '  "ethnicity": string|null,\n'
        '  "appearance": string|null,\n'
        '  "personality": string|null,\n'
        '  "clothing": string|null,\n'
        '  "interaction_style": string|null,\n'
        '  "relationship": string|null,\n'
        '  "art_style": "Photorealistic"|"Anime semi-realistic"|"Cinematic"|null,\n'
        '  "confidence": {\n'
        '    "ethnicity": number, "appearance": number, "personality": number,\n'
        '    "clothing": number, "interaction_style": number, "relationship": number, "art_style": number\n'
        "  },\n"
        '  "notes": string\n'
        "}\n\n"
        f"brief_description: {brief_description}\n"
        f"current_form: {json.dumps(current_form, ensure_ascii=False)}\n"
    )

    payload = {
        "model": OPENROUTER_MODEL,
        "temperature": 0.2,
        "max_tokens": INFER_MAX_TOKENS,
        "stream": False,
        "messages": [{"role": "user", "content": prompt}],
        "response_format": {"type": "json_object"},
    }
    req = Request(
        OPENROUTER_API_BASE,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://127.0.0.1:8099",
            "X-Title": "Character Video Studio Local",
        },
        method="POST",
    )
    print(
        f"[infer] openrouter-request model={OPENROUTER_MODEL} timeout={INFER_OPENROUTER_TIMEOUT_SECONDS}s",
        flush=True,
    )
    try:
        with urlopen(req, timeout=INFER_OPENROUTER_TIMEOUT_SECONDS) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except socket.timeout:
        raise HTTPException(504, f"OpenRouter request timeout after {INFER_OPENROUTER_TIMEOUT_SECONDS}s")
    except HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", errors="replace")
        except Exception:
            body = ""
        raise HTTPException(502, f"OpenRouter HTTP {e.code}: {body[:800]}")
    except URLError as e:
        raise HTTPException(502, f"OpenRouter network error: {e}")
    print("[infer] openrouter-response received", flush=True)

    try:
        content = raw["choices"][0]["message"]["content"]
        model_json = json.loads(content) if isinstance(content, str) else content
    except Exception as exc:
        raise HTTPException(502, f"OpenRouter response parse error: {exc}")

    merged = _merge_infer_fields(current_form=current_form, inferred=model_json or {})
    confidence = model_json.get("confidence", {}) if isinstance(model_json, dict) else {}
    notes = _normalize_text((model_json or {}).get("notes"), min_len=0, max_len=260) if isinstance(model_json, dict) else ""
    return {
        "inferred_fields": merged,
        "raw": model_json,
        "confidence": confidence if isinstance(confidence, dict) else {},
        "notes": notes or "",
    }


def safe_scene_list(payload: Dict[str, Any], work_dir: Path) -> str:
    scene_ids = [s for s in payload.get("preset_scene_ids", []) if s in PRESET_SCENES]
    custom_texts = [s.strip() for s in payload.get("custom_scene_texts", []) if s and s.strip()]
    if custom_texts:
        custom_scenes = []
        for idx, text in enumerate(custom_texts, start=1):
            custom_scenes.append(
                {
                    "scene_id": f"custom_scene_{idx}",
                    "scene_name": f"Custom Scene {idx}",
                    "description": text,
                    "mood": "Neutral",
                    "time_of_day": "Day",
                    "camera_angle": "Medium shot, eye level",
                }
            )
        custom_path = work_dir / "custom_scenes.json"
        custom_path.write_text(json.dumps(custom_scenes, ensure_ascii=False, indent=2), encoding="utf-8")
        scene_ids.append(str(custom_path))
    if not scene_ids:
        scene_ids = ["bedroom"]
    return ",".join(scene_ids)


def build_reference_prompt(p: Dict[str, Any]) -> str:
    return (
        f"Photorealistic character reference sheet for {p['name']}: {p['ethnicity']} {p['appearance']}, "
        f"wearing {p['clothing']}. Art style: {p['art_style']}. "
        f"Show front view, 3/4 view, and side profile on clean white background. "
        f"Consistent proportions, studio lighting, high detail. Expression: {p['personality']}."
    )


def enrich_dry_run_outputs(output_dir: Path, env: Dict[str, str]) -> None:
    sys.path.insert(0, str(SCRIPTS_DIR))
    try:
        from replicate_client import generate_image  # type: ignore
    except Exception:
        generate_image = None

    meta_paths = sorted((output_dir / "clips").glob("*_meta.json"))
    total = len(meta_paths)
    previous_end: Optional[Path] = None

    for idx, meta_path in enumerate(meta_paths):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        clip_id = meta.get("clip_id", meta_path.stem.replace("_meta", ""))
        start_path = output_dir / "clips" / f"{clip_id}_start_frame.jpg"
        end_path = output_dir / "clips" / f"{clip_id}_end_frame.jpg"

        first_frame_desc = meta.get("first_frame_description", f"Character frame for {clip_id}")
        generated = False
        # Keep continuity: next clip starts from previous clip end frame when available.
        if previous_end and previous_end.exists() and not start_path.exists():
            shutil.copyfile(previous_end, start_path)
            generated = True

        if (not start_path.exists()) and generate_image and env.get("REPLICATE_API_TOKEN"):
            result = generate_image(
                prompt=f"Cinematic still frame, {first_frame_desc}",
                aspect_ratio=meta.get("aspect_ratio", "1:1"),
                output_path=str(start_path),
                timeout=300,
            )
            generated = bool(result.get("success"))

        if not generated and not start_path.exists():
            start_svg = output_dir / "clips" / f"{clip_id}_start_frame.svg"
            create_placeholder_svg(start_svg, clip_id, first_frame_desc[:80])
            meta["start_frame_image"] = str(start_svg)
        else:
            meta["start_frame_image"] = str(start_path)

        # Dry-run has no real video end frame; mirror from start frame to keep schema complete.
        if start_path.exists() and not end_path.exists():
            shutil.copyfile(start_path, end_path)
        if end_path.exists():
            meta["end_frame_image"] = str(end_path)
            previous_end = end_path
        elif meta.get("start_frame_image", "").endswith(".svg"):
            meta["end_frame_image"] = meta["start_frame_image"]
            previous_end = None

        if idx == 0:
            meta["stage"] = "start"
        elif idx == total - 1:
            meta["stage"] = "finish"
        else:
            meta["stage"] = "middle"

        meta["generation_mode"] = "dry_run"
        meta["video_generated"] = False
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    manifest_path = output_dir / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["generation_mode"] = "dry_run"
        manifest["video_generated"] = False
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def process_stage1(job_id: str, payload: Dict[str, Any], output_dir: Path) -> None:
    env = get_runtime_env()
    effective_aspect_ratio = ASPECT_RATIO_MAP[payload["requested_aspect_ratio"]]

    update_job(job_id, stage="building_profile")
    add_event(job_id, "info", "Building character profile")
    scenes = safe_scene_list(payload, output_dir)
    profile_path = output_dir / "character_profile.json"

    cmd = [
        sys.executable,
        str(SCRIPTS_DIR / "build_profile.py"),
        "--name", payload["name"],
        "--ethnicity", payload["ethnicity"],
        "--appearance", payload["appearance"],
        "--personality", payload["personality"],
        "--clothing", payload["clothing"],
        "--art-style", payload["art_style"],
        "--interaction-style", payload["interaction_style"],
        "--relationship", payload["relationship"],
        "--scenes", scenes,
        "--output", str(profile_path),
    ]
    r = run_cmd(cmd, SKILL_DIR, env)
    append_process_logs(job_id, "build_profile", r)
    if r.returncode != 0:
        raise RuntimeError(r.stderr or r.stdout or "build_profile.py failed")

    update_job(job_id, stage="generating_reference_image")
    add_event(job_id, "info", "Generating reference image (usually 10-120s, please wait)")
    ref_out = output_dir / "character_reference.png"
    ref_prompt = build_reference_prompt(payload)
    ref_cmd = [
        sys.executable,
        str(SCRIPTS_DIR / "replicate_client.py"),
        "image",
        "--prompt", ref_prompt,
        "--aspect-ratio", "1:1",
        "--output", str(ref_out),
    ]
    r2 = run_cmd(ref_cmd, SKILL_DIR, env)
    append_process_logs(job_id, "reference_image", r2)

    profile = json.loads(profile_path.read_text(encoding="utf-8"))
    if r2.returncode != 0 or not ref_out.exists():
        fallback = output_dir / "character_reference.svg"
        create_placeholder_svg(fallback, payload["name"], "Reference placeholder (no token or generation error)")
        profile["reference_image_url"] = str(fallback)
        add_event(job_id, "warn", "Reference image fallback used")
    else:
        profile["reference_image_url"] = str(ref_out)

    profile_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
    update_job(
        job_id,
        status="waiting_approval",
        stage="stage1_done",
        effective_aspect_ratio=effective_aspect_ratio,
        error=None,
    )
    add_event(job_id, "info", "Stage 1 completed. Waiting for approval")


def process_stage2(job_id: str, payload: Dict[str, Any], output_dir: Path, enable_video_generation: bool) -> None:
    env = get_runtime_env()
    effective_aspect_ratio = ASPECT_RATIO_MAP[payload["requested_aspect_ratio"]]
    update_job(job_id, stage="generating_video")
    add_event(job_id, "info", "Stage 2 started")
    add_event(job_id, "info", "Generating video clips (each clip may take 1-5 minutes)")

    cmd = [
        sys.executable,
        str(SCRIPTS_DIR / "generate_video.py"),
        "--profile", str(output_dir / "character_profile.json"),
        "--all-scenes",
        "--clips", str(payload["clips_per_scene"]),
        "--duration", payload["duration"],
        "--aspect-ratio", effective_aspect_ratio,
        "--output-dir", str(output_dir / "clips"),
    ]
    if not enable_video_generation:
        cmd.append("--metadata-only")
    elif payload.get("enable_audio"):
        cmd.append("--audio")

    r = run_cmd(cmd, SKILL_DIR, env)
    append_process_logs(job_id, "generate_video", r)
    if r.returncode != 0:
        raise RuntimeError(r.stderr or r.stdout or "generate_video.py failed")

    if not enable_video_generation:
        add_event(job_id, "info", "Dry run mode: enriching metadata with start frame images")
        enrich_dry_run_outputs(output_dir, env)

    manifest_path = output_dir / "manifest.json"
    if manifest_path.exists():
        m = json.loads(manifest_path.read_text(encoding="utf-8"))
        m["requested_aspect_ratio"] = payload["requested_aspect_ratio"]
        m["effective_aspect_ratio"] = effective_aspect_ratio
        m["generation_mode"] = "full_run" if enable_video_generation else "dry_run"
        m["video_generated"] = bool(enable_video_generation)
        manifest_path.write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")

    update_job(job_id, status="completed", stage="done", error=None)
    add_event(job_id, "info", "Job completed")


def worker_loop() -> None:
    while True:
        job_id = work_queue.get()
        row = get_job_row(job_id)
        if not row:
            work_queue.task_done()
            continue
        try:
            payload = json.loads(row["payload_json"])
            output_dir = Path(row["output_dir"])
            output_dir.mkdir(parents=True, exist_ok=True)

            if row["stage"] == "queued_stage1":
                update_job(job_id, status="running", stage="stage1_running", error=None)
                process_stage1(job_id, payload, output_dir)
            elif row["stage"] == "queued_stage2":
                update_job(job_id, status="running", stage="stage2_running", error=None)
                process_stage2(job_id, payload, output_dir, bool(row["enable_video_generation"]))
        except Exception as exc:
            update_job(job_id, status="failed", stage="error", error=str(exc))
            add_event(job_id, "error", str(exc))
        finally:
            work_queue.task_done()


def row_to_job(row) -> Dict[str, Any]:
    payload = json.loads(row["payload_json"])
    return {
        "id": row["id"],
        "status": row["status"],
        "stage": row["stage"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "error": row["error"],
        "requested_aspect_ratio": row["requested_aspect_ratio"],
        "effective_aspect_ratio": row["effective_aspect_ratio"],
        "enable_video_generation": bool(row["enable_video_generation"]),
        "run_mode": "full_run" if row["enable_video_generation"] else "dry_run",
        "payload": payload,
        "output_dir": row["output_dir"],
    }


def load_job_assets(job_dir: Path, include_meta: bool = False) -> Dict[str, Any]:
    result: Dict[str, Any] = {"profile": None, "reference": None, "manifest": None, "clips": []}
    p = job_dir / "character_profile.json"
    if p.exists():
        result["profile"] = str(p)
    for ref_name in ["character_reference.png", "character_reference.jpg", "character_reference.svg"]:
        rp = job_dir / ref_name
        if rp.exists():
            result["reference"] = str(rp)
            break
    mp = job_dir / "manifest.json"
    if mp.exists():
        result["manifest"] = str(mp)

    clips_dir = job_dir / "clips"
    if clips_dir.exists():
        for meta in sorted(clips_dir.glob("*_meta.json")):
            data = json.loads(meta.read_text(encoding="utf-8"))
            item = {
                "clip_id": data.get("clip_id"),
                "video": data.get("video_local_path"),
                "meta": str(meta),
                "start_frame_image": data.get("start_frame_image"),
                "end_frame_image": data.get("end_frame_image"),
                "scene_name": data.get("scene_name"),
                "generation_success": data.get("generation_success"),
                "video_generated": data.get("video_generated", data.get("generation_success")),
            }
            if include_meta:
                item["meta_json"] = data
            result["clips"].append(item)
    return result


def can_retry(row) -> bool:
    return row["status"] in ("failed", "completed", "waiting_approval")


def guess_retry_stage(row, force_stage1: bool) -> str:
    if force_stage1:
        return "queued_stage1"
    if row["status"] == "waiting_approval":
        return "queued_stage2"
    out_dir = Path(row["output_dir"])
    if (out_dir / "character_profile.json").exists():
        return "queued_stage2"
    return "queued_stage1"


@app.on_event("startup")
def startup() -> None:
    init_db()
    t = threading.Thread(target=worker_loop, daemon=True)
    t.start()


@app.on_event("shutdown")
def shutdown() -> None:
    # Keep token only for process lifetime; clear on service stop.
    clear_runtime_secrets()


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "time": now_iso(),
        "replicate_token_configured": bool(get_runtime_token()),
        "openrouter_key_configured": bool(get_openrouter_key()),
    }


@app.get("/api/settings")
def get_settings() -> Dict[str, Any]:
    return {
        "replicate_token_configured": bool(get_runtime_token()),
        "openrouter_key_configured": bool(get_openrouter_key()),
    }


@app.post("/api/settings/replicate-token")
def set_replicate_token(body: ReplicateTokenRequest) -> Dict[str, Any]:
    set_runtime_token(body.token)
    return {"ok": True, "replicate_token_configured": True}


@app.post("/api/settings/openrouter-key")
def set_openrouter_api_key(body: OpenRouterKeyRequest) -> Dict[str, Any]:
    set_openrouter_key(body.key)
    return {"ok": True, "openrouter_key_configured": True}


@app.post("/api/infer-character")
def infer_character(body: InferCharacterRequest) -> Dict[str, Any]:
    started = datetime.now(timezone.utc)
    print(f"[infer] start brief_len={len(body.brief_description)} key_configured={bool(get_openrouter_key())}", flush=True)
    try:
        future = INFER_EXECUTOR.submit(
            infer_character_with_openrouter,
            brief_description=body.brief_description,
            current_form=body.current_form,
        )
        result = future.result(timeout=INFER_HARD_TIMEOUT_SECONDS)
    except FuturesTimeout:
        elapsed = (datetime.now(timezone.utc) - started).total_seconds()
        print(f"[infer] failed elapsed={elapsed:.2f}s err=hard-timeout", flush=True)
        raise HTTPException(504, f"OpenRouter hard timeout after {INFER_HARD_TIMEOUT_SECONDS}s")
    except Exception as exc:
        elapsed = (datetime.now(timezone.utc) - started).total_seconds()
        print(f"[infer] failed elapsed={elapsed:.2f}s err={exc}", flush=True)
        raise
    elapsed = (datetime.now(timezone.utc) - started).total_seconds()
    print(f"[infer] success elapsed={elapsed:.2f}s inferred={list((result.get('inferred_fields') or {}).keys())}", flush=True)
    return {"ok": True, **result}


@app.post("/api/jobs")
def create_job(body: CreateJobRequest):
    if body.requested_aspect_ratio not in ASPECT_RATIO_MAP:
        raise HTTPException(400, "requested_aspect_ratio must be one of 1:1, 3:4, 4:3")
    if body.enable_video_generation and not get_runtime_token():
        raise HTTPException(400, "REPLICATE_API_TOKEN is not configured in web settings")

    job_id = uuid.uuid4().hex[:12]
    output_dir = JOBS_DIR / job_id
    output_dir.mkdir(parents=True, exist_ok=True)

    payload = body.model_dump()
    conn = db()
    conn.execute(
        """
        INSERT INTO jobs(id, status, stage, payload_json, requested_aspect_ratio,
            effective_aspect_ratio, enable_video_generation, output_dir, error, created_at, updated_at)
        VALUES(?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            job_id,
            "queued",
            "queued_stage1",
            json.dumps(payload, ensure_ascii=False),
            body.requested_aspect_ratio,
            ASPECT_RATIO_MAP[body.requested_aspect_ratio],
            1 if body.enable_video_generation else 0,
            str(output_dir),
            None,
            now_iso(),
            now_iso(),
        ),
    )
    conn.commit()
    conn.close()

    add_event(job_id, "info", "Job created")
    work_queue.put(job_id)
    row = get_job_row(job_id)
    return row_to_job(row)


@app.get("/api/jobs")
def list_jobs(
    status: Optional[str] = Query(default=None),
    run_mode: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    where_sql, params = build_job_filters(status, run_mode, q)
    rows, total = query_jobs(where_sql, params, page, page_size)
    return {
        "items": [row_to_job(r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": page * page_size < total,
    }


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    row = get_job_row(job_id)
    if not row:
        raise HTTPException(404, "job not found")
    job = row_to_job(row)
    job["events"] = list_events(job_id)
    job["assets"] = load_job_assets(Path(row["output_dir"]), include_meta=True)
    return job


@app.post("/api/jobs/{job_id}/approve-reference")
def approve_reference(job_id: str, body: ApproveRequest):
    row = get_job_row(job_id)
    if not row:
        raise HTTPException(404, "job not found")
    if row["status"] != "waiting_approval":
        raise HTTPException(400, f"job status is {row['status']}, cannot approve now")

    if not body.approved:
        update_job(job_id, status="failed", stage="cancelled", error="Reference rejected by user")
        add_event(job_id, "warn", "Reference rejected")
        return {"ok": True, "status": "cancelled"}

    update_job(job_id, status="queued", stage="queued_stage2", error=None)
    add_event(job_id, "info", "Reference approved. Queued stage 2")
    work_queue.put(job_id)
    return {"ok": True}


@app.post("/api/jobs/{job_id}/retry")
def retry_job(job_id: str, body: RetryRequest):
    row = get_job_row(job_id)
    if not row:
        raise HTTPException(404, "job not found")
    if row["status"] in ("queued", "running"):
        raise HTTPException(400, f"job status is {row['status']}, cannot retry now")
    if not can_retry(row):
        raise HTTPException(400, f"job status is {row['status']}, retry not supported")

    next_stage = guess_retry_stage(row, body.force_stage1)
    update_job(job_id, status="queued", stage=next_stage, error=None)
    add_event(job_id, "info", f"Retry queued: {next_stage}")
    work_queue.put(job_id)
    return {"ok": True, "queued_stage": next_stage}


@app.get("/api/library")
def library(
    status: Optional[str] = Query(default=None),
    run_mode: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
):
    where_sql, params = build_job_filters(status, run_mode, q)
    rows, total = query_jobs(where_sql, params, page, page_size)

    out = []
    for row in rows:
        job = row_to_job(row)
        assets = load_job_assets(Path(row["output_dir"]))
        clips = assets.get("clips", [])
        job["assets"] = assets
        job["clip_count"] = len(clips)
        job["generated_video_count"] = sum(1 for c in clips if c.get("video_generated"))
        out.append(job)

    return {
        "items": out,
        "total": total,
        "page": page,
        "page_size": page_size,
        "has_more": page * page_size < total,
    }


@app.get("/api/assets/{job_id}/{asset_path:path}")
def get_asset(job_id: str, asset_path: str):
    row = get_job_row(job_id)
    if not row:
        raise HTTPException(404, "job not found")
    root = Path(row["output_dir"]).resolve()
    target = (root / asset_path).resolve()
    if root not in target.parents and target != root:
        raise HTTPException(400, "invalid asset path")
    if not target.exists() or not target.is_file():
        raise HTTPException(404, "asset not found")
    return FileResponse(str(target))


app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
