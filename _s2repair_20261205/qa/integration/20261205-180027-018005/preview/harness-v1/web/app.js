/* C4 最小 UI：任务列表 + 审批队列 + 详情（正文/校验/引用/diff/轨迹/审计/SSE）。
 * 只用静态页 + fetch；SSE 用 fetch 流读取以携带 Authorization 头。
 * 不提供任何“任意工具执行”入口；所有动作走 /v1/scenarios/**。
 */
"use strict";

const state = {
  key: localStorage.getItem("gov_key") || "clerk-key",
  meta: null,
  me: null,
  task: null,
  taskId: null,
  tab: "content",
  viewRevision: null,
  eventsAbort: null,
  reloadTimer: null,
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function authHeaders(extra = {}) {
  return { Authorization: `Bearer ${state.key}`, ...extra };
}

async function api(path, options = {}) {
  const resp = await fetch(path, { ...options, headers: { ...authHeaders(), ...(options.headers || {}) } });
  const text = await resp.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!resp.ok) {
    const err = data && data.error ? `${data.error.code}: ${data.error.message}` : `HTTP ${resp.status}`;
    const error = new Error(err);
    error.code = data?.error?.code;
    error.reason = data?.error?.details?.reason;
    throw error;
  }
  return data;
}

async function fetchRaw(path) {
  const resp = await fetch(path, { headers: authHeaders() });
  if (!resp.ok) {
    let detail = `HTTP ${resp.status}`;
    try { const body = await resp.json(); if (body.error) detail = `${body.error.code}: ${body.error.message}`; } catch { /* ignore */ }
    throw new Error(detail);
  }
  return { text: await resp.text(), headers: resp.headers };
}

function toast(message, isError = false) {
  let host = $("#toast-host");
  if (!host) { host = document.createElement("div"); host.id = "toast-host"; document.body.appendChild(host); }
  const node = document.createElement("div");
  node.className = `toast${isError ? " error" : ""}`;
  node.textContent = message;
  host.appendChild(node);
  setTimeout(() => node.remove(), isError ? 6500 : 3200);
}

function badge(value) {
  const labels = {
    draft: "草稿", pending_review: "待审核", approved: "已批准",
    rejected: "已驳回", expired: "已超时", final: "已定稿",
  };
  return `<span class="badge ${esc(value)}">${esc(labels[value] || value)}</span>`;
}

async function loadMeta() {
  const meta = await api("/v1/scenarios/meta");
  state.meta = meta;
  state.me = meta.me;
  const me = $("#me");
  if (me) me.textContent = `${meta.me.user_id} · ${(meta.me.roles || []).join("/")}`;
  const banner = $("#banner");
  if (banner) {
    if (meta.engine && meta.engine.mock) {
      banner.classList.remove("hidden");
      banner.textContent = "演示模式：当前使用夹具生成器（engine.mock=true），不代表真实模型能力；真引擎证据见 C5 的 e2e。";
    } else {
      banner.classList.add("hidden");
    }
  }
  const select = $("#key-select");
  if (select) select.value = state.key;
  return meta;
}

/* ------------------------------------------------------------------ 首页 */
function val(id) { const node = document.getElementById(id); return node ? String(node.value || "").trim() : ""; }

function appendReferenceRow(ref = {}) {
  const list = $("#notice-references");
  const number = list.children.length + 1;
  if (number > 3) return;
  const suffix = number === 1 ? "" : "_" + number;
  const row = document.createElement("fieldset");
  row.dataset.referenceRow = "";
  row.innerHTML = `<legend>参考材料 ${number}</legend>
    <div class="grid2">
      <label class="field"><span>材料编号</span><input id="ref_doc_id${suffix}" data-field="doc_id" placeholder="ref-00${number}"></label>
      <label class="field"><span>参考材料标题</span><input id="ref_title${suffix}" data-field="title"></label>
    </div>
    <label class="field"><span>参考材料正文</span><textarea id="ref_text${suffix}" data-field="text" style="min-height:70px"></textarea></label>`;
  for (const field of ["doc_id", "title", "text"]) {
    row.querySelector(`[data-field="${field}"]`).value = ref[field] || "";
  }
  list.appendChild(row);
  $("#add-reference").disabled = number === 3;
}

function renderForm(scenario) {
  const host = $("#form-fields");
  if (!host) return;
  if (scenario === "S2") {
    host.innerHTML = `
      <div class="grid2">
        <label class="field"><span>文种</span>
          <select id="doc_type"><option>通知</option><option>请示</option><option>报告</option></select>
        </label>
        <label class="field"><span>发文机关</span><input id="issuing_agency" placeholder="××县发展改革局"></label>
        <label class="field"><span>主送机关</span><input id="main_recipient" placeholder="××县各乡镇人民政府"></label>
        <label class="field"><span>事由</span><input id="subject" placeholder="做好2026年度重点项目申报工作"></label>
      </div>
      <label><input type="checkbox" id="basis-required"> 本稿必须列明依据</label>
      <label class="field"><span>依据（一行一条，可空）</span><textarea id="basis" style="min-height:56px" placeholder="《××县政府投资项目管理办法》第十二条"></textarea></label>
      <div class="grid2">
        <label class="field"><span>时限</span><input id="deadline" placeholder="2026年12月20日前"></label>
        <label class="field"><span>联系人姓名</span><input id="contact_name" placeholder="王××"></label>
        <label class="field"><span>联系电话</span><input id="contact_phone" placeholder="0871-12345678"></label>
      </div>
      <label class="field"><span>抄送机关（一行一项，可空）</span><textarea id="copy_to" rows="2"></textarea></label>
      <p id="lib-selection"></p><a href="#library">从本地文件库勾选起草材料</a>
      <div id="notice-references"></div>
      <button type="button" id="add-reference">添加参考材料</button>`;
    appendReferenceRow();
    if(typeof showSelectedFiles==="function")showSelectedFiles();
    $("#add-reference").addEventListener("click", () => appendReferenceRow());
  } else if (scenario === "S3") {
    host.innerHTML = `
      <div class="grid2">
        <label class="field"><span>会议名称</span><input id="meeting_title" placeholder="××县2026年重点项目推进工作会议"></label>
        <label class="field"><span>会议时间</span><input id="meeting_time" placeholder="2026年11月20日 14:30"></label>
        <label class="field"><span>会议地点（可空）</span><input id="meeting_place" placeholder="县政府三楼会议室"></label>
        <label class="field"><span>主持人（可空）</span><input id="host" placeholder="李××"></label>
      </div>
      <label class="field"><span>参会人员（逗号/顿号分隔）</span><input id="attendees" placeholder="李××, 王××, 赵××, 陈××"></label>
      <label class="field"><span>会议记录（≤8000 字）</span><textarea id="transcript" style="min-height:180px" placeholder="李××：……"></textarea></label>`;
  } else {
    host.innerHTML = `
      <label class="field"><span>问题</span><textarea id="question" style="min-height:70px" placeholder="……"></textarea></label>
      <label class="field"><span>文档集（JSON 数组，≤5 篇；由调用方显式指定，不做检索）</span>
        <textarea id="documents" style="min-height:220px" placeholder='[{"doc_id":"doc-pq-001","title":"…","text":"…"}]'></textarea>
      </label>`;
  }
  const assembleRow = $("#assemble-row");
  if (assembleRow) assembleRow.classList.toggle("hidden", scenario !== "S2");
}

async function loadSample() {
  const scenario = $("#scenario-select").value;
  try {
    const sample = await api(`/v1/scenarios/samples/${scenario}`);
    const input = sample.input || {};
    if (scenario === "S2") {
      $("#doc_type").value = input.doc_type || "通知";
      const el = input.elements || {};
      $("#issuing_agency").value = el.issuing_agency || "";
      $("#main_recipient").value = el.main_recipient || "";
      $("#subject").value = el.subject || "";
      $("#basis").value = (el.basis || []).join("\n");
      $("#basis-required").checked = el.basis_required === true;
      $("#deadline").value = el.deadline || "";
      $("#contact_name").value = (el.contact || {}).name || "";
      $("#contact_phone").value = (el.contact || {}).phone || "";
      $("#copy_to").value = (el.copy_to || []).join("\n");
      $("#notice-references").replaceChildren();
      const refs = input.references || [];
      for (const ref of refs.length ? refs : [{}]) appendReferenceRow(ref);
    } else if (scenario === "S3") {
      $("#meeting_title").value = input.meeting_title || "";
      $("#meeting_time").value = input.meeting_time || "";
      $("#meeting_place").value = input.meeting_place || "";
      $("#host").value = input.host || "";
      $("#attendees").value = (input.attendees || []).map((a) => a.name).join(", ");
      $("#transcript").value = input.transcript || "";
    } else {
      $("#question").value = input.question || "";
      $("#documents").value = JSON.stringify(input.documents || [], null, 2);
    }
    $("#create-status").textContent = "已载入合成样例。";
  } catch (err) {
    toast(`加载样例失败：${err.message}`, true);
  }
}

function buildInput(scenario) {
  if (scenario === "S2") {
    const basis = val("basis").split(/\n+/).map((s) => s.trim()).filter(Boolean);
    const elements = {
      issuing_agency: val("issuing_agency"),
      main_recipient: val("main_recipient"),
      subject: val("subject"),
    };
    if (!elements.issuing_agency || !elements.main_recipient || !elements.subject) {
      throw new Error("发文机关/主送机关/事由为必填");
    }
    if (basis.length) elements.basis = basis;
    if ($("#basis-required").checked) elements.basis_required = true;
    if (val("deadline")) elements.deadline = val("deadline");
    const name = val("contact_name");
    const phone = val("contact_phone");
    if (name && phone) elements.contact = { name, phone };
    else if (name || phone) throw new Error("联系人姓名与电话必须同时填写");
    const input = { doc_type: $("#doc_type").value, elements };
    const copyTo = val("copy_to").split(/\n+/).map((line) => line.trim()).filter(Boolean);
    if (copyTo.length) elements.copy_to = copyTo;
    const refs = [];
    const seen = new Set();
    for (const [index, row] of [...document.querySelectorAll("[data-reference-row]")].entries()) {
      const field = (name) => row.querySelector(`[data-field="${name}"]`).value;
      const id = field("doc_id").trim();
      const title = field("title");
      const text = field("text");
      if (!id && !title.trim() && !text.trim()) continue;
      if (!title.trim() || !text.trim()) throw new Error(`请补齐第${index + 1}篇参考材料的标题和正文`);
      const doc_id = id || `ref-00${index + 1}`;
      if (seen.has(doc_id)) throw new Error(`参考材料编号重复：${doc_id}`);
      seen.add(doc_id);
      refs.push({ doc_id, title, text });
    }
    if (refs.length) input.references = refs;
    return input;
  }
  if (scenario === "S3") {
    const attendees = val("attendees").split(/[,，、\n]/).map((s) => s.trim()).filter(Boolean).map((name) => ({ name }));
    if (!val("meeting_title") || !val("meeting_time") || !attendees.length || !val("transcript")) {
      throw new Error("会议名称/时间/参会人员/会议记录为必填");
    }
    const input = {
      meeting_title: val("meeting_title"),
      meeting_time: val("meeting_time"),
      attendees,
      transcript: val("transcript"),
    };
    if (val("meeting_place")) input.meeting_place = val("meeting_place");
    if (val("host")) input.host = val("host");
    return input;
  }
  let docs;
  try { docs = JSON.parse(val("documents")); } catch (err) { throw new Error("documents 必须是合法 JSON 数组"); }
  if (!Array.isArray(docs) || !docs.length) throw new Error("documents 至少 1 篇");
  if (!val("question")) throw new Error("问题为必填");
  return { question: val("question"), documents: docs };
}

function newIdempotencyKey() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") return window.crypto.randomUUID();
  return `idem-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

async function creationKey(body) {
  const data = JSON.stringify([state.me?.tenant_id, state.me?.user_id, body]);
  // Offline intranet HTTP may lack SubtleCrypto. The server independently compares the complete body digest.
  let token;
  if (window.crypto?.subtle) {
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(data));
    token = Array.from(new Uint8Array(digest), x => x.toString(16).padStart(2, "0")).join("");
  } else {
    let checksum = 2166136261;
    for (let i = 0; i < data.length; i++) checksum = Math.imul(checksum ^ data.charCodeAt(i), 16777619);
    token = data.length + "-" + (checksum >>> 0);
  }
  const slot = "gov-create-" + token;
  const key = sessionStorage.getItem(slot) || newIdempotencyKey();
  sessionStorage.setItem(slot, key);
  return { slot, key };
}

let submittingCreation = false;
async function createTask(submit) {
  if (submittingCreation) return;
  const scenario = $("#scenario-select").value;
  let input;
  try { input = buildInput(scenario); } catch (err) { toast(err.message, true); return; }
  if (submit && scenario === "S2" && !input.elements.contact) {
    $("#create-status").textContent = "提交审核前请补齐联系人和电话。也可以保留现有材料，选择“创建草稿”。";
    $("#contact_name").focus();
    return;
  }
  const assemble = scenario === "S2" ? !$("#assemble").checked : true;
  const body = { scenario, input, submit, assemble };
  if (scenario === "S2" && typeof selections !== "undefined") body.library_files = Array.from(selections.values());
  $("#create-status").textContent = "创建中…";
  let pending;
  submittingCreation = true;
  try {
    pending = await creationKey(body);
    const data = await api("/v1/scenarios/tasks", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Idempotency-Key": pending.key },
      body: JSON.stringify(body),
    });
    $("#create-status").textContent = "";
    sessionStorage.removeItem(pending.slot);
    const destination = new URL("task.html", location.href);
    destination.searchParams.set("id", data.task_id);
    if (data.generation_status === "interrupted") {
      destination.searchParams.set("recovered", String(data.revision));
    }
    location.href = destination.href;
  } catch (err) {
    $("#create-status").textContent = "";
    toast(`创建失败：${err.message}`, true);
    if (pending && err.code && err.reason !== "creation_pending") {
      const restart = document.createElement("button");
      restart.type = "button";
      restart.textContent = "作为新任务重新创建";
      restart.onclick = () => {
        sessionStorage.removeItem(pending.slot);
        createTask(submit);
      };
      $("#create-status").append(restart);
    }
  } finally {
    submittingCreation = false;
  }
}

async function loadTasks() {
  const stateFilter = $("#task-state-filter") ? $("#task-state-filter").value : "";
  const query = stateFilter ? `?state=${encodeURIComponent(stateFilter)}` : "";
  const data = await api(`/v1/scenarios/tasks${query}`);
  const tbody = $("#tasks-table tbody");
  tbody.innerHTML = "";
  for (const item of data.items || []) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td><a href="task.html?id=${encodeURIComponent(item.id)}">${esc(item.id)}</a><span class="muted">${esc(item.title || "")}</span></td>
      <td>${esc(item.scenario_name || item.scenario)}</td>
      <td>${badge(item.state)}</td>
      <td>r${esc(item.current_revision)}${item.final_revision ? ` / final r${esc(item.final_revision)}` : ""}</td>
      <td>${esc(item.created_by)}</td>
      <td class="muted">${esc(item.updated_at || "")}</td>`;
    tbody.appendChild(tr);
  }
  $("#tasks-empty").classList.toggle("hidden", (data.items || []).length > 0);
}

function isReviewerRole() {
  const roles = (state.me && state.me.roles) || [];
  return roles.includes("reviewer") || roles.includes("admin");
}

async function loadQueue() {
  const card = $("#queue-card");
  if (!card) return;
  if (!isReviewerRole()) { card.classList.add("hidden"); return; }
  card.classList.remove("hidden");
  const status = $("#queue-status").value;
  const data = await api(`/v1/scenarios/reviews?status=${encodeURIComponent(status)}`);
  const tbody = $("#queue-table tbody");
  tbody.innerHTML = "";
  for (const item of data.items || []) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${esc(item.review_id)}</td>
      <td><a href="task.html?id=${encodeURIComponent(item.task_id)}">${esc(item.task_id)}</a><span class="muted">${esc(item.title || "")}</span></td>
      <td>${esc(item.scenario_name || item.scenario_key)}</td>
      <td>r${esc(item.revision)}</td>
      <td>${esc(item.submitter_id)}</td>
      <td class="muted">${esc(item.due_at || "")}</td>`;
    tbody.appendChild(tr);
  }
  $("#queue-empty").classList.toggle("hidden", (data.items || []).length > 0);
}

/* 网关审批（E193）：DSH L2 `require_approval` 挂起单的人工裁决台。
 * 只调 /v1/approvals/deferred*，不代执行任何工具；执行由 DSH 侧在
 * allowed-once 回填后发生。
 */
async function loadDefers() {
  const card = $("#defer-card");
  if (!card) return;
  if (!isReviewerRole()) { card.classList.add("hidden"); return; }
  card.classList.remove("hidden");
  let data;
  try {
    data = await api("/v1/approvals/deferred?status=pending");
  } catch (err) {
    $("#defer-empty").textContent = `加载失败：${err.message}`;
    return;
  }
  const tbody = $("#defer-table tbody");
  tbody.innerHTML = "";
  for (const item of data.items || []) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${esc(item.approval_id)}</td>
      <td>${esc(item.tool)}</td>
      <td class="muted">${esc(item.rule || "")}</td>
      <td>${esc(item.requester)}</td>
      <td>${esc(item.status)}</td>
      <td>
        <button type="button" class="primary" data-defer-approve="${esc(item.approval_id)}">批准</button>
        <button type="button" class="secondary" data-defer-reject="${esc(item.approval_id)}">驳回</button>
      </td>`;
    tbody.appendChild(tr);
  }
  for (const btn of $$("#defer-table [data-defer-approve]")) {
    btn.addEventListener("click", () => decideDefer(btn.dataset.deferApprove, "approve"));
  }
  for (const btn of $$("#defer-table [data-defer-reject]")) {
    btn.addEventListener("click", () => decideDefer(btn.dataset.deferReject, "reject"));
  }
  $("#defer-empty").classList.toggle("hidden", (data.items || []).length > 0);
}

async function decideDefer(approvalId, decision) {
  try {
    await api(`/v1/approvals/deferred/${encodeURIComponent(approvalId)}/decide`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision }),
    });
    toast(`已${decision === "approve" ? "批准" : "驳回"}：${approvalId}`);
  } catch (err) {
    toast(`裁决失败：${err.message}`, true);
  }
  await refreshIndex();
}

function bindIndex() {
  $("#scenario-select").addEventListener("change", () => renderForm($("#scenario-select").value));
  $("#load-sample").addEventListener("click", loadSample);
  $("#create-draft").addEventListener("click", () => createTask(false));
  $("#create-submit").addEventListener("click", () => createTask(true));
  $("#refresh-tasks").addEventListener("click", () => refreshIndex());
  $("#task-state-filter").addEventListener("change", () => refreshIndex());
  if ($("#refresh-queue")) $("#refresh-queue").addEventListener("click", () => refreshIndex());
  if ($("#queue-status")) $("#queue-status").addEventListener("change", () => refreshIndex());
  if ($("#refresh-defers")) $("#refresh-defers").addEventListener("click", () => refreshIndex());
  renderForm($("#scenario-select").value);
}

async function refreshIndex() {
  try {
    await Promise.all([loadTasks(), loadQueue(), loadDefers()]);
  } catch (err) {
    toast(`加载失败：${err.message}`, true);
  }
}

/* ------------------------------------------------------------ 任务时间线（D5）
 * 数据只来自只读观测 API：/obs/traces、/obs/traces/{id}、/obs/alerts。
 * 这些端点不带 Authorization（观测层只读、由启动参数 --obs-db 决定是否挂载）；
 * 页面不提供任何写操作，也不引第三方库。
 */
const obsState = { traces: [], selected: null, alerts: null };

async function obsFetch(path) {
  const resp = await fetch(path);
  const text = await resp.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!resp.ok) {
    const detail = data && data.error
      ? `${data.error.code}: ${data.error.message || ""}`
      : `HTTP ${resp.status}`;
    throw new Error(detail);
  }
  return data;
}

function alertVerdict(alert) {
  if (!alert || alert.ok !== true) return "fail";
  const evidence = alert.evidence || {};
  if (evidence.skipped) return "skip";
  if (Array.isArray(evidence.skipped_chains) && evidence.skipped_chains.length) return "skip";
  return "pass";
}

function alertStatusChip(alert) {
  const verdict = alertVerdict(alert);
  const label = verdict === "pass" ? "PASS" : (verdict === "skip" ? "SKIP" : "FAIL");
  return `<span class="alert-chip ${verdict}">${label}</span>`;
}

function alertEvidenceText(alert) {
  return JSON.stringify(alert.evidence || {}, null, 2);
}

function renderAlertBanner(alerts, checkedAt) {
  const host = $("#obs-alert-banner");
  if (!host) return;
  host.classList.remove("hidden", "ok", "warn", "error");
  const fails = alerts.filter((alert) => alertVerdict(alert) === "fail");
  const skips = alerts.filter((alert) => alertVerdict(alert) === "skip");
  if (fails.length) {
    host.classList.add("error");
    host.innerHTML = `<strong>三条红线 FAIL（${fails.length}/${alerts.length}）</strong>` +
      fails.map((alert) => `<div class="alert-line">✗ <code>${esc(alert.name)}</code> · value=${esc(alert.value)} · threshold=${esc(alert.threshold)}（checked_at ${esc(checkedAt || "—")}）<pre class="light alert-evidence">${esc(alertEvidenceText(alert))}</pre></div>`).join("");
    return;
  }
  if (skips.length) {
    host.classList.add("warn");
    host.innerHTML = `<strong>三条红线 ${alerts.length - skips.length} 绿 / ${skips.length} SKIP（SKIP 不等于 PASS）</strong>` +
      skips.map((alert) => `<div class="alert-line">⚠ <code>${esc(alert.name)}</code> · ${esc((alert.evidence || {}).skipped || "部分链未检查")}（checked_at ${esc(checkedAt || "—")}）</div>`).join("");
    return;
  }
  host.classList.add("ok");
  host.textContent = `三条红线全绿（checked_at ${checkedAt || "—"}）`;
}

function renderAlertDetail(alerts) {
  const host = $("#alert-detail");
  if (!host) return;
  let html = `<table><thead><tr><th>红线</th><th>状态</th><th>value</th><th>threshold</th><th>evidence</th></tr></thead><tbody>`;
  for (const alert of alerts) {
    const verdict = alertVerdict(alert);
    const open = verdict === "pass" ? "" : " open";
    html += `<tr><td><code>${esc(alert.name)}</code></td><td>${alertStatusChip(alert)}</td>
      <td>${esc(alert.value)}</td><td class="muted">${esc(alert.threshold)}</td>
      <td><details${open}><summary class="muted">展开</summary><pre class="light alert-evidence">${esc(alertEvidenceText(alert))}</pre></details></td></tr>`;
  }
  html += `</tbody></table>`;
  host.innerHTML = html;
}

async function loadObsAlerts() {
  try {
    const data = await obsFetch("/obs/alerts");
    obsState.alerts = data;
    const alerts = data.alerts || [];
    renderAlertBanner(alerts, data.checked_at);
    renderAlertDetail(alerts);
    return data;
  } catch (err) {
    const host = $("#obs-alert-banner");
    if (host) {
      host.classList.remove("hidden", "ok", "error");
      host.classList.add("warn");
      host.textContent = `观测 API 不可用：${err.message}（启动 web_server.py 时需给 --obs-db obs\\obs.db）`;
    }
    const detail = $("#alert-detail");
    if (detail) detail.textContent = `加载失败：${err.message}`;
    return null;
  }
}

function traceItemHtml(trace) {
  const kinds = Object.entries(trace.kinds || {})
    .filter(([, count]) => count)
    .map(([kind, count]) => `${kind} ${count}`)
    .join(" / ");
  const duration = trace.duration_ms == null ? "duration n/a" : `总耗时 ${trace.duration_ms} ms`;
  return `<span class="trace-id">${esc(trace.trace_id)}</span>
    <span class="trace-sub">task=${esc(trace.task_id || "—")} · spans=${esc(trace.spans)} · ${esc(duration)}</span>
    <span class="trace-kinds muted">${esc(kinds)}</span>`;
}

function renderTraceList() {
  const host = $("#trace-list");
  if (!host) return;
  host.innerHTML = "";
  const traces = obsState.traces || [];
  $("#trace-empty").classList.toggle("hidden", traces.length > 0);
  for (const trace of traces) {
    const item = document.createElement("button");
    item.type = "button";
    item.className = `trace-item${obsState.selected === trace.trace_id ? " active" : ""}`;
    item.dataset.traceId = trace.trace_id;
    item.innerHTML = traceItemHtml(trace);
    item.addEventListener("click", () => openTrace(trace.trace_id));
    host.appendChild(item);
  }
  if (!traces.length && host.innerHTML === "") {
    host.textContent = "没有 trace（该观测库为空，或过滤条件没匹配）。";
  }
}

function renderTreeNode(host, node, depth) {
  if (!node) return;
  const row = document.createElement("div");
  row.className = `tree-node kind-${node.kind || "unknown"}`;
  row.style.paddingLeft = `${depth * 18 + 6}px`;
  const bullet = document.createElement("span");
  bullet.className = "tree-bullet";
  bullet.textContent = depth === 0 ? "▣" : "•";
  row.appendChild(bullet);
  const duration = node.duration_ms == null ? "n/a" : `${node.duration_ms} ms`;
  const label = document.createElement("span");
  label.className = "tree-label";
  label.textContent = `${node.name} · ${node.kind} · ${node.status} · ${duration}`;
  row.appendChild(label);
  const flags = [];
  if (node._synthetic_root) flags.push("包装根");
  if (node.unattributed_request) flags.push("未归属请求");
  if (node.orphan) flags.push("orphan");
  if (node.leftover) flags.push("leftover");
  if (flags.length) {
    const tag = document.createElement("span");
    tag.className = "tree-flag";
    tag.textContent = `[${flags.join("/")}]`;
    row.appendChild(tag);
  }
  row.title = `${node.path || ""}${node.span_id ? ` · span=${node.span_id}` : ""}`;
  host.appendChild(row);
  for (const child of node.children || []) renderTreeNode(host, child, depth + 1);
}

function renderTreeMeta(meta) {
  const host = $("#tree-meta");
  if (!host) return;
  const p50 = meta.duration_p50_ms == null ? "n/a" : `${meta.duration_p50_ms} ms`;
  const p95 = meta.duration_p95_ms == null ? "n/a" : `${meta.duration_p95_ms} ms`;
  host.textContent = `spans=${meta.spans} · nodes_in_tree=${meta.nodes_in_tree} · layout=${meta.layout} · p50=${p50} · p95=${p95}`;
}

async function openTrace(traceId) {
  obsState.selected = traceId;
  for (const item of $$("#trace-list .trace-item")) {
    item.classList.toggle("active", item.dataset.traceId === traceId);
  }
  const pane = $("#tree-pane");
  if (!pane) return;
  pane.innerHTML = `<p class="muted">加载 ${esc(traceId)} 的七层树…</p>`;
  try {
    const data = await obsFetch(`/obs/traces/${encodeURIComponent(traceId)}`);
    const title = $("#tree-title");
    if (title) title.textContent = `观测树 · ${data.trace_id}`;
    renderTreeMeta(data.meta || {});
    pane.innerHTML = "";
    if (!data.tree) {
      pane.innerHTML = `<p class="muted">该 trace 无 span。</p>`;
      return;
    }
    renderTreeNode(pane, data.tree, 0);
  } catch (err) {
    pane.innerHTML = `<p class="muted">加载失败：${esc(err.message)}</p>`;
  }
}

async function loadObsTraces() {
  const filterNode = $("#obs-task-filter");
  const filter = filterNode ? String(filterNode.value || "").trim() : "";
  const query = filter ? `?task_id=${encodeURIComponent(filter)}` : "";
  try {
    const data = await obsFetch(`/obs/traces${query}`);
    obsState.traces = data.traces || [];
    renderTraceList();
    const meta = $("#obs-meta");
    if (meta) meta.textContent = `traces ${data.count || 0}/${data.total == null ? (data.traces || []).length : data.total}`;
    if (obsState.selected && !obsState.traces.some((trace) => trace.trace_id === obsState.selected)) {
      obsState.selected = null;
    }
    if (!obsState.selected && obsState.traces.length) {
      await openTrace(obsState.traces[0].trace_id);
    }
    return data;
  } catch (err) {
    const host = $("#trace-list");
    if (host) {
      host.innerHTML = `<p class="muted">观测 API 不可用：${esc(err.message)}（启动 web_server.py 时需给 --obs-db obs\\obs.db）</p>`;
    }
    const meta = $("#obs-meta");
    if (meta) meta.textContent = "";
    return null;
  }
}

async function refreshTimeline() {
  await Promise.all([loadObsAlerts(), loadObsTraces()]);
}

function bindTimeline() {
  const refresh = $("#obs-refresh");
  if (refresh) refresh.addEventListener("click", () => refreshTimeline());
  const filter = $("#obs-task-filter");
  if (filter) {
    let timer = null;
    filter.addEventListener("input", () => {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => { loadObsTraces().catch(() => {}); }, 250);
    });
    filter.addEventListener("keydown", (event) => {
      if (event.key === "Enter") { event.preventDefault(); loadObsTraces().catch(() => {}); }
    });
  }
}

/* ------------------------------------------------------------ 任务详情 */
function activateTab(name) {
  state.tab = name;
  for (const btn of $$("#tabs [data-tab]")) btn.classList.toggle("active", btn.dataset.tab === name);
}

/* DSH 会话证据（WP12）：只读端点 GET /v1/scenarios/dsh-sessions（需 Bearer key）。
 * - dsh 模式：`<run_root>/dsh/<label>/meta.json` 里 `business_task_id == 本任务 id` 的会话
 *   就是"这个任务真的由一次 DSH headless 会话生成"的证据；
 * - fixture / real 模式：服务端返回空列表 → 页面**不出现任何 DSH 字样**；
 * - 会话失败（launch_error / exit_code≠0 / timed_out）显式红字标出，不静默。
 */
const dshState = { sessions: [], loaded: false, error: null };

async function loadDshSessions() {
  try {
    const data = await api("/v1/scenarios/dsh-sessions");
    dshState.sessions = Array.isArray(data && data.items) ? data.items : [];
    dshState.error = null;
  } catch (err) {
    dshState.sessions = [];
    dshState.error = err.message || String(err);
  }
  dshState.loaded = true;
}

function dshSessionsFor(taskId) {
  if (!dshState.loaded || !taskId) return [];
  return dshState.sessions.filter((item) => item && item.business_task_id === taskId);
}

function dshSessionFailed(session) {
  const exitCode = session.exit_code;
  return Boolean(session.launch_error)
    || Boolean(session.timed_out)
    || (exitCode !== null && exitCode !== undefined && Number(exitCode) !== 0);
}

function dshEvidenceHtml(session, count) {
  const rawId = String(session.session_id || "");
  // DSH 的 session_id 形如 `session-<uuid>`：直接取前 8 位会永远是 "session-"，
  // 所以保留前缀、取 uuid 段的前 8 位（等价于"会话号短标识"）。
  const prefix = rawId.startsWith("session-") ? "session-" : "";
  const body = prefix ? rawId.slice(prefix.length) : rawId;
  const shortId = body ? `${prefix}${body.slice(0, 8)}…` : "（无 session_id）…";
  const elapsed = Number(session.elapsed_s);
  const elapsedText = Number.isFinite(elapsed) ? elapsed.toFixed(1) : String(session.elapsed_s ?? "—");
  const toolCalls = session.tool_calls == null ? "—" : String(session.tool_calls);
  const profile = session.profile == null ? "—" : String(session.profile);
  const more = count > 1 ? `（另有 ${count - 1} 个会话）` : "";
  let html = `<span class="dsh-evidence" title="evidence: ${esc(session.label || "")} · ${esc(session.stage || "")}">由 DSH 会话 ${esc(shortId)} 生成 · ${esc(elapsedText)}s · ${esc(toolCalls)} 次工具调用 · profile=${esc(profile)}${esc(more)}</span>`;
  if (dshSessionFailed(session)) {
    const why = session.launch_error
      || (session.timed_out ? "timed_out" : `exit_code=${session.exit_code}`);
    html += ` <span class="dsh-fail">DSH 会话失败：${esc(String(why))}</span>`;
  }
  return html;
}

/* ------------------------------------------------------------ B3 AI 会话面板
 * 数据源：GET /v1/scenarios/tasks/{id}/sessions（只读；按 business_task_id 过滤）。
 * 显示：session_id / 阶段 / 耗时 / 工具调用数 / 事件流（tool_call·tool_result·text）/
 *       证据与产物文件 / 失败可见（exit_code·timed_out·stderr 末尾）。
 * 两个受控写动作（都在服务端过状态机，不提供任意工具执行入口）：
 *   - POST /v1/scenarios/tasks/{id}/messages  「继续修改」（新 revision，可选提交）；
 *   - POST /v1/scenarios/tasks/{id}/materials 纯文本材料（仅 draft）。
 */
const sessionState = { data: null, error: null, selected: null };

function shortSessionId(raw) {
  const value = String(raw || "");
  if (!value) return "（无 session_id）";
  const prefix = value.startsWith("session-") ? "session-" : "";
  const body = prefix ? value.slice(prefix.length) : value;
  return body ? `${prefix}${body.slice(0, 8)}…` : "（无 session_id）";
}

function sessionElapsed(item) {
  const value = Number(item && item.elapsed_s);
  return Number.isFinite(value) ? `${value.toFixed(1)}s` : "—";
}

function sessionItems() {
  return (sessionState.data && sessionState.data.items) || [];
}

async function loadTaskSessions() {
  if (!state.taskId) return;
  try {
    sessionState.data = await api(`/v1/scenarios/tasks/${encodeURIComponent(state.taskId)}/sessions`);
    sessionState.error = null;
  } catch (err) {
    sessionState.data = null;
    sessionState.error = err.message || String(err);
  }
  const items = sessionItems();
  if (!items.some((item) => item.label === sessionState.selected)) {
    sessionState.selected = items.length ? items[0].label : null;
  }
}

function selectedSession() {
  const items = sessionItems();
  return items.find((item) => item.label === sessionState.selected) || items[0] || null;
}

function sessionRequestHtml(item) {
  const rows = [
    ["session_id", esc(item.session_id || "—")],
    ["阶段", esc(item.stage || "—")],
    ["目标版本", item.target_revision == null ? "—" : `r${esc(item.target_revision)}`],
    ["本轮指令", item.instruction ? `<span class="session-instruction">${esc(item.instruction)}</span>` : "—"],
    ["材料", (item.material_doc_ids || []).length ? esc((item.material_doc_ids || []).join("、")) : "—"],
    ["开始", esc(item.started_at || "—")],
  ];
  return rows.map(([key, value]) => `<dt>${esc(key)}</dt><dd>${value}</dd>`).join("");
}

function sessionFilesHtml(item) {
  const rows = [];
  const developerView = new URLSearchParams(location.search).get("dev") === "1";
  for (const file of (developerView ? item.evidence_files || [] : [])) {
    rows.push(`<div class="file-row"><code>${esc(file.name)}</code><span class="muted">${esc(String(file.size))} B</span></div>`);
  }
  const task = state.task || {};
  if (task.final_artifact && task.final_artifact.path && task.final_artifact.origin_dsh_session_id === item.session_id) {
    rows.push(`<div class="file-row"><code>final.md</code><span class="muted">${esc(task.final_artifact.path)}</span></div>`);
  }
  for (const rev of (task.revisions || []).filter(row => row.origin_dsh_session_id === item.session_id).sort((a, b) => b.revision - a.revision)) {
    if (!rev.artifact_path) continue;
    rows.push(`<div class="file-row"><code>r${esc(rev.revision)} draft.md</code><span class="muted">${esc(rev.artifact_path)}</span></div>`);
  }
  if (!rows.length) return `<div class="muted">没有证据文件（夹具/直连路径不产生会话目录）。</div>`;
  return rows.join("");
}

function sessionEventsHtml(item) {
  const events = item.event_items || [];
  if (!events.length) {
    return `（本会话没有可读的 events.jsonl 事件；或事件在证据目录里不可读）`;
  }
  const lines = events.map((event, index) => {
    const parts = [`#${index + 1}`, `[${event.type || "event"}]`];
    if (event.tool) parts.push(String(event.tool));
    if (event.status) parts.push(`status=${event.status}`);
    const head = parts.join(" ");
    return event.text ? `${head} · ${event.text}` : head;
  });
  if (item.event_items_truncated) lines.push("…（事件流已截断，只显示前 200 条；完整 events.jsonl 见证据目录）");
  return lines.join("\n");
}

function renderSessionPanel() {
  const card = $("#session-card");
  if (!card) return;
  const data = sessionState.data;
  const summary = $("#session-summary");
  const list = $("#session-list");
  const alertBox = $("#session-alert");
  const dev = $("#session-dev");
  if (dev && !dev.firstChild && new URLSearchParams(location.search).get("dev") === "1") {
    dev.appendChild($("#session-events-template").content.cloneNode(true));
    dev.classList.remove("hidden");
  }
  const events = $("#session-events");
  const requestBox = $("#session-request");
  const filesBox = $("#session-files");
  const task = state.task || {};
  const stateName = String(task.state || "");

  // 「继续修改」/材料按钮按状态机提示（禁用只是提示，服务端仍会 409/403 兜底）
  const canMessage = ["draft", "rejected", "final"].includes(stateName);
  const canMaterial = stateName === "draft";
  const sendBtn = $("#message-send");
  if (sendBtn) {
    sendBtn.disabled = !canMessage;
    sendBtn.title = canMessage
      ? "把指令交给 AI，起一个新 revision"
      : `当前状态 ${stateName} 不能继续修改：须先由审核人批准/驳回（或等超时），系统不绕过人审`;
  }
  const matBtn = $("#material-add");
  if (matBtn) {
    matBtn.disabled = !canMaterial;
    matBtn.title = canMaterial ? "加入一篇纯文本材料" : "只有草稿（draft）能加材料";
  }
  const sendStatus = $("#message-status");
  if (sendStatus && !sendStatus.textContent && !canMessage) {
    sendStatus.textContent = `当前状态 ${stateName}：继续修改需先完成人审（批准/驳回/超时）。`;
  }
  const matStatus = $("#material-status");
  if (matStatus && !matStatus.textContent && !canMaterial) {
    matStatus.textContent = canMaterial ? "" : "只有草稿（draft）能加材料。";
  }

  if (sessionState.error) {
    if (summary) summary.textContent = `会话证据加载失败：${sessionState.error}`;
  }

  const items = sessionItems();
  const item = selectedSession();
  const total = Number((data && data.total) || 0);
  if (summary) {
    if (!data) {
      summary.textContent = sessionState.error
        ? `会话证据加载失败：${sessionState.error}`
        : "加载中…";
    } else if (!item) {
      summary.textContent = "本任务没有 DSH 会话证据（夹具/直连路径不产生会话；任务状态与审计不受影响）。";
    } else {
      const status = item === items[0] && data.generation_status
        ? data.generation_status
        : (dshSessionFailed(item) ? "failed" : (item.exit_code === 0 ? "committed" : "unknown"));
      summary.innerHTML =
        `会话 ${esc(String(total))} 个 · 当前选中 ${esc(shortSessionId(item.session_id))} · ` +
        `阶段 ${esc(item.stage || "—")} · 耗时 ${esc(sessionElapsed(item))} · ` +
        `${esc(String(item.tool_calls == null ? "—" : item.tool_calls))} 次工具调用 · ` +
        `事件 ${esc(String(item.events == null ? "—" : item.events))} 条 · ` +
        `profile=${esc(item.profile || "—")} · 生成状态 <strong>${esc(status)}</strong>`;
    }
  }
  if (alertBox) {
    if (item && dshSessionFailed(item)) {
      const why = item.launch_error
        || (item.timed_out ? "timed_out=true" : `exit_code=${item.exit_code}`);
      const stderr = item.stderr_tail
        ? `<pre class="light">${esc(item.stderr_tail)}</pre>`
        : "";
      alertBox.classList.remove("hidden");
      alertBox.innerHTML = `<strong>DSH 会话失败：${esc(String(why))}</strong>（已写入的版本可在版本历史中核对）${stderr}`;
    } else {
      alertBox.classList.add("hidden");
      alertBox.innerHTML = "";
    }
  }
  if (list) {
    list.innerHTML = "";
    if (!items.length) {
      const empty = document.createElement("div");
      empty.className = "muted";
      empty.textContent = data ? "没有会话。" : "—";
      list.appendChild(empty);
    }
    for (const row of items) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = `session-item${row.label === sessionState.selected ? " active" : ""}`;
      const failed = dshSessionFailed(row);
      button.innerHTML = `<span class="sid">${esc(shortSessionId(row.session_id))}</span>
        <span class="meta">${esc(row.stage || "—")} · ${esc(sessionElapsed(row))} · ${esc(String(row.tool_calls == null ? "—" : row.tool_calls))} 次工具调用 · ${esc(row.started_at || "—")}${failed ? ` · <span class="fail">失败 exit_code=${esc(String(row.exit_code))}</span>` : ""}</span>`;
      button.addEventListener("click", () => {
        sessionState.selected = row.label;
        renderSessionPanel();
      });
      list.appendChild(button);
    }
  }
  if (events) events.textContent = item ? sessionEventsHtml(item) : "（未选择会话）";
  if (requestBox) requestBox.innerHTML = item ? sessionRequestHtml(item) : "";
  if (filesBox) filesBox.innerHTML = item ? sessionFilesHtml(item) : "";

  renderMaterialList();
}

function renderMaterialList() {
  const host = $("#material-list");
  if (!host) return;
  const materials = (state.task && state.task.materials) || [];
  const limits = (state.task && state.task.material_limits) || {};
  const max = limits.max_files == null ? 3 : limits.max_files;
  let html = `<div class="muted">材料 ${esc(String(materials.length))}/${esc(String(max))} 篇` +
    `（每篇 ≤${esc(String(limits.max_chars == null ? 8000 : limits.max_chars))} 字；` +
    `类型 ${esc((limits.extensions || []).join(" "))}）</div>`;
  if (!materials.length) {
    html += `<div class="muted">还没有材料；AI 只能依据要素表起草。</div>`;
  }
  for (const material of materials) {
    html += `<div class="material-row"><code>${esc(material.doc_id)}</code>
      <span>${esc(material.name)}</span>
      <span class="muted">${esc(String(material.chars))} 字</span></div>`;
  }
  host.innerHTML = html;
}

function addSourceUpdates(panel, task, refs) {
  if (task.created_by !== state.me?.user_id || !refs.some(ref=>ref.doc_id.startsWith("lib-"))) return;
  const button=document.createElement("button"), host=document.createElement("div");
  button.textContent="检查材料新版"; panel.append(button,host);
  async function refresh() {
    const {items}=await api("/v1/library");
    if(!panel.isConnected)return;
    host.replaceChildren();
    for(const ref of refs) {
      const match=/^lib-([0-9a-f]+)-v(\d+)$/.exec(ref.doc_id);
      const item=match && items.find(i=>i.id===match[1]);
      if(!item || item.current<=Number(match[2]))continue;
      const line=document.createElement("div");
      const summary=document.createElement("summary"), details=document.createElement("details"), preview=document.createElement("pre");
      summary.textContent=`${ref.title} 已有 v${item.current}，查看新版原文（当前 v${match[2]}）`;
      details.append(summary,preview);
      details.ontoggle=async()=>{if(details.open && !preview.textContent)try{
        const data=await api(`/v1/library/${item.id}/versions/${item.current}/text`);
        preview.textContent=data.text;
      }catch(e){preview.textContent=e.message;}};
      line.append(details);
      if(["draft","rejected"].includes(task.state)){
        const adopt=document.createElement("button");adopt.textContent="采用新版并重新校验";
        adopt.onclick=async()=>{try{
          if(state.edit)throw new Error("正文尚未保存，请先保存当前编辑，再采用材料新版");
          await api(`/v1/scenarios/tasks/${encodeURIComponent(task.id)}/library/${item.id}/adopt?expected_revision=${task.current_revision}&version=${item.current}`,{method:"POST"});
          await loadTask();
        }catch(e){toast(e.message,true);}};
        line.append(adopt);
      }
      host.append(line);
    }
    if(!host.children.length)host.textContent="当前所用材料没有新版";
  }
  button.onclick=()=>refresh().catch(e=>toast(e.message,true));
  button.onclick();
}

function setStatus(selector, text) {
  const node = $(selector);
  if (node) node.textContent = text || "";
}

async function sendMessage() {
  const node = $("#message-instruction");
  const instruction = String((node && node.value) || "").trim();
  if (!instruction) { toast("请先写要继续修改的指令", true); return; }
  const submitBox = $("#message-submit");
  const submit = Boolean(submitBox && submitBox.checked);
  const button = $("#message-send");
  if (button) button.disabled = true;
  setStatus("#message-status", "AI 正在按指令改稿（DSH 会话，通常 15–60 s）…");
  try {
    const data = await api(`/v1/scenarios/tasks/${encodeURIComponent(state.taskId)}/messages`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ instruction, submit }),
    });
    if (node) node.value = "";
    if (submitBox) submitBox.checked = false;
    setStatus(
      "#message-status",
      `已生成 r${data.revision}（${data.state}）· 会话 ${shortSessionId(data.session_id)}${data.review_id ? ` · 审批单 ${data.review_id}` : ""}`,
    );
    if (data.submission_error) {
      setStatus("#message-status", `已保存 r${data.revision}，提交受阻。${data.submission_error}`);
      toast("修订已保存，请查看提交受阻原因。", true);
    } else {
      toast(`已继续修改：r${data.revision} → ${data.state}`);
    }
    await loadTask();
  } catch (err) {
    setStatus("#message-status", `失败：${err.message}`);
    toast(`继续修改失败：${err.message}`, true);
  } finally {
    if (button) button.disabled = false;
  }
}

async function addMaterial() {
  const nameNode = $("#material-name");
  const textNode = $("#material-text");
  const name = String((nameNode && nameNode.value) || "").trim();
  const text = String((textNode && textNode.value) || "");
  if (!name || !text.trim()) { toast("请填写材料文件名与正文", true); return; }
  const button = $("#material-add");
  if (button) button.disabled = true;
  setStatus("#material-status", "正在加入材料…");
  try {
    const data = await api(`/v1/scenarios/tasks/${encodeURIComponent(state.taskId)}/materials`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, text }),
    });
    if (nameNode) nameNode.value = "";
    if (textNode) textNode.value = "";
    const limits = data.limits || {};
    setStatus("#material-status", `已加入 ${data.doc_id}（${data.total}/${limits.max_files == null ? 3 : limits.max_files} 篇）`);
    toast(`已加入材料 ${data.doc_id}`);
    await loadTask();
  } catch (err) {
    setStatus("#material-status", `失败：${err.message}`);
    toast(`加材料失败：${err.message}`, true);
  } finally {
    if (button) button.disabled = false;
    renderSessionPanel();
  }
}

function bindSessionPanel() {
  const send = $("#message-send");
  if (send) send.addEventListener("click", sendMessage);
  const add = $("#material-add");
  if (add) add.addEventListener("click", addMaterial);
}

function renderHead() {
  const t = state.task;
  const rows = [
    ["任务", esc(t.id)],
    ["标题", esc(t.title)],
    ["场景", `${esc(t.scenario_name || t.scenario)}（${esc(t.scenario_key)}）`],
    ["状态", badge(t.state)],
    ["当前版本", `r${esc(t.current_revision)}`],
    ["最终版本", t.final_revision ? `r${esc(t.final_revision)}` : "—"],
    ["起草人", esc(t.created_by)],
    ["审核截止", esc(t.due_at || "—")],
    ["生成器", esc((t.generator && (t.generator.kind === "fixture" ? "夹具生成器（mock）" : (t.generator.model || t.generator.kind))) || "—")],
    ["控制面任务", esc((t.control && t.control.status) || "—")],
    ["最终产物", t.final_artifact ? esc(t.final_artifact.path) : "—"],
  ];
  const dshSessions = dshSessionsFor(t.id);
  if (dshSessions.length) rows.push(["DSH 证据", dshEvidenceHtml(dshSessions[0], dshSessions.length)]);
  $("#task-head").innerHTML = rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("");
}

function renderActions() {
  const t = state.task;
  const me = state.me || {};
  const allowed = t.allowed_actions || [];
  const isCreator = me.user_id === t.created_by;
  const isReviewer = isReviewerRole();
  const pending = t.pending_review;
  const buttons = [];
  if (t.scenario_key === "S2" && t.state === "final") buttons.push('<button data-action="download-final">下载定稿 Word</button>');
  if (isCreator && allowed.includes("submit")) buttons.push(`<button class="primary" data-action="submit">提交审核</button>`);
  if (isCreator && allowed.includes("revise")) {
    const label = t.state === "final" ? "基于定稿新建修订" : "按驳回意见重新生成";
    buttons.push(`<button data-action="revise">${label}</button>`);
    if (t.scenario_key === "S2") buttons.push(`<button data-action="revise-manual">手工修订</button>`);
  }
  if (isCreator && allowed.includes("restore") && (t.revisions || []).length > 1) buttons.push(`<button data-action="restore">回退到更早版本</button>`);
  if (isCreator && allowed.includes("finalize") && t.state !== "final") buttons.push(`<button class="primary" data-action="finalize">定稿</button>`);
  if (isReviewer && t.state === "pending_review" && pending) {
    if (state.displayedReview !== pending.id || state.tab !== "content") {
      buttons.push('<button data-action="pending-version">查看本次送审版本</button>');
    } else if (pending.submitter_id === me.user_id) {
      buttons.push(`<span class="hint">不能审批自己提交的任务（服务端会 403 self_review_denied）</span>`);
    } else {
      if (t.scenario_key === "S3") {
        const decisions = t.head?.output?.decisions || [];
        decisions.forEach((entry, index) => buttons.push(
          `<label><input type="checkbox" data-decision="${index + 1}">确认决议 ${index + 1}：${esc(entry.text || entry)}</label>`
        ));
      }
      buttons.push(`<button class="primary" data-action="approve">批准</button>`);
      buttons.push(`<button class="danger" data-action="reject">驳回</button>`);
    }
  }
  $("#actions").innerHTML = buttons.join("");
  for (const btn of $$("#actions [data-action]")) btn.addEventListener("click", onAction);
}

async function onAction(event) {
  const action = event.currentTarget.dataset.action;
  const t = state.task;
  const status = $("#action-status");
  if(state.edit) {
    const message="正文尚未保存，请在正文页点击“保存为新草稿”，再操作当前版本";
    status.textContent=message; toast(message,true); return;
  }
  try {
    if (action === "download-final") {
      const title = (t.head.content || "公文").trim().split("\n")[0].replace(/^#+\s*/,"");
      await downloadAttachment(`/v1/scenarios/tasks/${encodeURIComponent(t.id)}/final.docx`,title+".docx");
      return;
    }
    if (action === "pending-version") {
      activateTab("content");
      await renderContentTab(t.pending_review.revision);
      return;
    }
    if (action === "submit") {
      await api(`/v1/scenarios/tasks/${encodeURIComponent(t.id)}/submit`, { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({expected_revision:t.current_revision}) });
      toast("已提交审核");
    } else if (action === "revise") {
      await api(`/v1/scenarios/tasks/${encodeURIComponent(t.id)}/revise`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ mode: "regenerate" }),
      });
      toast("已生成新版本");
    } else if (action === "revise-manual") {
      activateTab("content");
      await renderContentTab(t.current_revision);
      $("#manual-content")?.focus();
      return;
    } else if (action === "restore") {
      const options = (t.revisions || []).filter((r) => r.revision < t.current_revision).map((r) => `r${r.revision}`).join(", ");
      const raw = window.prompt(`回退到哪个版本？可选：${options}`, `r${Math.max(1, t.current_revision - 1)}`);
      if (raw == null) return;
      const revision = parseInt(String(raw).replace(/^r/i, ""), 10);
      if (!Number.isInteger(revision)) { toast("版本号无效", true); return; }
      await api(`/v1/scenarios/tasks/${encodeURIComponent(t.id)}/restore`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ revision }),
      });
      toast("已回退并生成新版本");
    } else if (action === "finalize") {
      await api(`/v1/scenarios/tasks/${encodeURIComponent(t.id)}/finalize`, { method: "POST" });
      toast("已定稿");
    } else if (action === "approve") {
      const body = { decision: "approve" };
      if (t.scenario_key === "S3") {
        body.confirmed_decisions = Array.from($$("#actions [data-decision]:checked"), el => Number(el.dataset.decision));
      }
      await api(`/v1/scenarios/reviews/${encodeURIComponent(t.pending_review.id)}/decide`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
      });
      toast("已批准");
    } else if (action === "reject") {
      openRejectDialog();
      return;
    }
    if (status) {
      const issues = t.state === "draft" && t.scenario_key === "S2"
        ? (t.head?.validation?.issues || []) : [];
      status.textContent = issues.length
        ? `草稿已保存。请补充或核对：${issues.map(issue => issue.message).join("；")}`
        : "";
    }
    await loadTask();
  } catch (err) {
    toast(err.message || String(err), true);
    if (status) status.textContent = err.message || String(err);
  }
}

function openRejectDialog() {
  const select = $("#reject-code");
  select.innerHTML = "";
  for (const code of (state.meta && state.meta.reason_codes) || []) {
    const opt = document.createElement("option");
    opt.value = code;
    opt.textContent = code;
    select.appendChild(opt);
  }
  $("#reject-text").value = "";
  $("#reject-dialog").dataset.reviewId = state.task.pending_review.id;
  $("#reject-dialog").showModal();
}

async function confirmReject() {
  const code = $("#reject-code").value;
  const text = $("#reject-text").value.trim();
  if (code === "其他" && !text) { toast("选择“其他”时必须填写说明", true); return; }
  try {
    await api(`/v1/scenarios/reviews/${encodeURIComponent($("#reject-dialog").dataset.reviewId)}/decide`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision: "reject", reason_code: code, reason_text: text }),
    });
    $("#reject-dialog").close();
    toast("已驳回");
    await loadTask();
  } catch (err) {
    toast(err.message || String(err), true);
  }
}

function renderRevisions() {
  const t = state.task;
  const tbody = $("#revisions-table tbody");
  tbody.innerHTML = "";
  const me = state.me || {};
  const canRestore = me.user_id === t.created_by && ["draft", "rejected"].includes(t.state);
  const revisions = (t.revisions || []).slice().sort((a, b) => b.revision - a.revision);
  for (const rev of revisions) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>r${esc(rev.revision)}</td>
      <td>${rev.parent_revision == null ? "—" : `r${esc(rev.parent_revision)}`}</td>
      <td>${esc(rev.source)}</td>
      <td class="muted">${esc(rev.content_digest)}</td>
      <td>${esc(rev.created_by)}</td>
      <td class="muted">${esc(rev.created_at)}</td>
      <td></td>`;
    const td = tr.querySelector("td:last-child");
    const view = document.createElement("button");
    view.className = "secondary";
    view.textContent = "查看";
    view.addEventListener("click", () => { activateTab("content"); renderContentTab(rev.revision); });
    td.appendChild(view);
    if (rev.origin_dsh_session_id) {
      const session = sessionItems().find(item => item.session_id === rev.origin_dsh_session_id);
      const link = document.createElement(session ? "button" : "span");
      link.textContent = rev.dsh_session_id ? "起草会话" : `来源 r${rev.origin_revision} 会话`;
      link.title = rev.origin_dsh_session_id;
      if (session) {
        link.type = "button";
        link.className = "secondary";
        link.addEventListener("click", () => {
          sessionState.selected = session.label;
          renderSessionPanel();
          $("#session-card").scrollIntoView();
        });
      }
      td.appendChild(link);
    }
    if (canRestore && rev.revision < t.current_revision) {
      const restore = document.createElement("button");
      restore.className = "secondary";
      restore.style.marginLeft = "6px";
      restore.textContent = "回退到此版";
      restore.addEventListener("click", () => restoreTo(rev.revision));
      td.appendChild(restore);
    }
    tbody.appendChild(tr);
  }
}

async function restoreTo(revision) {
  try {
    await api(`/v1/scenarios/tasks/${encodeURIComponent(state.task.id)}/restore`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ revision }),
    });
    toast(`已回退到 r${revision}`);
    await loadTask();
  } catch (err) {
    toast(err.message || String(err), true);
  }
}

function renderReviews() {
  const t = state.task;
  const tbody = $("#reviews-table tbody");
  tbody.innerHTML = "";
  for (const row of t.reviews || []) {
    const tr = document.createElement("tr");
    tr.innerHTML = `<td>${esc(row.id)}</td>
      <td>r${esc(row.revision)}</td>
      <td>${esc(row.action)}</td>
      <td>${esc(row.submitter_id)}</td>
      <td>${esc(row.reviewer_id || "—")}</td>
      <td>${esc(row.reason_code || "—")} ${esc(row.reason_text || "")}</td>
      <td class="muted">${esc(row.decided_at || "—")}</td>`;
    tbody.appendChild(tr);
  }
}

async function renderContentTab(revision) {
  const t = state.task;
  const host = $("#tab-content");
  const revisions = (t.revisions || []).slice().sort((a, b) => b.revision - a.revision);
  const target = revision || state.viewRevision || t.current_revision;
  state.viewRevision = target;
  state.displayedReview = null;
  renderActions();
  host.innerHTML = `<div class="row">
      <label class="field" style="margin:0"><span>版本</span>
        <select id="revision-select">${revisions.map((r) => `<option value="${r.revision}" ${r.revision === target ? "selected" : ""}>r${r.revision} · ${esc(r.source)}</option>`).join("")}</select>
      </label>
      <span class="hint">历史版本可查看正文和当时采用的材料。</span>
    </div>
    <div class="document-workspace"><pre id="content-pre" class="light">加载中…</pre></div>`;
  $("#revision-select").addEventListener("change", (ev) => renderContentTab(Number(ev.target.value)));
  try {
    let data;
    if (target === t.current_revision && t.head && t.head.content) {
      data = t.head;
    } else {
      data = await api(`/v1/scenarios/tasks/${encodeURIComponent(t.id)}/revisions/${target}`);
    }
    const pre = $("#content-pre");
    if (pre) {
      if (state.viewRevision !== target || state.task !== t) return;
      pre.textContent = data.content || "";
      state.displayedReview = target === t.pending_review?.revision ? t.pending_review.id : null;
      renderActions();
      if (t.scenario_key === "S2") {
        const panel = document.createElement("section");
        const refs = data.input_snapshot?.references;
        panel.innerHTML = `<h3>r${esc(target)} 采用的依据</h3>` + (refs ? refs.map(ref =>
          `<details><summary>${esc(ref.doc_id)} · ${esc(ref.title)}</summary><pre class="light">${esc(ref.text)}</pre></details>`
        ).join("") || "本版本未选材料" : "历史版本未记录材料快照") +
          "<h3>审核检查单</h3>" + ["标题、主送、落款和日期完整","要素及联系方式齐全","逐项核对依据原文","核对事实和口径","文种使用规范"].map(x =>
            `<label class="review-check"><input type="checkbox"> ${x}</label>`).join("");
        for (const [i,ref] of (refs || []).entries()) {
          if(!/^lib-[a-f0-9]{24}-v[0-9]+$/.test(ref.doc_id))continue;
          const btn=document.createElement("button");
          btn.textContent="下载此版原件";
          btn.onclick=()=>downloadAttachment(`/v1/scenarios/tasks/${encodeURIComponent(t.id)}/revisions/${target}/sources/${ref.doc_id}`).catch(e=>toast(e.message,true));
          panel.querySelectorAll("details")[i].append(btn);
        }
        panel.className="document-sources";
        pre.after(panel);
        if(target===t.current_revision)addSourceUpdates(panel,t,refs || []);
        if (target === t.current_revision && state.me?.user_id === t.created_by && t.allowed_actions.includes("revise")) {
          const form = document.createElement("div");
          form.innerHTML = '<label class="field"><span>修订正文</span><textarea id="manual-content" rows="14"></textarea></label><button type="button">保存为新草稿</button>';
          pre.replaceWith(form);
          const editor = form.querySelector("textarea");
          const original = data.content || "";
          editor.value = state.edit?.revision === target ? state.edit.text : original;
          editor.oninput=()=>{state.edit = editor.value===original ? null : {revision:target,text:editor.value};};

          form.querySelector("button").onclick = async ev => {
            const button = ev.currentTarget;
            button.disabled = true;
            try {
              await api(`/v1/scenarios/tasks/${encodeURIComponent(t.id)}/revise`, {method:"POST",
                headers:{"Content-Type":"application/json"}, body:JSON.stringify({mode:"manual", content:editor.value, expected_revision:target})});
              state.edit=null;
              await loadTask();
              toast("已保存新版本");
            } catch (err) { toast(err.message,true); } finally { button.disabled = false; }
          };
        }
      }
      const note = document.createElement("div");
      note.className = "evidence-note";
      note.textContent = `版本 r${target} · artifact=${data.artifact_path || "—"} · validation.ok=${Boolean(data.validation && data.validation.ok)}`;
      if (t.scenario_key === "S2") {
        for (const issue of data.validation?.issues || []) {
          const reason = document.createElement("div");
          reason.textContent = issue.message;
          note.append(reason);
        }
      }
      host.append(note);
    }
  } catch (err) {
    const pre = $("#content-pre");
    if (pre) pre.textContent = `加载失败：${err.message}`;
  }
}

function renderValidationTab() {
  const t = state.task;
  $("#tab-content").innerHTML = `<div class="hint">确定性校验（程序）+ 结构化输出；S1 的引用逐字核验也在 output.citation_check。</div>
    <pre class="light">${esc(JSON.stringify({ validation: t.validation, head_validation: t.head && t.head.validation, output: t.head && t.head.output }, null, 2))}</pre>`;
}

function renderCitationsTab() {
  const t = state.task;
  const output = (t.head && t.head.output) || {};
  const citations = output.citations || [];
  const check = output.citation_check || {};
  const per = check.per_citation || [];
  let html = `<div class="hint">S1 批准门禁：每条 quote 必须在指定文档逐字命中（忽略空白差异），否则 approve 返回 409 citation_check_failed。</div>`;
  if (output.refused) html += `<p>模型判定不可答：${esc(output.refusal_reason || "未说明")}</p>`;
  if (!citations.length) {
    html += `<p class="muted">无引用（拒答或未抽取）。</p>`;
  } else {
    html += `<table><thead><tr><th>doc_id</th><th>条号</th><th>quote</th><th>逐字命中</th><th>条号存在</th></tr></thead><tbody>`;
    citations.forEach((cite, index) => {
      const row = per[index] || {};
      html += `<tr><td>${esc(cite.doc_id)}</td><td>${esc(cite.article)}</td><td>${esc(cite.quote)}</td>
        <td>${row.quote_found ? "✓" : "✗"}</td><td>${row.article_found ? "✓" : "✗"}</td></tr>`;
    });
    html += `</tbody></table>`;
  }
  html += `<div class="evidence-note">citation_check.ok = ${esc(String(check.ok))}${check.reason ? ` · ${esc(check.reason)}` : ""}</div>`;
  $("#tab-content").innerHTML = html;
}

function renderDiffTab() {
  const t = state.task;
  const head = t.current_revision || 1;
  const from = Math.max(1, head - 1);
  $("#tab-content").innerHTML = `<div class="row">
      <label class="field" style="margin:0"><span>from</span><input id="diff-from" type="number" min="1" value="${from}" style="width:90px"></label>
      <label class="field" style="margin:0"><span>to</span><input id="diff-to" type="number" min="1" value="${head}" style="width:90px"></label>
      <button id="diff-run" class="primary">比较</button>
      <span class="hint">统一 diff；正文以只读呈现。</span>
    </div>
    <pre id="diff-pre" class="light">点击“比较”。</pre>`;
  $("#diff-run").addEventListener("click", runDiff);
}

async function runDiff() {
  const t = state.task;
  const from = Number($("#diff-from").value);
  const to = Number($("#diff-to").value);
  const pre = $("#diff-pre");
  pre.textContent = "加载中…";
  try {
    const data = await api(`/v1/scenarios/tasks/${encodeURIComponent(t.id)}/diff?from=${from}&to=${to}`);
    pre.textContent = `+${data.stats.added} / -${data.stats.removed}\n\n${data.unified || "（无差异）"}`;
  } catch (err) {
    pre.textContent = `加载失败：${err.message}`;
  }
}

async function loadTrajectory() {
  const host = $("#tab-content");
  host.innerHTML = `<div class="hint">加载轨迹…</div>`;
  try {
    const raw = await fetchRaw(`/v1/tasks/${encodeURIComponent(state.task.id)}/trajectory`);
    const rows = raw.text.split("\n").filter(Boolean).map((line) => { try { return JSON.parse(line); } catch { return null; } }).filter(Boolean);
    let html = `<div class="hint">TrajectoryRecord：kind=tool_call 只属于网关工具调用；review/revision 是人审/版本动作。</div>`;
    html += `<table><thead><tr><th>kind</th><th>tool</th><th>step</th><th>verdict</th><th>args_digest</th><th>result_digest</th></tr></thead><tbody>`;
    for (const row of rows) {
      html += `<tr><td>${esc(row.kind)}</td><td>${esc(row.tool)}</td><td>${esc(row.step)}</td><td>${esc(row.verdict)}</td>
        <td class="muted">${esc(row.args_digest)}</td><td class="muted">${esc(row.result_digest || "")}</td></tr>`;
    }
    html += `</tbody></table>`;
    host.innerHTML = html;
  } catch (err) {
    host.innerHTML = `<p class="muted">加载失败：${esc(err.message)}</p>`;
  }
}

async function loadAudit() {
  const host = $("#tab-content");
  host.innerHTML = `<div class="hint">加载审计…</div>`;
  try {
    const [gov, review] = await Promise.all([
      fetchRaw(`/v1/audit/export?task_id=${encodeURIComponent(state.task.id)}`),
      fetchRaw(`/v1/scenarios/audit?task_id=${encodeURIComponent(state.task.id)}`),
    ]);
    const ok = review.headers.get("X-Chain-Ok");
    host.innerHTML = `<div class="hint">control 链：工具/审批（gov_harness，/v1/audit/export）；review 链：人审（/v1/scenarios/audit，X-Chain-Ok=${esc(ok)}）。两条链分别验哈希。</div>
      <h3 style="font-size:14px">control 链</h3><pre class="light">${esc(gov.text || "（空）")}</pre>
      <h3 style="font-size:14px">review 链</h3><pre class="light">${esc(review.text || "（空）")}</pre>`;
  } catch (err) {
    host.innerHTML = `<p class="muted">加载失败：${esc(err.message)}</p>`;
  }
}

function renderEventsTab() {
  $("#tab-content").innerHTML = `<div class="row">
      <button id="events-start" class="primary">连接实时事件</button>
      <button id="events-stop">断开</button>
      <span class="hint">SSE 用 fetch 流读取（带 Authorization 头）；服务端支持 Last-Event-ID。</span>
    </div>
    <pre id="events-log" class="light">（未连接）</pre>`;
  $("#events-start").addEventListener("click", startEvents);
  $("#events-stop").addEventListener("click", stopEvents);
}

function appendLog(node, line) {
  if (!node) return;
  node.textContent = `${node.textContent === "（未连接）" ? "" : node.textContent}${line}\n`;
  node.scrollTop = node.scrollHeight;
}

function scheduleReload() {
  if (state.reloadTimer) clearTimeout(state.reloadTimer);
  state.reloadTimer = setTimeout(() => { loadTask().catch(() => {}); }, 400);
}

function handleSseFrame(frame, log) {
  let event = "message";
  let data = "";
  for (const line of frame.split("\n")) {
    if (line.startsWith("event: ")) event = line.slice(7);
    else if (line.startsWith("data: ")) data += line.slice(6);
  }
  appendLog(log, `[${event}] ${data}`);
  if (event.startsWith("review.") || event === "revision.created" || event === "revision.restored" || event === "task.finalized") {
    scheduleReload();
  }
}

async function startEvents() {
  stopEvents();
  const log = $("#events-log");
  if (!log) return;
  log.textContent = "";
  const controller = new AbortController();
  state.eventsAbort = controller;
  try {
    const resp = await fetch(`/v1/scenarios/tasks/${encodeURIComponent(state.task.id)}/events?follow=1`, {
      headers: authHeaders(),
      signal: controller.signal,
    });
    if (!resp.ok) { appendLog(log, `HTTP ${resp.status}`); return; }
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let index;
      while ((index = buffer.indexOf("\n\n")) >= 0) {
        const frame = buffer.slice(0, index);
        buffer = buffer.slice(index + 2);
        handleSseFrame(frame, log);
      }
    }
    appendLog(log, "连接结束（event: end）");
  } catch (err) {
    if (err && err.name !== "AbortError") appendLog(log, `ERROR ${err.message || err}`);
  } finally {
    state.eventsAbort = null;
  }
}

function stopEvents() {
  if (state.eventsAbort) {
    state.eventsAbort.abort();
    state.eventsAbort = null;
  }
}

function renderTab() {
  const tab = state.tab;
  renderActions();
  if (tab === "events") { renderEventsTab(); return; }
  stopEvents();
  if (tab === "content") renderContentTab();
  else if (tab === "validation") renderValidationTab();
  else if (tab === "citations") renderCitationsTab();
  else if (tab === "diff") renderDiffTab();
  else if (tab === "trajectory") loadTrajectory();
  else if (tab === "audit") loadAudit();
}

async function loadTask() {
  if(state.edit)return;
  try {
    const [task] = await Promise.all([
      api(`/v1/scenarios/tasks/${encodeURIComponent(state.taskId)}`),
      loadDshSessions(),
      loadTaskSessions(),
    ]);
<<<<<<< current
    if(state.edit)return;
||||||| A
=======
    const firstLoad = !state.task;
>>>>>>> D
    state.task = task;
    const notice = task.interrupted_creation;
    if (notice && !$("#generation-interrupted")) {
      const warning = document.createElement("p");
      warning.id = "generation-interrupted";
      warning.setAttribute("role", "status");
      const saved = notice;
      warning.textContent = `生成异常（${saved.code}），已找回已保存的 r${saved.revision} 草稿。审核状态以任务记录为准。`;
      $("#task-head").before(warning);
    }
    const requested = Number(new URLSearchParams(location.search).get("recovered"));
    state.viewRevision = firstLoad && notice && requested === notice.revision
      ? requested : task.current_revision;
    renderHead();
    renderActions();
    renderRevisions();
    renderReviews();
    renderSessionPanel();
    if (state.tab !== "events") renderTab();
    const status = $("#action-status");
    if (status) status.textContent = "";
  } catch (err) {
    const head = $("#task-head");
    if (head) head.textContent = `加载失败：${err.message}`;
    toast(`加载任务失败：${err.message}`, true);
  }
}

function bindTabs() {
  for (const btn of $$("#tabs [data-tab]")) {
    btn.addEventListener("click", () => {
      const name = btn.dataset.tab;
      if (state.tab === "events" && name !== "events") stopEvents();
      activateTab(name);
      renderTab();
    });
  }
}

function bindDialog() {
  const dialog = $("#reject-dialog");
  if (!dialog) return;
  $("#reject-cancel").addEventListener("click", () => dialog.close());
  $("#reject-confirm").addEventListener("click", confirmReject);
}

/* 一键登录（E193，**仅本地演示**）：`http://127.0.0.1:<port>/#key=reviewer-key`
 * 打开即把该 key 写入 localStorage.gov_key 并当作当前身份，省掉手工切下拉框。
 * 生产环境禁用：URL 里的 key 会进历史记录 / 代理日志 / 截图。
 */
function applyKeyFromHash() {
  const hash = String(location.hash || "");
  const match = /(?:^#|&)key=([^&]+)/.exec(hash);
  if (!match) return false;
  let key = "";
  try {
    key = decodeURIComponent(match[1]);
  } catch {
    key = match[1];
  }
  key = String(key || "").trim();
  if (!key) return false;
  state.key = key;
  try {
    localStorage.setItem("gov_key", key);
  } catch {
    /* 隐私模式下 localStorage 可能不可用：本页仍然按 hash 里的身份工作 */
  }
  const select = $("#key-select");
  if (select) select.value = key;
  return true;
}

async function boot() {
  applyKeyFromHash();
  const select = $("#key-select");
  if (select) {
    select.value = state.key;
    select.addEventListener("change", () => {
      state.key = select.value;
      localStorage.setItem("gov_key", state.key);
      location.reload();
    });
  }
  window.addEventListener("beforeunload", ev=>{stopEvents();if(state.edit){ev.preventDefault();ev.returnValue="";}});
  if (document.body.dataset.timelinePage) {
    // 观测页只用 /obs/**（只读），不依赖 /v1/scenarios/meta 与登录态
    bindTimeline();
    await refreshTimeline();
    return;
  }
  try {
    await loadMeta();
  } catch (err) {
    toast(`加载 meta 失败：${err.message}`, true);
  }
  if (document.body.dataset.taskPage) {
    state.taskId = new URLSearchParams(location.search).get("id");
    if (!state.taskId) {
      $("#task-head").textContent = "缺少 task id：请从任务列表进入。";
      return;
    }
    bindTabs();
    bindDialog();
    bindSessionPanel();
    await loadTask();
  } else {
    bindIndex();
    await refreshIndex();
  }
}

document.addEventListener("DOMContentLoaded", boot);
