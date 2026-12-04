(() => {
  const byId = id => document.getElementById(id);
  const open = byId("aiSettingsOpen");
  const dialog = byId("aiSettingsDialog");
  const form = byId("aiSettingsForm");
  const fields = byId("aiSettingsFields");
  const list = byId("aiSettingsList");
  const status = byId("aiSettingsStatus");
  const labels = {
    title: ["Agent & execution tools", "Agent 与执行工具"],
    close: ["Close", "关闭"],
    save: ["Save", "保存"],
    discard: ["Discard draft", "丢弃草稿"],
    agents: ["Execution Agent", "执行 Agent"],
    section: ["Project settings", "项目设置"],
    subtitle: ["Choose the Agent and tools available to this project.", "为当前项目选择 Agent 和执行工具。"],
    toolIntro: ["Check local Agent installation and verify registered tools.", "在执行前检查本机 Agent 安装及已登记工具的连接状态。"],
    configuration: ["Configuration files", "配置位置"],
    footerNote: ["API tools run without a browser.", "API 工具可独立于浏览器运行。"],
    done: ["Done", "完成并返回"],
    saveReturn: ["Save and return", "保存并返回"],
    noDefault: ["Select a default Agent", "选择默认 Agent"],
    http: ["HTTP tool", "HTTP 工具"],
    runner: ["Test runner", "测试执行器"],
    tools: ["Reusable tools", "可复用工具"],
    environments: ["Environments", "环境"],
    add: ["Add", "新增"],
    edit: ["Edit", "编辑"],
    id: ["ID", "标识"],
    label: ["Name", "名称"],
    enabled: ["Enabled", "启用"],
    default: ["Default Agent", "默认 Agent"],
    kind: ["Tool type", "工具类型"],
    environment: ["Environment ID", "环境标识"],
    path: ["Health path (optional)", "健康检查路径（可选）"],
    origin: ["HTTP origin", "HTTP 来源地址"],
    entrypoint: ["Local entrypoint ID", "本机入口标识"],
    check: ["Check setup", "检查配置"],
    connect: ["Check connectivity", "检查连通性"],
    pending: ["Checking…", "正在检查…"],
    saved: ["Settings saved.", "设置已保存。"],
    none: ["No entries configured.", "暂无配置。"],
    auth: ["Authentication and tool execution: unchecked", "认证及实际工具执行尚未检查"],
    disabled: ["Disabled", "已停用"],
    remove: ["Remove", "移除"],
    diagnostics: ["Run diagnostic", "运行诊断"],
    chooseAgent: ["Agent", "Agent"],
    chooseTool: ["Tool", "工具"],
    diagnosticHint: ["Starts Codex and calls the selected local health check or registered pytest target.",
      "启动 Codex，调用所选的本机健康检查或登记的 pytest 目标。"],
    cancel: ["Cancel diagnostic", "取消诊断"],
    resume: ["The unsaved draft is still below.", "下方保留了未保存的草稿。"],
    savedConfig: ["Settings in .casebook/ai.yaml. Configure machine paths in ai-local.yaml.",
      "设置保存在 .casebook/ai.yaml。本机路径通过 ai-local.yaml 配置。"],
  };
  const tr = key => labels[key][byId("languageToggle").value === "zh-CN" ? 1 : 0];
  let config;
  let draft;
  let writing = false;
  let records = {};
  let diagnostic;
  let starting = false;
  let defaultDraft;
  let diagnosticOpen = false;
  let environmentsOpen = false;

  function button(key, action) {
    const control = document.createElement("button");
    control.type = "button";
    control.className = "outline-button";
    control.textContent = tr(key);
    control.addEventListener("click", action);
    return control;
  }

  async function api(path, method = "GET", body, headers = {}) {
    const options = { method };
    if (method !== "GET") {
      options.headers = { "Content-Type": "application/json", "X-Casebook-AI-Token": config.token, ...headers };
      options.body = JSON.stringify(body);
    }
    const response = await fetch(path, options);
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || response.statusText);
    return data;
  }

  async function load() {
    config = await api("/api/ai/settings");
    const [agents, tools] = await Promise.all([api("/api/agents"), api("/api/tools")]);
    records = { agents: agents.items, tools: tools.items };
    render();
  }

  function describe(group, id, entry) {
    const row = document.createElement("article");
    row.className = "ai-settings-item";
    const info = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = entry.label || id;
    const subtitle = document.createElement("p");
    subtitle.textContent = group === "environments" ? entry.base_url : [
      entry.label && id, entry.kind && tr(entry.kind), entry.environment_ref || entry.entrypoint_ref,
    ].filter(Boolean).join(" · ");
    info.append(title);
    if (subtitle.textContent) info.append(subtitle);
    row.append(info);
    if (entry.enabled === false) {
      const disabled = document.createElement("p");
      disabled.textContent = tr("disabled");
      info.append(disabled);
    }
    const actions = document.createElement("div");
    actions.className = "ai-actions";
    actions.append(button("edit", () => edit(group, id, entry)));
    if (group !== "environments") {
      const descriptor = records[group]?.[id];
      if (group === "agents") {
        const note = document.createElement("p");
        note.textContent = tr("auth");
        info.append(note);
      }
      for (const mode of ["static", "connectivity"]) {
        if (mode === "connectivity" && entry.kind !== "http") continue;
        const result = descriptor?.probe?.[mode];
        const control = button(mode === "static" ? "check" : "connect",
          () => probe(group, id, mode, control));
        control.disabled = entry.enabled === false;
        actions.append(control);
        if (result?.checked_at) {
          const note = document.createElement("p");
          note.textContent = [result.version, result.code,
            new Date(result.checked_at).toLocaleString()].filter(Boolean).join(" · ");
          info.append(note);
        }
      }
    }
    row.append(actions);
    return row;
  }

  function render() {
    byId("aiSettingsOpenLabel").textContent = byId("aiSettingsTitle").textContent = tr("title");
    byId("aiSettingsSection").textContent = tr("section");
    byId("aiSettingsSubtitle").textContent = tr("subtitle");
    byId("aiSettingsFooterNote").textContent = tr("footerNote");
    updateFooter();
    byId("aiSettingsClose").setAttribute("aria-label", tr("close"));
    byId("aiSettingsSave").textContent = tr("save");
    byId("aiSettingsDiscard").textContent = tr("discard");
    if (!config) return;
    for (const label of fields.querySelectorAll("[data-label]")) {
      label.textContent = tr(label.dataset.label);
    }
    byId("aiFormTitle").textContent = draft ? tr(draft.group) : "";
    list.replaceChildren();
    for (const group of ["agents", "tools", "environments"]) {
      const section = document.createElement("section");
      section.className = "ai-settings-card";
      const header = document.createElement("div");
      header.className = "ai-settings-card-header";
      const heading = document.createElement("h3");
      heading.textContent = tr(group === "environments" ? "configuration" : group);
      header.append(heading);
      section.append(header);
      let entries = section;
      if (group === "environments") {
        const note = document.createElement("p");
        note.textContent = tr("savedConfig");
        const details = document.createElement("details");
        details.open = environmentsOpen;
        details.ontoggle = () => { environmentsOpen = details.open; };
        const summary = document.createElement("summary");
        summary.textContent = tr("environments");
        details.append(summary, button("add", () => edit(group)));
        section.append(note, details);
        entries = details;
      } else {
        header.append(button("add", () => edit(group)));
      }
      if (group === "agents") {
        const label = document.createElement("label");
        label.textContent = tr("default");
        const select = document.createElement("select");
        select.id = "aiDefaultAgent";
        select.add(new Option(tr("noDefault"), ""));
        for (const [id, agent] of Object.entries(config.agents)) {
          if (agent.enabled !== false) select.add(new Option(agent.label || id, id));
        }
        select.value = (defaultDraft ? defaultDraft.value : config.default_agent) || "";
        select.disabled = !!draft;
        select.onchange = () => {
          defaultDraft = select.value === (config.default_agent || "") ? undefined : {
            value: select.value || null, revision: defaultDraft?.revision || config.revision,
          };
          updateFooter();
        };
        label.append(select);
        section.append(label);
      }
      for (const [id, entry] of Object.entries(config[group])) {
        entries.append(describe(group, id, entry));
      }
      if (!Object.keys(config[group]).length) {
        const empty = document.createElement("p");
        empty.textContent = tr("none");
        entries.append(empty);
      }
      list.append(section);
    }
    renderDiagnostic();
    updateFooter();
  }

  function updateFooter() {
    byId("aiSettingsDone").textContent = tr(draft || defaultDraft ? "saveReturn" : "done");
    byId("aiSettingsDone").disabled = writing;
  }

  const terminal = state => ["succeeded", "failed", "cancelled", "interrupted"].includes(state);

  function renderDiagnostic() {
    const agents = Object.entries(config.agents).filter(([, item]) => item.enabled !== false);
    const tools = Object.entries(config.tools).filter(([, item]) => item.enabled !== false);
    if (!diagnostic && (!agents.length || !tools.length)) return;
    const section = document.createElement("details");
    section.className = "ai-settings-card ai-diagnostic-card";
    section.open = diagnosticOpen || !!(diagnostic && !terminal(diagnostic.state));
    section.ontoggle = () => { diagnosticOpen = section.open; };
    const heading = document.createElement("summary");
    heading.textContent = tr("diagnostics");
    const hint = document.createElement("p");
    hint.textContent = tr("diagnosticHint");
    section.append(heading, hint);
    if (diagnostic) {
      const summary = document.createElement("p");
      summary.textContent = [diagnostic.state, diagnostic.code, diagnostic.id].filter(Boolean).join(" · ");
      if (diagnostic.revision && diagnostic.revision !== config.revision) {
        summary.textContent += " · " + (byId("languageToggle").value === "zh-CN" ? "配置已变更" : "Settings changed");
      }
      section.append(summary);
      if (diagnostic.receipt) {
        const evidence = document.createElement("p");
        const receipt = diagnostic.receipt;
        evidence.textContent = [receipt.tool_id, receipt.receipt_id, receipt.code,
          receipt.counts && JSON.stringify(receipt.counts)].filter(Boolean).join(" · ");
        section.append(evidence);
      }
      if (!terminal(diagnostic.state)) {
        const cancel = button("cancel", async () => {
          try {
            diagnostic = await api("/api/ai/diagnostics/" + diagnostic.id + "/cancel", "POST", {});
            render();
          } catch (error) { status.textContent = error.message; }
        });
        cancel.disabled = diagnostic.state === "cancelling";
        section.append(cancel);
        list.append(section);
        return;
      }
    }
    const select = (key, entries, initial) => {
      const label = document.createElement("label");
      label.textContent = tr(key);
      const control = document.createElement("select");
      for (const [id, item] of entries) control.add(new Option(item.label || id, id));
      if (entries.some(([id]) => id === initial)) control.value = initial;
      label.append(control);
      section.append(label);
      return control;
    };
    const agent = select("chooseAgent", agents, config.default_agent);
    const tool = select("chooseTool", tools);
    const run = button("diagnostics", async () => {
      if (starting) return;
      starting = run.disabled = true;
      try {
        const job = await api("/api/ai/diagnostics", "POST", {
          agent_id: agent.value, tool_id: tool.value, revision: config.revision,
        }, { "Idempotency-Key": crypto.randomUUID() });
        diagnostic = { id: job.id, state: "queued" };
        try { sessionStorage.setItem("casebook-ai-diagnostic", job.id); } catch {}
        render();
        observeDiagnostic(job.id);
      } catch (error) { status.textContent = error.message; }
      finally { starting = run.disabled = false; }
    });
    run.disabled = !agents.length || !tools.length;
    section.append(run);
    list.append(section);
  }

  async function observeDiagnostic(id) {
    try {
      diagnostic = await api("/api/ai/diagnostics/" + id);
      render();
      if (!terminal(diagnostic.state)) setTimeout(() => observeDiagnostic(id), 800);
    } catch (error) {
      status.textContent = error.message;
    }
  }

  async function probe(group, id, mode, control) {
    control.disabled = true;
    status.textContent = tr("pending");
    try {
      const job = await api("/api/" + group + "/" + encodeURIComponent(id) + "/probe", "POST", { mode });
      for (let attempt = 0; attempt < 45; attempt++) {
        const result = await api("/api/ai/checks/" + job.check_id);
        if (result.state !== "pending") {
          status.textContent = result.code;
          await load();
          return;
        }
        await new Promise(resolve => setTimeout(resolve, 250));
      }
      status.textContent = "Check still pending.";
    } catch (error) {
      status.textContent = error.message;
    } finally {
      control.disabled = false;
    }
  }

  function field(name, labelKey, value, options) {
    const label = document.createElement("label");
    const caption = document.createElement("span");
    caption.dataset.label = labelKey;
    caption.textContent = tr(labelKey);
    const control = document.createElement(options ? "select" : "input");
    control.name = name;
    if (options) {
      for (const item of options) control.add(new Option(item, item));
      control.value = value;
    } else if (typeof value === "boolean") {
      control.type = "checkbox";
      control.checked = value;
    } else {
      control.value = value ?? "";
    }
    label.append(caption, control);
    fields.append(label);
    return control;
  }

  function edit(group, id, entry = {}) {
    if (draft) {
      status.textContent = tr("resume");
      form.scrollIntoView({ block: "nearest" });
      return;
    }
    draft = { group, id, revision: config.revision };
    fields.replaceChildren();
    const identifier = field("id", "id", id);
    identifier.required = true;
    identifier.readOnly = !!id;
    identifier.pattern = "[a-z][a-z0-9_\\-]{0,63}";
    if (group === "environments") {
      field("base_url", "origin", entry.base_url).required = true;
    } else {
      field("label", "label", entry.label);
      field("enabled", "enabled", entry.enabled !== false);
      if (group === "agents") {
        const currentDefault = defaultDraft ? defaultDraft.value : config.default_agent;
        field("default", "default", !!id && currentDefault === id);
      } else {
        const kind = field("kind", "kind", entry.kind || "http", ["http", "runner"]);
        const env = field("environment_ref", "environment", entry.environment_ref);
        const path = field("health_path", "path", entry.health_path);
        const runner = field("entrypoint_ref", "entrypoint", entry.entrypoint_ref);
        const toggle = () => {
          env.parentElement.hidden = path.parentElement.hidden = kind.value !== "http";
          runner.parentElement.hidden = kind.value !== "runner";
          env.required = kind.value === "http";
          runner.required = kind.value === "runner";
        };
        kind.onchange = toggle;
        toggle();
      }
    }
    if (id) fields.append(button("remove", () => submit(true)));
    form.hidden = false;
    render();
    form.scrollIntoView({ block: "nearest" });
    identifier.focus();
  }

  function discard() {
    draft = undefined;
    fields.replaceChildren();
    form.hidden = true;
    render();
  }

  async function submit(remove = false, close = false) {
    if (!draft || writing) return;
    const inputs = form.elements;
    const { group, revision } = draft;
    const id = inputs.id.value.trim();
    const value = name => inputs[name].value.trim();
    let entry;
    if (remove) entry = null;
    else if (group === "environments") entry = { base_url: value("base_url") };
    else {
      entry = { enabled: inputs.enabled.checked };
      if (value("label")) entry.label = value("label");
      if (group === "agents") entry.adapter = "codex";
      else {
        entry.kind = value("kind");
        if (entry.kind === "runner") entry.entrypoint_ref = value("entrypoint_ref");
        else {
          entry.environment_ref = value("environment_ref");
          if (value("health_path")) entry.health_path = value("health_path");
        }
      }
    }
    const changes = { [group]: { [id]: entry } };
    if (group === "agents") {
      if (entry?.enabled && inputs.default.checked) changes.default_agent = id;
      else if ((defaultDraft ? defaultDraft.value : config.default_agent) === id) changes.default_agent = null;
    }
    if (defaultDraft && !Object.hasOwn(changes, "default_agent")) {
      changes.default_agent = defaultDraft.value;
    }
    writing = true;
    updateFooter();
    byId("aiSettingsSave").disabled = true;
    try {
      config = await api("/api/ai/settings", "PUT", { revision: defaultDraft?.revision || revision, changes });
      defaultDraft = undefined;
      discard();
      if (close) dialog.close();
      status.textContent = tr("saved");
      await load();
    } catch (error) {
      status.textContent = error.message;
      if (draft) form.scrollIntoView({ block: "nearest" });
    } finally {
      writing = false;
      updateFooter();
      byId("aiSettingsSave").disabled = false;
    }
  }

  open.onclick = async () => {
    dialog.showModal();
    status.textContent = draft || defaultDraft ? tr("resume") : tr("toolIntro");
    try {
      await load();
      const previous = sessionStorage.getItem("casebook-ai-diagnostic");
      if (previous && !diagnostic) observeDiagnostic(previous);
    } catch (error) { status.textContent = error.message; }
  };
  byId("aiSettingsDone").onclick = async () => {
    if (draft) {
      if (form.reportValidity()) await submit(false, true);
      return;
    }
    if (!defaultDraft) {
      dialog.close();
      return;
    }
    writing = true;
    updateFooter();
    try {
      config = await api("/api/ai/settings", "PUT", {
        revision: defaultDraft.revision, changes: { default_agent: defaultDraft.value },
      });
      defaultDraft = undefined;
      dialog.close();
    } catch (error) {
      status.textContent = error.message;
    } finally {
      writing = false;
      updateFooter();
    }
  };
  byId("aiSettingsClose").onclick = () => dialog.close();
  dialog.addEventListener("close", () => open.focus());
  byId("aiSettingsDiscard").onclick = discard;
  form.onsubmit = event => { event.preventDefault(); submit(); };
  byId("languageToggle").addEventListener("change", render);
  render();
})();
