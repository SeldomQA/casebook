(() => {
  const byId = id => document.getElementById(id);
  const dialog = byId("aiCaseDialog");
  const content = byId("aiCaseContent");
  const actions = byId("aiCaseActions");
  const status = byId("aiCaseStatus");
  const text = (en, zh) => state.language === "zh-CN" ? zh : en;
  let view;
  let trigger;
  let poll;

  function paragraph(parent, value) {
    const node = document.createElement("p");
    node.textContent = value;
    parent.append(node);
  }

  function control(label, action, primary = false) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = primary ? "primary-button" : "outline-button";
    button.textContent = label;
    button.onclick = async () => {
      const controls = [...actions.querySelectorAll("button")];
      controls.forEach(item => { item.disabled = true; });
      try {
        await action();
      } catch (error) {
        status.textContent = error.message;
      } finally {
        controls.forEach(item => { item.disabled = false; });
      }
    };
    actions.append(button);
    return button;
  }

  async function post(current, operation, body) {
    const response = await fetch("/api/ai/cases/" + operation, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Casebook-AI-Token": current.token },
      body: JSON.stringify(body),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || response.statusText);
    return data;
  }

  async function preview(current) {
    const data = await post(current, "preview", current.selection);
    if (view !== current) return;
    current.preview = data;
    show(current, data.record);
  }

  function show(current, record) {
    if (view !== current) return;
    clearTimeout(poll);
    content.replaceChildren();
    actions.replaceChildren();
    status.textContent = "";
    const card = document.createElement("section");
    card.className = "ai-settings-card";
    const heading = document.createElement("h3");
    heading.textContent = current.preview.title;
    card.append(heading);
    if (current.preview.browser_url) {
      paragraph(card, text("Browser target: ", "浏览器目标：") + current.preview.browser_url);
      paragraph(card, text("ego lite uses your current browser session.", "ego lite 将复用当前浏览器的登录态。"));
      if (current.preview.browser_requires_empty) {
        paragraph(card, text("The Agent will inspect the page and prepare the case prerequisites.", "Agent 将检查现场并准备此用例的前置条件。"));
      }
      if (!current.preview.browser_available) {
        paragraph(card, text("Start Casebook with ego-browser on PATH to run this case.",
          "启动 Casebook 时需确保可以找到 ego-browser 命令。"));
      }
    } else if (current.preview.tool_id) {
      paragraph(card, text("Registered tool: ", "已登记工具：") + [current.preview.tool_id, current.preview.operation_id].filter(Boolean).join(" / "));
    } else {
      paragraph(card, text("No tool is mapped to this case. Codex can identify missing evidence.",
        "此用例尚未关联执行工具。Codex 可说明缺少哪些验证证据。"));
    }
    if (current.preview.effect === "write") {
      paragraph(card, text("This operation changes data in the registered test environment.",
        "此操作会修改已登记测试环境中的数据。"));
    }
    paragraph(card, text("Business context sent to Codex", "发送给 Codex 的业务资料"));
    for (const doc of current.preview.context) paragraph(card, doc.path);
    if (!current.preview.context.length) paragraph(card, text("No linked documents", "暂无关联文档"));
    content.append(card);
    if (current.preview.history?.length) {
      const label = document.createElement("label");
      label.textContent = text("Execution history", "历史执行结果");
      const history = document.createElement("select");
      const latest = document.createElement("option");
      latest.value = "";
      latest.textContent = text("Latest execution", "最近一次执行");
      history.append(latest);
      for (const item of current.preview.history) {
        const option = document.createElement("option");
        option.value = item.id;
        option.textContent = `${item.id.slice(0, 8)} · ${item.status || item.state}`;
        history.append(option);
      }
      history.value = current.preview.history.some(item => item.id === record?.id) ? record.id : "";
      history.onchange = async () => {
        try {
          const result = await post(current, "status", { ...current.selection, ...(history.value ? { id: history.value } : {}) });
          show(current, result.record);
        } catch (error) { status.textContent = error.message; }
      };
      label.append(history);
      content.append(label);
    }
    const launch = () => control(record ? text("Run again", "再次执行") : text("Run with Codex", "使用 Codex 执行"), async () => {
      const started = await post(current, "start", { selection: current.selection, inputs: current.preview.inputs });
      show(current, started);
    }, true).disabled = !current.preview.codex_available || !current.preview.in_progress
      || !!(current.preview.browser_url && !current.preview.browser_available);
    if (record?.state === "running") {
      status.textContent = text("Codex is working…", "Codex 正在处理…");
      poll = setTimeout(async () => {
        try {
          const data = await post(current, "status", current.selection);
          if (data.record?.state === "running") show(current, data.record);
          else await preview(current);
        } catch (error) {
          if (view === current) status.textContent = error.message;
        }
      }, 850);
      return;
    }
    if (record?.candidate) {
      const result = document.createElement("section");
      result.className = "ai-settings-card";
      const candidate = record.candidate;
      const labels = {
        passed: text("Passed", "通过"), failed: text("Failed", "失败"), blocked: text("Blocked", "阻塞"),
      };
      const outcome = document.createElement("h3");
      outcome.textContent = text("AI result · ", "AI 执行结果 · ") + labels[candidate.status];
      result.append(outcome);
      paragraph(result, candidate.actual_result);
      for (const check of candidate.checks) paragraph(result, check.index + ". " + check.observation);
      if (record.evidence) {
        if (record.evidence.screenshot_id) {
          const screenshot = document.createElement("img");
          screenshot.src = "/api/ai/cases/screenshots/" + encodeURIComponent(record.evidence.screenshot_id);
          screenshot.alt = text("Browser evidence screenshot", "浏览器执行截图");
          screenshot.className = "ai-case-evidence-image";
          result.append(screenshot);
        }
        const evidence = document.createElement("details");
        const summary = document.createElement("summary");
        summary.textContent = text("Tool evidence", "工具证据");
        const payload = document.createElement("pre");
        payload.textContent = JSON.stringify(record.evidence, null, 2);
        evidence.append(summary, payload);
        result.append(evidence);
      }
      content.append(result);
      const review = async accept => {
        await post(current, "review", { selection: current.selection, id: record.id, accept });
        if (accept && state.currentRunId === current.selection.run_id) {
          state.currentRun = await api("/api/test-runs/" + encodeURIComponent(state.currentRunId));
          renderExecutionPanel();
          renderFilters();
          renderCaseRows();
        }
        await preview(current);
      };
      if (record.state === "candidate") {
        control(text("Do not adopt", "不采纳"), () => review(false));
        control(text("Adopt and save", "采纳并写入计划"), () => review(true), true)
          .disabled = !current.preview.in_progress;
      } else {
        status.textContent = record.state === "accepted" ? text("Adopted and saved to the plan.", "已采纳并写入计划。")
          : text("Not adopted. You can run again at any time.", "本次结果不采纳，可随时再次执行。");
      }
      launch();
      return;
    }
    if (record?.state === "error") status.textContent = record.error;
    if (record?.state === "accepted") status.textContent = text("AI result adopted and saved.", "AI 执行结果已采纳并写入计划。");
    if (!current.preview.codex_available) {
      paragraph(card, text("Codex was not found. Install the CLI or set CODEX_BIN.",
        "未找到 Codex。请安装 CLI 或设置 CODEX_BIN。"));
    }
    launch();
  }

  byId("caseRows").addEventListener("click", async event => {
    const button = event.target.closest("[data-ai-case]");
    if (!button) return;
    event.stopImmediatePropagation();
    if (!state.currentRunId || !state.currentData) return;
    trigger = button;
    const current = { selection: {
      run_id: state.currentRunId, file_path: state.currentData.path, case_id: button.dataset.aiCase,
    } };
    view = current;
    content.replaceChildren();
    actions.replaceChildren();
    byId("aiCaseTitle").textContent = text("AI execution", "AI 执行");
    byId("aiCaseClose").setAttribute("aria-label", text("Close", "关闭"));
    status.textContent = text("Preparing case…", "正在准备执行资料…");
    dialog.showModal();
    try {
      const response = await fetch("/api/ai/settings");
      const settings = await response.json();
      if (!response.ok) throw new Error(settings.error);
      current.token = settings.token;
      await preview(current);
    } catch (error) {
      if (view === current) status.textContent = error.message;
    }
  }, true);

  byId("aiCaseClose").onclick = () => dialog.close();
  dialog.addEventListener("close", () => {
    clearTimeout(poll);
    view = undefined;
    const replacement = [...byId("caseRows").querySelectorAll("[data-ai-case]")]
      .find(button => button.dataset.aiCase === trigger?.dataset.aiCase);
    (replacement || trigger)?.focus();
  });
})();
