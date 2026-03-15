# Character Video Studio (Local)

本项目是 `character-video-pipeline` 的本机 Web 入口，支持任务化生成角色视频素材（含调试元数据）。

## 功能概览

- FastAPI + React（CDN）单机应用
- 两阶段流程：
  1. 阶段1：角色档案 + 参考图
  2. 阶段2：批量生成片段（或 dry-run）
- 模式：
  - `dry_run`：不调用视频模型，生成 metadata/帧图/manifest
  - `full_run`：调用模型生成真实视频
- 任务管理：
  - 搜索、筛选、分页
  - 智能重试 / 从阶段1重跑
- 调试能力：
  - 每片段 `start/end frame` + `meta json`
  - 任务日志包含脚本 stdout/stderr（含模型调用错误）
- OpenRouter 智能补全：
  - 基于简述推断角色字段（只补缺失字段）

## 目录结构

- `backend/app.py`：API、SQLite、队列、流程编排
- `frontend/index.html` + `frontend/main.jsx`：网页 UI
- `runtime-skill/character-video-pipeline`：运行时 skill 副本（已对接 v2）
- `data/jobs/<job_id>/`：任务输出（profile、manifest、clips、meta、帧图）
- `scripts/start.sh` / `scripts/stop.sh`：项目启动停止脚本

## 环境要求

- Python 3.10+
- 推荐使用虚拟环境
- `ffmpeg` / `ffprobe`（用于抽帧）

## 安装

```bash
cd /Users/huangwei/projects/character-video-studio
python3 -m venv .venv
source .venv/bin/activate
pip install -r backend/requirements.txt
```

## 启动与停止

启动：
```bash
bash /Users/huangwei/projects/character-video-studio/scripts/start.sh
```

停止：
```bash
bash /Users/huangwei/projects/character-video-studio/scripts/stop.sh
```

访问：
- [http://127.0.0.1:8099](http://127.0.0.1:8099)

日志文件：
- `/Users/huangwei/projects/character-video-studio/.run/server.log`

## Token 配置（网页内）

在页面顶部可配置两个 key（仅服务进程内存保存，停服自动清空）：

- `REPLICATE_API_TOKEN`
  - 用于图片/视频生成
  - 未配置时只能稳定跑 dry-run
- `OPENROUTER_API_KEY`
  - 用于“智能补全（infer from brief description）”

## 常用流程

### A. 普通 full run

1. 保存 `REPLICATE_API_TOKEN`
2. 填角色信息 + 场景 + 画幅
3. 勾选“生成真实视频”
4. （可选）勾选“生成音频”
5. 创建任务 -> 参考图确认 -> 等待阶段2完成

### B. 智能补全后生成

1. 保存 `OPENROUTER_API_KEY`
2. 在“角色简述（用于智能补全）”输入一句话
3. 点击“智能补全（OpenRouter）”
4. 检查补全结果后再创建任务

### C. 省钱调试（dry-run）

- 不勾选“生成真实视频”
- 会产出结构化 meta 与帧图，便于流程调试

## 关键 API

- `GET /api/health`
- `GET /api/settings`
- `POST /api/settings/replicate-token`
- `POST /api/settings/openrouter-key`
- `POST /api/infer-character`
- `POST /api/jobs`
- `GET /api/jobs`（支持 `status/run_mode/q/page/page_size`）
- `GET /api/jobs/{job_id}`
- `POST /api/jobs/{job_id}/approve-reference`
- `POST /api/jobs/{job_id}/retry`
- `GET /api/library`（支持 `status/run_mode/q/page/page_size`）
- `GET /api/assets/{job_id}/{asset_path}`

## 输出文件说明

任务输出目录：
- `/Users/huangwei/projects/character-video-studio/data/jobs/<job_id>/`

常见文件：
- `character_profile.json`
- `character_reference.png`（或 `.svg`）
- `manifest.json`
- `clips/<clip_id>.mp4`（full run）
- `clips/<clip_id>_meta.json`
- `clips/<clip_id>_start_frame.jpg`
- `clips/<clip_id>_end_frame.jpg`

## 常见问题

1. 重试后仍显示旧视频/旧图
- 原因：浏览器缓存
- 处理：强刷（`Cmd+Shift+R`）
- 说明：前端已加 `?v=` 防缓存参数

2. full run 很快完成但无视频
- 查看 `*_meta.json` 的 `error`
- 查看任务“执行日志”中的 `generate_video | stderr/stdout`

3. OpenRouter 智能补全无结果
- 检查是否已保存 `OPENROUTER_API_KEY`
- 检查简述是否过短或字段已基本填满

## GitHub

仓库：
- `git@github.com:wade1979/character-video-studio.git`
