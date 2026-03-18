const { useEffect, useState } = React;

function toQuery(params) {
  const s = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && String(v) !== "") s.set(k, String(v));
  });
  return s.toString();
}

async function fetchWithTimeout(url, options = {}, timeoutMs = 45000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, { ...options, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

const api = {
  async createJob(payload) {
    const r = await fetch("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },
  async listJobs(params = {}) {
    const q = toQuery(params);
    const r = await fetch(`/api/jobs${q ? `?${q}` : ""}`);
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },
  async listLibrary(params = {}) {
    const q = toQuery(params);
    const r = await fetch(`/api/library${q ? `?${q}` : ""}`);
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },
  async getJob(id) {
    const r = await fetch(`/api/jobs/${id}`);
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },
  async approve(id) {
    const r = await fetch(`/api/jobs/${id}/approve-reference`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ approved: true }),
    });
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },
  async retry(id, forceStage1 = false) {
    const r = await fetch(`/api/jobs/${id}/retry`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ force_stage1: forceStage1 }),
    });
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },
  async getSettings() {
    const r = await fetch("/api/settings");
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },
  async setReplicateToken(token) {
    const r = await fetch("/api/settings/replicate-token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token }),
    });
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },
  async setOpenRouterKey(key) {
    const r = await fetch("/api/settings/openrouter-key", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ key }),
    });
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },
  async inferCharacter(briefDescription, currentForm) {
    let r;
    try {
      r = await fetchWithTimeout("/api/infer-character", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          brief_description: briefDescription,
          current_form: currentForm,
        }),
      }, 65000);
    } catch (err) {
      if (err && err.name === "AbortError") {
        throw new Error("智能补全请求超时（65秒）。请检查 OpenRouter key、网络，或稍后重试。");
      }
      throw err;
    }
    if (!r.ok) throw new Error(await r.text());
    return r.json();
  },
};

const defaultForm = {
  name: "",
  ethnicity: "",
  appearance: "",
  clothing: "Casual modern outfit",
  personality: "Friendly and curious",
  interaction_style: "Natural, candid",
  relationship: "Acquaintance",
  art_style: "Photorealistic",
  preset_scene_ids: ["bedroom"],
  custom_scene_texts: [],
  requested_aspect_ratio: "1:1",
  clips_per_scene: 3,
  duration: "5-10",
  enable_video_generation: false,
  enable_audio: false,
};

const presets = [
  "late_night_office",
  "outdoor_grassland",
  "bedroom",
  "cafe",
  "rooftop",
  "rain_window",
];

function toAssetUrl(job, path, revision = null) {
  if (!path) return "";
  const root = job.output_dir;
  const rel = path.startsWith(root) ? path.slice(root.length + 1) : path.replace(/^\/+/, "");
  const rev = revision || job.updated_at || "";
  const q = rev ? `?v=${encodeURIComponent(rev)}` : "";
  return `/api/assets/${job.id}/${rel}${q}`;
}

function retryable(status) {
  return ["failed", "completed", "waiting_approval"].includes(status);
}

function formatBeijingTime(isoString) {
  if (!isoString) return "";
  const d = new Date(isoString);
  if (Number.isNaN(d.getTime())) return isoString;
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(d);
}

function activeGenerationHint(job) {
  if (!job || job.status !== "running") return "";
  if (job.stage === "generating_reference_image") return "系统正在生成角色参考图（通常 10-120 秒），请耐心等待。";
  if (job.stage === "generating_video" || job.stage === "stage2_running") {
    return "系统正在生成视频片段（单片段可能 1-5 分钟）。请勿关闭页面，日志会持续更新。";
  }
  if (job.stage === "building_profile" || job.stage === "stage1_running") return "系统正在准备任务参数与角色档案。";
  return "系统正在执行任务，请稍候。";
}

function App() {
  const [form, setForm] = useState(defaultForm);
  const [customSceneInput, setCustomSceneInput] = useState("");
  const [jobs, setJobs] = useState([]);
  const [jobsPage, setJobsPage] = useState(1);
  const [jobsTotal, setJobsTotal] = useState(0);
  const [selectedId, setSelectedId] = useState(null);
  const [selectedJob, setSelectedJob] = useState(null);
  const [libraryItems, setLibraryItems] = useState([]);
  const [busy, setBusy] = useState(false);
  const [filters, setFilters] = useState({ q: "", status: "", run_mode: "" });
  const [tokenInput, setTokenInput] = useState("");
  const [tokenConfigured, setTokenConfigured] = useState(false);
  const [openRouterKeyInput, setOpenRouterKeyInput] = useState("");
  const [openRouterConfigured, setOpenRouterConfigured] = useState(false);
  const [briefDescription, setBriefDescription] = useState("");
  const [inferBusy, setInferBusy] = useState(false);
  const [inferStatus, setInferStatus] = useState("");
  const [selectedClipId, setSelectedClipId] = useState(null);

  async function refreshJobs(page = jobsPage) {
    const data = await api.listJobs({ ...filters, page, page_size: 12 });
    setJobs(data.items || []);
    setJobsTotal(data.total || 0);
    if (!selectedId && (data.items || []).length) setSelectedId(data.items[0].id);
    if (selectedId && !(data.items || []).some((j) => j.id === selectedId)) {
      setSelectedId((data.items || [])[0]?.id || null);
    }
  }

  async function refreshLibrary() {
    const data = await api.listLibrary({ ...filters, page: 1, page_size: 40 });
    setLibraryItems(data.items || []);
  }

  async function refreshSelected() {
    if (!selectedId) return;
    const data = await api.getJob(selectedId);
    setSelectedJob(data);
    const clips = data?.assets?.clips || [];
    if (!clips.length) {
      setSelectedClipId(null);
    } else if (!selectedClipId || !clips.some((c) => c.clip_id === selectedClipId)) {
      setSelectedClipId(clips[0].clip_id);
    }
  }

  async function refreshSettings() {
    const s = await api.getSettings();
    setTokenConfigured(Boolean(s.replicate_token_configured));
    setOpenRouterConfigured(Boolean(s.openrouter_key_configured));
  }

  useEffect(() => {
    refreshJobs(1);
    setJobsPage(1);
    refreshLibrary();
    refreshSettings();
  }, [filters.q, filters.status, filters.run_mode]);

  useEffect(() => {
    refreshJobs(jobsPage);
  }, [jobsPage]);

  useEffect(() => {
    refreshSelected();
    const t = setInterval(() => {
      refreshJobs(jobsPage);
      refreshSelected();
      refreshLibrary();
      refreshSettings();
    }, 4000);
    return () => clearInterval(t);
  }, [selectedId, jobsPage, filters.q, filters.status, filters.run_mode]);

  async function submit(e) {
    e.preventDefault();
    if (form.enable_video_generation && !tokenConfigured) {
      alert("你勾选了真实视频生成，但尚未在页面保存 Replicate Token。");
      return;
    }
    setBusy(true);
    try {
      const customs = customSceneInput
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean);
      const payload = { ...form, custom_scene_texts: customs };
      const job = await api.createJob(payload);
      setSelectedId(job.id);
      await refreshJobs(1);
      setJobsPage(1);
      await refreshSelected();
      await refreshLibrary();
    } catch (err) {
      alert(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function approve() {
    if (!selectedJob) return;
    setBusy(true);
    try {
      await api.approve(selectedJob.id);
      await refreshSelected();
      await refreshJobs(jobsPage);
      await refreshLibrary();
    } catch (err) {
      alert(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function retry(forceStage1 = false) {
    if (!selectedJob) return;
    setBusy(true);
    try {
      await api.retry(selectedJob.id, forceStage1);
      await refreshSelected();
      await refreshJobs(jobsPage);
      await refreshLibrary();
    } catch (err) {
      alert(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function saveToken() {
    if (!tokenInput.trim()) {
      alert("请先输入 REPLICATE_API_TOKEN");
      return;
    }
    setBusy(true);
    try {
      await api.setReplicateToken(tokenInput.trim());
      setTokenConfigured(true);
      setTokenInput("");
      alert("Token 已保存到当前服务进程（服务停止后自动失效）");
    } catch (err) {
      alert(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function saveOpenRouterKey() {
    if (!openRouterKeyInput.trim()) {
      alert("请先输入 OPENROUTER_API_KEY");
      return;
    }
    setBusy(true);
    try {
      await api.setOpenRouterKey(openRouterKeyInput.trim());
      setOpenRouterConfigured(true);
      setOpenRouterKeyInput("");
      alert("OpenRouter Key 已保存到当前服务进程（服务停止后自动失效）");
    } catch (err) {
      alert(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function inferFromBrief() {
    if (!openRouterConfigured) {
      alert("请先保存 OPENROUTER_API_KEY。");
      return;
    }
    if (!briefDescription.trim()) {
      alert("请先填写“角色简述（用于智能补全）”。");
      return;
    }
    setInferBusy(true);
    setInferStatus("正在调用 OpenRouter 进行智能补全...");
    try {
      const result = await api.inferCharacter(briefDescription.trim(), form);
      const inferred = result?.inferred_fields || {};
      if (!Object.keys(inferred).length) {
        setInferStatus("模型返回成功，但没有可补全字段（当前信息可能已较完整）。");
      } else {
        setForm((prev) => ({ ...prev, ...inferred }));
        setInferStatus("补全完成：" + Object.keys(inferred).join(", "));
      }
    } catch (err) {
      const msg = String(err);
      setInferStatus("智能补全失败：" + msg);
      alert(msg);
    } finally {
      setInferBusy(false);
    }
  }

  const totalPages = Math.max(1, Math.ceil(jobsTotal / 12));
  const currentClip = (selectedJob?.assets?.clips || []).find((c) => c.clip_id === selectedClipId);
  const generationHint = activeGenerationHint(selectedJob);

  return (
    <div className="shell">
      <section className="hero">
        <div className="panel">
          <h1>Character Video Studio</h1>
          <p className="muted">
            本机任务入口：先生成人物参考图，再确认后批量生成素材。默认“省钱测试模式”不会调用视频模型。
          </p>
          <p>
            <span className="badge">Dry Run 默认开启</span>
            <span className="badge">画幅映射: 3:4→9:16, 4:3→16:9</span>
            <span className="badge">{tokenConfigured ? "Token 已配置" : "Token 未配置"}</span>
            <span className="badge">{openRouterConfigured ? "OpenRouter 已配置" : "OpenRouter 未配置"}</span>
          </p>
          <div className="row" style={{ marginTop: 10 }}>
            <label>
              REPLICATE_API_TOKEN（仅保存在当前服务进程）
              <input
                type="password"
                value={tokenInput}
                onChange={(e) => setTokenInput(e.target.value)}
                placeholder={tokenConfigured ? "已配置，如需更新可重新输入" : "粘贴 token 后点击保存"}
              />
            </label>
            <label>
              操作
              <button type="button" className="secondary" onClick={saveToken} disabled={busy}>保存 Token</button>
            </label>
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <label>
              OPENROUTER_API_KEY（仅保存在当前服务进程）
              <input
                type="password"
                value={openRouterKeyInput}
                onChange={(e) => setOpenRouterKeyInput(e.target.value)}
                placeholder={openRouterConfigured ? "已配置，如需更新可重新输入" : "粘贴 key 后点击保存"}
              />
            </label>
            <label>
              操作
              <button type="button" className="secondary" onClick={saveOpenRouterKey} disabled={busy}>保存 OpenRouter Key</button>
            </label>
          </div>
          <div className="row" style={{ marginTop: 10 }}>
            <label>
              搜索角色/场景
              <input value={filters.q} onChange={(e) => setFilters({ ...filters, q: e.target.value })} placeholder="输入角色名、场景关键词" />
            </label>
            <label>
              状态筛选
              <select value={filters.status} onChange={(e) => setFilters({ ...filters, status: e.target.value })}>
                <option value="">全部</option>
                <option value="queued">queued</option>
                <option value="running">running</option>
                <option value="waiting_approval">waiting_approval</option>
                <option value="completed">completed</option>
                <option value="failed">failed</option>
              </select>
            </label>
          </div>
          <div className="row" style={{ marginTop: 8 }}>
            <label>
              运行模式
              <select value={filters.run_mode} onChange={(e) => setFilters({ ...filters, run_mode: e.target.value })}>
                <option value="">全部</option>
                <option value="dry_run">dry_run</option>
                <option value="full_run">full_run</option>
              </select>
            </label>
            <label>
              当前页任务数
              <input value={`${jobs.length} / ${jobsTotal}`} readOnly />
            </label>
          </div>
        </div>

        <div className="panel">
          <h2>新建任务</h2>
          <form onSubmit={submit}>
            <div className="row">
              <label>角色名称<input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required /></label>
              <label>族裔/外观类型<input value={form.ethnicity} onChange={(e) => setForm({ ...form, ethnicity: e.target.value })} /></label>
            </div>
            <label>外貌描述<textarea value={form.appearance} onChange={(e) => setForm({ ...form, appearance: e.target.value })} required /></label>
            <label>
              角色简述（用于智能补全）
              <textarea value={briefDescription} onChange={(e) => setBriefDescription(e.target.value)} placeholder="例：an asian girl called Jenny, sweet smile, long black hair..." />
            </label>
            <button type="button" className="secondary" onClick={inferFromBrief} disabled={busy || inferBusy}>{inferBusy ? "智能补全中..." : "智能补全（OpenRouter）"}</button>
            {inferStatus && <p className="muted" style={{ marginTop: 8 }}>{inferStatus}</p>}
            <div className="row">
              <label>服装<input value={form.clothing} onChange={(e) => setForm({ ...form, clothing: e.target.value })} /></label>
              <label>画幅
                <select value={form.requested_aspect_ratio} onChange={(e) => setForm({ ...form, requested_aspect_ratio: e.target.value })}>
                  <option value="1:1">1:1</option>
                  <option value="3:4">3:4</option>
                  <option value="4:3">4:3</option>
                </select>
              </label>
            </div>
            <div className="row">
              <label>每场景片段数<input type="number" min="1" max="10" value={form.clips_per_scene} onChange={(e) => setForm({ ...form, clips_per_scene: Number(e.target.value) })} /></label>
              <label>时长范围<input value={form.duration} onChange={(e) => setForm({ ...form, duration: e.target.value })} /></label>
            </div>
            <label>预设场景（可多选）
              <select multiple value={form.preset_scene_ids} onChange={(e) => {
                const vals = Array.from(e.target.selectedOptions).map((o) => o.value);
                setForm({ ...form, preset_scene_ids: vals });
              }}>
                {presets.map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            </label>
            <label>自定义场景（每行一条）
              <textarea value={customSceneInput} onChange={(e) => setCustomSceneInput(e.target.value)} placeholder="例：老式电影院走廊，红色霓虹，胶片颗粒感" />
            </label>
            <label className="inline-check">
              <input
                type="checkbox"
                checked={form.enable_video_generation}
                onChange={(e) => setForm({ ...form, enable_video_generation: e.target.checked })}
              />
              生成真实视频（会调用视频模型并产生费用）
            </label>
            <label className="inline-check">
              <input
                type="checkbox"
                checked={form.enable_audio}
                disabled={!form.enable_video_generation}
                onChange={(e) => setForm({ ...form, enable_audio: e.target.checked })}
              />
              生成音频（默认关闭，仅 full run 生效）
            </label>
            <button disabled={busy}>{busy ? "提交中..." : "创建任务"}</button>
          </form>
        </div>
      </section>

      <section className="jobs">
        <div className="panel">
          <h2>任务列表</h2>
          <div className="job-list">
            {jobs.map((j) => (
              <div key={j.id} className={`job-item ${selectedId === j.id ? "active" : ""}`} onClick={() => setSelectedId(j.id)}>
                <div><strong>{j.payload.name || "Unnamed"}</strong></div>
                <div className="muted">{j.id}</div>
                <div>
                  <span className="badge">{j.status}</span>
                  <span className="badge">{j.run_mode}</span>
                </div>
              </div>
            ))}
          </div>
          <div className="row" style={{ marginTop: 10 }}>
            <button className="secondary" disabled={jobsPage <= 1} onClick={() => setJobsPage(jobsPage - 1)}>上一页</button>
            <button className="secondary" disabled={jobsPage >= totalPages} onClick={() => setJobsPage(jobsPage + 1)}>下一页</button>
          </div>
          <div className="muted" style={{ marginTop: 6 }}>第 {jobsPage} / {totalPages} 页</div>
        </div>

        <div className="panel">
          <h2>任务详情</h2>
          {!selectedJob && <p className="muted">请选择任务</p>}
          {selectedJob && (
            <>
              {generationHint && <div className="notice-busy">{generationHint}</div>}
              <p>
                <span className="badge">{selectedJob.status}</span>
                <span className="badge">{selectedJob.stage}</span>
                <span className="badge">{selectedJob.run_mode}</span>
                <span className="badge">{selectedJob.payload?.enable_audio ? "audio:on" : "audio:off"}</span>
              </p>
              <p className="muted">
                请求画幅: {selectedJob.requested_aspect_ratio}，实际调用: {selectedJob.effective_aspect_ratio}
              </p>
              <div className="row" style={{ marginBottom: 8 }}>
                {selectedJob.status === "waiting_approval" && (
                  <button className="secondary" onClick={approve} disabled={busy}>确认参考图并开始第二阶段</button>
                )}
                {retryable(selectedJob.status) && (
                  <button className="secondary" onClick={() => retry(false)} disabled={busy}>重试（智能阶段）</button>
                )}
              </div>
              {retryable(selectedJob.status) && (
                <button className="secondary" onClick={() => retry(true)} disabled={busy}>重试（从阶段1重跑）</button>
              )}

              <h3 style={{ marginTop: 14 }}>产物预览</h3>
              <div className="gallery">
                {selectedJob.assets?.reference && (
                  <div className="tile">
                    <img src={toAssetUrl(selectedJob, selectedJob.assets.reference, selectedJob.updated_at)} alt="reference" />
                    <div className="meta">角色参考图</div>
                  </div>
                )}
                {(selectedJob.assets?.clips || []).map((c) => (
                  <div className="tile" key={c.clip_id}>
                    {c.video_generated ? (
                      <video src={toAssetUrl(selectedJob, c.video, c.meta_json?.generated_at || selectedJob.updated_at)} controls />
                    ) : c.start_frame_image ? (
                      <img src={toAssetUrl(selectedJob, c.start_frame_image, c.meta_json?.generated_at || selectedJob.updated_at)} alt={c.clip_id} />
                    ) : (
                      <div className="meta" style={{ padding: 14, minHeight: 180 }}>
                        生成失败，未返回视频或首帧图。<br />请查看日志后重试。
                      </div>
                    )}
                    <div className="meta">
                      {c.clip_id}<br />{c.scene_name}
                      <div className="clip-actions">
                        <button type="button" className="secondary" onClick={() => setSelectedClipId(c.clip_id)}>查看详情</button>
                      </div>
                    </div>
                  </div>
                ))}
              </div>

              {currentClip && (
                <div className="meta-debug">
                  <h3 style={{ marginTop: 0 }}>片段详情调试：{currentClip.clip_id}</h3>
                  <div className="row">
                    <div>
                      <div className="muted">Start Frame</div>
                      {currentClip.start_frame_image ? (
                        <img
                          src={toAssetUrl(selectedJob, currentClip.start_frame_image, currentClip.meta_json?.generated_at || selectedJob.updated_at)}
                          alt={`${currentClip.clip_id}-start`}
                          style={{
                            width: "100%",
                            height: 240,
                            objectFit: "contain",
                            objectPosition: "center top",
                            borderRadius: 8,
                            border: "1px solid #d6b88a",
                            background: "#f8f3ea",
                          }}
                        />
                      ) : <div className="muted">无</div>}
                    </div>
                    <div>
                      <div className="muted">End Frame</div>
                      {currentClip.end_frame_image ? (
                        <img
                          src={toAssetUrl(selectedJob, currentClip.end_frame_image, currentClip.meta_json?.generated_at || selectedJob.updated_at)}
                          alt={`${currentClip.clip_id}-end`}
                          style={{
                            width: "100%",
                            height: 240,
                            objectFit: "contain",
                            objectPosition: "center top",
                            borderRadius: 8,
                            border: "1px solid #d6b88a",
                            background: "#f8f3ea",
                          }}
                        />
                      ) : <div className="muted">无</div>}
                    </div>
                  </div>
                  <h3 style={{ marginTop: 10 }}>Meta JSON</h3>
                  <pre>{JSON.stringify(currentClip.meta_json || {}, null, 2)}</pre>
                </div>
              )}

              <h3 style={{ marginTop: 14 }}>执行日志</h3>
              <div className="event-log">
                {(selectedJob.events || []).map((e, i) => (
                  <div key={i}>[{e.level}] {formatBeijingTime(e.created_at)} - {e.message}</div>
                ))}
              </div>
            </>
          )}
        </div>
      </section>

      <section className="panel" style={{ marginTop: 12 }}>
        <h2>历史总览（筛选结果）</h2>
        <div className="gallery">
          {libraryItems.flatMap((job) => {
            const clips = job.assets?.clips || [];
            if (clips.length === 0 && job.assets?.reference) {
              return [
                <div className="tile" key={`${job.id}-ref`} onClick={() => setSelectedId(job.id)}>
                  <img src={toAssetUrl(job, job.assets.reference, job.updated_at)} alt="ref" />
                  <div className="meta">{job.payload?.name || job.id}<br />仅参考图</div>
                </div>,
              ];
            }
            return clips.slice(0, 1).map((c) => (
              <div className="tile" key={`${job.id}-${c.clip_id}`} onClick={() => setSelectedId(job.id)}>
                {c.video_generated ? (
                  <video src={toAssetUrl(job, c.video, job.updated_at)} muted />
                ) : c.start_frame_image ? (
                  <img src={toAssetUrl(job, c.start_frame_image, job.updated_at)} alt={c.clip_id} />
                ) : (
                  <div className="meta" style={{ padding: 14, minHeight: 180 }}>
                    生成失败
                  </div>
                )}
                <div className="meta">{job.payload?.name || "Unnamed"}<br />{job.run_mode} / {job.status}</div>
              </div>
            ));
          })}
        </div>
      </section>
    </div>
  );
}

ReactDOM.createRoot(document.getElementById("root")).render(<App />);
