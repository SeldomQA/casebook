// Plan-scoped selection and polling for one shared-context Agent batch.
// Execution outcomes and writing a result to the plan are separate states.

(() => {
  const byId = id => document.getElementById(id);
  const dialog = byId("aiBatchDialog");
  const content = byId("aiBatchContent");
  const actions = byId("aiBatchActions");
  const status = byId("aiBatchStatus");
  const text = (en, zh) => state.language === "zh-CN" ? zh : en;
  const selected = new Map();
  const reviewMessages = new Map();
  let plan;
  let token;
  let batch;
  let timer;
  let session = 0;
  const storageKey = () => "casebook-ai-batch:" + state.currentRunId;
  const selectionKey = value => value.file_path + "#" + value.case_id;

  /** Recover the last batch for the selected plan, tolerating disabled local storage. */
  function latest() {
    try { return localStorage.getItem(storageKey()); } catch { return null; }
  }

  /** Persist batch identity per plan so a drawer can reconnect after reload. */
  function remember(id) {
    try { localStorage.setItem(storageKey(), id); } catch { }
  }

  /** Use the current AI token for mutations and surface server errors to the drawer. */
  async function request(path, body, headers = {}) {
    const response = await fetch(path, body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json", "X-Casebook-AI-Token": token, ...headers },
      body: JSON.stringify(body),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || response.statusText);
    return data;
  }

  /** Append Agent observations as text so evidence cannot inject HTML. */
  function paragraph(parent, value) {
    const node = document.createElement("p");
    node.textContent = value;
    parent.append(node);
  }

  /** Disable an action only while its request is pending and restore it on failure. */
  function button(parent, title, action, primary = false) {
    const control = document.createElement("button");
    control.type = "button";
    control.textContent = title;
    control.className = primary ? "primary-button" : "outline-button";
    control.onclick = async () => {
      control.disabled = true;
      try { await action(); } catch (error) { status.textContent = error.message; }
      finally { control.disabled = false; }
    };
    parent.append(control);
    return control;
  }

  /** Drop selections from a previous plan and synchronize visible row checkboxes. */
  function refreshSelection() {
    if (plan !== state.currentRunId) {
      selected.clear();
      plan = state.currentRunId;
    }
    const allowed = currentRunCaseKeys();
    for (const [key] of selected) if (allowed && !allowed.includes(key)) selected.delete(key);
    const active = state.currentRun?.run.status === "in_progress";
    for (const row of byId("caseRows").children) {
      let checkbox = row.querySelector(".ai-batch-checkbox");
      if (active && !checkbox) {
        checkbox = document.createElement("input");
        checkbox.type = "checkbox";
        checkbox.className = "ai-batch-checkbox";
        checkbox.onclick = event => event.stopPropagation();
        checkbox.onchange = () => {
          const value = { file_path: state.currentData.path, case_id: row.dataset.caseId };
          const key = selectionKey(value);
          if (checkbox.checked) selected.set(key, value);
          else selected.delete(key);
          refreshSelection();
        };
        row.querySelector(".case-id-cell").prepend(checkbox);
      }
      if (checkbox) {
        checkbox.hidden = !active;
        checkbox.setAttribute("aria-label", text("Select ", "选择 ") + row.dataset.caseId);
        checkbox.checked = selected.has(state.currentData.path + "#" + row.dataset.caseId);
      }
    }
    byId("aiBatchSelectAll").hidden = !active;
    byId("aiBatchSelectAll").textContent = text("Select all", "全选");
    byId("aiBatchOpen").hidden = !active;
    byId("aiBatchOpen").disabled = !selected.size;
    byId("aiBatchOpen").textContent = text("AI execution", "AI执行") + ` (${selected.size})`;
    byId("aiBatchLatest").hidden = !latest();
    byId("aiBatchLatest").textContent = text("Batch results", "批次结果");
  }

  new MutationObserver(refreshSelection).observe(byId("caseRows"), { childList: true });
  byId("languageToggle").addEventListener("change", refreshSelection);
  byId("aiBatchSelectAll").onclick = () => {
    const boxes = [...byId("caseRows").querySelectorAll(".ai-batch-checkbox")];
    const checked = boxes.some(box => !box.checked);
    for (const box of boxes) {
      box.checked = checked;
      box.dispatchEvent(new Event("change"));
    }
  };

  /** Load the AI token and reconnect to the remembered batch for the selected plan. */
  async function open() {
    clearTimeout(timer);
    session += 1;
    token = (await request("/api/ai/settings")).token;
    content.replaceChildren();
    actions.replaceChildren();
    status.textContent = "";
    byId("aiBatchTitle").textContent = text("AI execution", "AI执行");
    byId("aiBatchClose").setAttribute("aria-label", text("Close", "关闭"));
    dialog.showModal();
  }

  /** Preview shared inputs once before launching an idempotent Agent batch. */
  async function previewBatch(selection) {
    clearTimeout(timer);
    session += 1;
    status.textContent = text("Preview selection", "确认执行范围");
    try {
      content.replaceChildren();
      actions.replaceChildren();
      const preview = await request("/api/ai/batches/preview", selection);
      paragraph(content, text("One Agent session reads shared documents once, groups related checks, and saves a result for each case.",
        "一个 Agent 会话读取共享资料，按场景组织相关检查，分别保存每条用例的结果供复核。"));
      for (const item of preview.items) {
        const card = document.createElement("section");
        card.className = "ai-settings-card";
        paragraph(card, item.selection.case_id + " · " + item.preview.title);
        if (item.preview.browser_url) paragraph(card, item.preview.browser_url);
        if (item.preview.tool_id) paragraph(card, item.preview.tool_id);
        if (item.preview.effect === "write") paragraph(card, text("Changes test data", "会修改测试数据"));
        if (item.preview.browser_requires_empty) paragraph(card, text("The Agent will prepare case prerequisites", "Agent 将准备此用例的前置条件"));
        for (const doc of item.preview.context) paragraph(card, doc.path);

        content.append(card);
      }
      const key = crypto.randomUUID();
      button(actions, text("Start batch", "开始批量执行"), async () => {
        batch = await request("/api/ai/batches", { selection, inputs: preview.inputs }, { "Idempotency-Key": key });
        remember(batch.id);
        refreshSelection();
        renderBatch();
      }, true);
    } catch (error) { status.textContent = error.message; }
  }
  byId("aiBatchOpen").onclick = async () => {
    try {
      await open();
      await previewBatch({ run_id: state.currentRunId, cases: [...selected.values()] });
    } catch (error) { status.textContent = error.message; }
  };

  /** Localize execution outcomes independently of result-writing state. */
  function outcomeLabel(value) {
    return ({
      queued: text("Queued", "排队中"), running: text("Running", "执行中"),
      passed: text("Passed", "通过"), failed: text("Failed", "失败"), blocked: text("Blocked", "阻塞"),
      error: text("Error", "错误"), cancelled: text("Not executed", "未执行"),
      interrupted: text("Interrupted", "已中断")
    })[value] || text("No result", "暂无结果");
  }

  /** Prefer the actual candidate outcome over accepted/rejected review metadata. */
  function outcomeFor(item) {
    return item.record?.candidate?.status || item.state;
  }
  /** Render a styled status tag using text content rather than Agent-generated markup. */
  function badge(parent, value, label = outcomeLabel(value)) {
    const node = document.createElement("span");
    node.className = "ai-batch-tag ai-batch-tag--" + value;
    node.textContent = label;
    parent.append(node);
  }

  /** Show per-case outcomes and evidence while preserving expanded cards during polling. */
  function renderBatch() {
    clearTimeout(timer);
    const expanded = new Set([...content.querySelectorAll("details[open]")].map(node => node.dataset.key));
    content.replaceChildren();
    actions.replaceChildren();
    const done = batch.items.filter(item => !["queued", "running"].includes(item.state)).length;
    const outcomes = { queued: 0, running: 0, passed: 0, failed: 0, blocked: 0, error: 0, cancelled: 0, interrupted: 0 };
    for (const item of batch.items) {
      const outcome = outcomeFor(item);
      if (Object.hasOwn(outcomes, outcome)) outcomes[outcome] += 1;
    }
    const batchStates = {
      running: text("Running", "执行中"), completed: text("Batch finished", "批次已结束"),
      stopped: text("Stopped", "已停止后续执行"), interrupted: text("Interrupted", "执行已中断")
    };
    status.replaceChildren();
    const count = document.createElement("span");
    count.textContent = text("Processed", "已处理") + ` ${done} / ${batch.items.length}`;
    status.append(count);
    badge(status, batch.state === "running" ? "running" : "neutral", batchStates[batch.state] || batch.state);
    const totals = document.createElement("div");
    totals.className = "ai-batch-totals";
    totals.setAttribute("aria-label", text("Execution results summary", "执行结果汇总"));
    for (const [outcome, count] of Object.entries(outcomes)) {
      if (count || ["passed", "failed", "blocked", "error"].includes(outcome)) {
        badge(totals, outcome, outcomeLabel(outcome) + " " + count);
      }
    }
    content.append(totals);
    if (batch.error) paragraph(content, batch.error);
    if (batch.context_stats) {
      const stats = batch.context_stats;
      paragraph(content, text("Shared context", "共享上下文") + ` · ${stats.unique_documents} `
        + text("documents", "份资料") + ` · ${stats.agent_sessions} ` + text("Agent session", "个 Agent 会话"));
    }
    const existing = batch.items.filter(item => item.existing_candidate).length;
    if (existing) paragraph(content, text(`${existing} existing results are shown below; these cases were not rerun in this batch.`,
      `${existing} 条展示的是已有候选，本批未重新执行这些用例。`));
    if (batch.progress?.length) paragraph(content, batch.progress.at(-1).note);
    if (batch.token_usage) {
      paragraph(content, text("Token usage", "Token 用量") + ` · ${text("Input", "输入")} ${batch.token_usage.input_tokens ?? "—"}`
        + ` · ${text("Output", "输出")} ${batch.token_usage.output_tokens ?? "—"}`);
    }
    batch.items.forEach(item => {
      const card = document.createElement("details");
      card.className = "ai-settings-card ai-batch-case";
      card.dataset.key = selectionKey(item.selection);
      card.open = expanded.has(card.dataset.key);
      const heading = document.createElement("summary");
      const title = document.createElement("span");
      title.className = "ai-batch-case-title";
      title.textContent = `${item.selection.case_id} · ${item.preview.title}`;
      const outcome = outcomeFor(item);
      const resultTags = document.createElement("span");
      resultTags.className = "ai-batch-case-tags";
      badge(resultTags, outcome);
      if (item.state === "accepted") badge(resultTags, "neutral", text("Saved to plan", "已写入计划"));
      heading.append(title, resultTags);
      card.append(heading);
      const record = item.record;
      if (item.existing_candidate) paragraph(card, text("Existing candidate · not rerun in this batch", "已有候选 · 本批未重新执行"));
      if (item.error || record?.error) {
        const reason = document.createElement("p");
        reason.className = "ai-batch-actual";
        reason.textContent = item.error || record.error;
        heading.append(reason);
      }
      if (record?.candidate) {
        const actual = document.createElement("p");
        actual.className = "ai-batch-actual";
        actual.textContent = record.candidate.actual_result;
        heading.append(actual);
        if (item.state === "rejected") paragraph(card, text("This result was not saved to the plan.", "本次结果未写入计划。"));
        for (const check of record.candidate.checks) paragraph(card, `${check.index}. ${check.outcome} · ${check.observation}`);
        if (record.evidence?.screenshot_id) {
          const img = document.createElement("img");
          img.src = "/api/ai/cases/screenshots/" + encodeURIComponent(record.evidence.screenshot_id);
          img.alt = text("Execution screenshot", "执行截图");
          img.className = "ai-case-evidence-image";
          img.loading = "lazy";
          card.append(img);
        }
        if (record.evidence) {
          const details = document.createElement("details");
          const title = document.createElement("summary");
          title.textContent = text("Evidence details", "执行证据详情");
          const evidence = document.createElement("pre");
          evidence.className = "ai-batch-evidence";
          evidence.textContent = JSON.stringify(record.evidence, null, 2);
          details.append(title, evidence);
          card.append(details);
        }
      }
      if (record?.candidate && ["candidate", "accepted", "rejected"].includes(item.state)) {
        const messageKey = batch.id + ":" + selectionKey(item.selection);
        const feedback = document.createElement("p");
        feedback.className = "ai-batch-review-feedback";
        feedback.setAttribute("role", "status");
        const previousMessage = reviewMessages.get(messageKey);
        if (previousMessage) {
          feedback.textContent = previousMessage.text;
          feedback.dataset.kind = previousMessage.kind;
        }
        const review = async accept => {
          feedback.textContent = text("Saving…", "正在写入…");
          feedback.dataset.kind = "pending";
          try {
            await request("/api/ai/cases/review", { selection: item.selection, id: record.id, accept });
          } catch (error) {
            const message = /no longer pending review/i.test(error.message)
              ? text("Restart Casebook to load the updated result-writing API, then try again.", "当前服务仍使用旧版写入逻辑，请重启 Casebook 后重试。") : error.message;
            reviewMessages.set(messageKey, { text: message, kind: "error" });
            feedback.textContent = message;
            feedback.dataset.kind = "error";
            return;
          }
          reviewMessages.set(messageKey, {
            kind: "success", text: accept
              ? text(`Saved ${outcomeLabel(outcome).toLowerCase()} result to the plan.`, `已将${outcomeLabel(outcome)}结果写入计划。`)
              : text("This result was not adopted.", "本次结果不采纳。")
          });
          if (accept && state.currentRunId === batch.run_id) {
            state.currentRun = await api("/api/test-runs/" + encodeURIComponent(batch.run_id));
            renderExecutionPanel(); renderFilters(); renderCaseRows();
          }
          await reload();
        };
        const reviewActions = document.createElement("div");
        paragraph(card, text("Writing this AI result will replace the current case status and actual result in the plan.",
          "写入后将覆盖计划中该用例当前的状态和实际结果。"));
        reviewActions.className = "ai-batch-review-actions";
        if (item.state === "candidate") button(reviewActions, text("Do not adopt", "不采纳"), () => review(false));
        const adopt = button(reviewActions, text(`Write ${outcomeLabel(outcome).toLowerCase()} result to plan${item.state === "accepted" ? " again" : ""}`,
          `${item.state === "accepted" ? "重新写入" : "采纳"}${outcomeLabel(outcome)}结果${item.state === "accepted" ? "到计划" : "并写入计划"}`), () => review(true), outcome === "passed");
        adopt.classList.add("ai-batch-adopt--" + outcome);
        card.append(reviewActions, feedback);
      }
      content.append(card);
    });
    if (batch.state === "running") {
      button(actions, batch.stop_requested ? text("Stopping", "正在停止")
        : text("Stop batch", "停止批次"), async () => {
          batch = await request(`/api/ai/batches/${batch.id}/stop`, {});
          renderBatch();
        }).disabled = batch.stop_requested;
      const version = session;
      timer = setTimeout(() => {
        if (dialog.open && version === session) reload().catch(error => { status.textContent = error.message; });
      }, 1200);
    }
    if (batch.state !== "running") {
      button(actions, text("Preview rerun", "重新执行此批用例"), () => previewBatch({
        run_id: batch.run_id, cases: batch.items.map(item => ({
          file_path: item.selection.file_path, case_id: item.selection.case_id,
        })),
      }));
    }
    button(actions, text("Refresh", "刷新结果"), reload);
    button(actions, text("Download results", "下载批次结果"), async () => {
      const url = URL.createObjectURL(new Blob([JSON.stringify(batch, null, 2)], { type: "application/json" }));
      const link = document.createElement("a");
      link.href = url;
      link.download = "casebook-batch-" + batch.id + ".json";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
  }

  /** Reload the current batch and schedule another poll only while it is running. */
  async function reload() {
    const version = session;
    const current = batch.id;
    const result = await request("/api/ai/batches/" + current);
    if (dialog.open && version === session) {
      batch = result;
      renderBatch();
    }
  }

  byId("aiBatchLatest").onclick = async () => {
    try {
      const id = latest();
      await open();
      batch = await request("/api/ai/batches/" + id);
      renderBatch();
    } catch (error) { status.textContent = error.message; }
  };
  byId("aiBatchClose").onclick = () => dialog.close();
  dialog.addEventListener("close", () => { clearTimeout(timer); session += 1; });
  refreshSelection();
})();
