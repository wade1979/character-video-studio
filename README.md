# Character Video Studio (Local)

本项目是 `character-video-pipeline` 的本机 Web 入口。

## 已实现

- FastAPI + React（CDN 版）单机应用
- 两阶段流程：
  1. 生成角色档案 + 角色参考图
  2. 用户确认后，批量生成视频或 dry-run 元数据
- 省钱测试模式：
  - `enable_video_generation=false`（默认）
  - 不调用视频模型，仅生成 metadata、manifest、start frame 图片（无 token 时为占位 SVG）
- 任务管理增强：
  - 任务列表支持搜索、状态筛选、运行模式筛选、分页
  - 支持任务重试（智能阶段重试 / 强制从阶段1重跑）
- 画幅映射：
  - `1:1 -> 1:1`
  - `3:4 -> 9:16`
  - `4:3 -> 16:9`
- 全历史任务浏览与资产查看

## 目录

- `backend/app.py`: API、SQLite、任务队列、pipeline 编排
- `frontend/index.html` + `frontend/main.jsx`: Web UI
- `runtime-skill/character-video-pipeline`: 从原始 skill 复制的运行副本（可在这里改）
- `data/jobs/<job_id>/`: 每个任务的产物

## 启动

1. 可选：设置 Replicate token（不设置也可跑 dry-run）

```bash
export REPLICATE_API_TOKEN=你的token
```

2. 安装依赖（如你本机缺少）

```bash
cd /Users/huangwei/Documents/New\ project/character-video-studio/backend
pip3 install -r requirements.txt
```

3. 启动服务

```bash
cd /Users/huangwei/Documents/New\ project/character-video-studio/backend
./run.sh
```

4. 打开

- [http://127.0.0.1:8099](http://127.0.0.1:8099)

## 关键 API

- `POST /api/jobs`
- `GET /api/jobs`（支持 `status/run_mode/q/page/page_size`）
- `GET /api/jobs/{job_id}`
- `POST /api/jobs/{job_id}/approve-reference`
- `POST /api/jobs/{job_id}/retry`
- `GET /api/library`（支持 `status/run_mode/q/page/page_size`）
- `GET /api/assets/{job_id}/{asset_path}`
