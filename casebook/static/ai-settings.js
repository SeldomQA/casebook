// Project AI settings UI: revision-checked edits and asynchronous connection probes.
// Unsaved form state stays local until an explicit save succeeds.

(() => {
  const byId = id => document.getElementById(id);
  const open = byId("aiSettingsOpen");
  const dialog = byId("aiSettingsDialog");
  const form = byId("aiSettingsForm");
  const editor = byId("aiSettingsEditor");
  const editorStatus = byId("aiSettingsEditorStatus");
  const fields = byId("aiSettingsFields");
  const list = byId("aiSettingsList");
  const status = byId("aiSettingsStatus");
  const labels = {
    title: ["AI settings", "AI 配置"],
    close: ["Close", "关闭"],
    save: ["Save", "保存"],
    discard: ["Cancel", "取消"],
    agents: ["Execution Agent", "执行 Agent"],
    subtitle: ["Configure the Agent, browser, and requirements context for AI execution.", "配置 AI 执行所需的 Agent、浏览器和需求资料。"],
    requirements: ["Requirements directory", "需求目录"],
    requirementsHint: ["Optional project-relative path, such as docs/requirements. Matching documents appear in the AI execution preview.",
      "填写项目内相对路径，例如 docs/requirements。匹配的资料会列在 AI 执行预览中。"],
    footerNote: ["API tools run without a browser.", "API 工具可独立于浏览器运行。"],
    done: ["Done", "完成并返回"],
    saveReturn: ["Save and return", "保存并返回"],
    noDefault: ["Select a default Agent", "选择默认 Agent"],
    http: ["HTTP tool", "HTTP 工具"],
    runner: ["Test runner", "测试执行器"],
    tools: ["Reusable tools", "可复用工具"],
    browser: ["Execution browser", "执行浏览器"],
    browserPath: ["ego-browser executable (optional)", "ego-browser 本机路径（可选）"],
    browserHint: ["Automatically detects ego-browser. A custom path is saved only in this machine's ai-local.yaml. The check opens and closes a blank task without accessing your sites.",
      "默认自动查找 ego-browser；自定义路径仅保存在本机 ai-local.yaml。检测仅打开并关闭空白任务，不访问已登录网站。"],
    autoDetect: ["Auto-detect", "自动查找"],
    browserMissing: ["ego-browser not found", "未找到 ego-browser"],
    browserUnavailable: ["ego lite is not connected", "ego lite 暂未连通"],
    add: ["Add", "新增"],
    edit: ["Edit", "编辑"],
    id: ["ID", "标识"],
    label: ["Name", "名称"],
    enabled: ["Enabled", "启用"],
    default: ["Default Agent", "默认 Agent"],
    kind: ["Tool type", "工具类型"],
    path: ["Health path (optional)", "健康检查路径（可选）"],
    entrypoint: ["Local entrypoint ID", "本机入口标识"],
    check: ["Check setup", "检查配置"],
    connect: ["Check connectivity", "检查连通性"],
    pending: ["Checking…", "正在检查…"],
    connected: ["Connected", "已连通"],
    unchecked: ["Connection unchecked", "尚未检查"],
    disconnected: ["Connection unavailable", "暂未连通"],
    loginRequired: ["Sign in to Codex", "请登录 Codex"],
    cliMissing: ["Codex CLI not found", "未找到 Codex CLI"],
    connectionTimeout: ["Connection timed out", "连接超时"],
    saved: ["Settings saved.", "设置已保存。"],
    none: ["No entries configured.", "暂无配置。"],
    disabled: ["Disabled", "已停用"],
    remove: ["Remove", "移除"],
    resume: ["There are unsaved changes.", "有尚未保存的修改。"],
  };
  const tr = key => labels[key][byId("languageToggle").value === "zh-CN" ? 1 : 0];
  let config;
  let draft;
  let writing = false;
  let records = {};
  let defaultDraft;
  let connection;
  let browserConnection;

  const selectedAgent = () => defaultDraft ? defaultDraft.value : config?.default_agent;

  /** Poll the selected Agent only while the current settings view still owns the response. */
  async function updateConnection() {
    const id = selectedAgent();
    connection = id ? { id, state: "checking" } : undefined;
    const pending = connection;
    render();
    if (!id) return;
    try {
      while (connection === pending && dialog.open) {
        const result = await api(`/api/agents/${encodeURIComponent(id)}/connection`, "POST", {});
        if (connection !== pending || !dialog.open) return;
        if (result.state !== "checking") {
          connection = { id, ...result };
          render();
          return;
        }
        await new Promise(resolve => setTimeout(resolve, 750));
      }
    } catch {
      if (connection === pending && dialog.open) {
        connection = { id, state: "unavailable" };
        render();
      }
    }
  }

  /** Refresh browser connectivity without applying an obsolete executable result. */
  async function updateBrowserConnection() {
    const pending = { state: "checking" };
    browserConnection = pending;
    render();
    try {
      while (browserConnection === pending && dialog.open) {
        const result = await api("/api/ai/browser/connection", "POST", {});
        if (browserConnection !== pending || !dialog.open) return;
        if (result.state !== "checking") {
          browserConnection = result;
          render();
          return;
        }
        await new Promise(resolve => setTimeout(resolve, 750));
      }
    } catch {
      if (browserConnection === pending && dialog.open) {
        browserConnection = { state: "unavailable" };
        render();
      }
    }
  }

  /** Create a localized settings action without adding duplicate event listeners. */
  function button(key, action) {
    const control = document.createElement("button");
    control.type = "button";
    control.className = "outline-button";
    control.textContent = tr(key);
    control.addEventListener("click", action);
    return control;
  }

  /** Decode API responses and surface server errors to the calling UI action. */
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

  /** Fetch current revisions before allowing settings mutations. */
  async function load() {
    config = await api("/api/ai/settings");
    const [agents, tools] = await Promise.all([api("/api/agents"), api("/api/tools")]);
    records = { agents: agents.items, tools: tools.items };
    render();
  }

  /** Build an entry card using text nodes for configuration values. */
  function describe(group, id, entry) {
    const row = document.createElement("article");
    row.className = "ai-settings-item";
    row.dataset.entryId = id;
    const info = document.createElement("div");
    const title = document.createElement("strong");
    title.textContent = entry.label || id;
    const subtitle = document.createElement("p");
    subtitle.textContent = [
      entry.label && id, entry.kind && tr(entry.kind), entry.entrypoint_ref,
    ].filter(Boolean).join(" · ");
    info.append(title);
    if (group === "agents" && selectedAgent() === id) {
      const check = connection?.id === id ? connection : {};
      const label = ({
        connected: "connected", authentication_required: "loginRequired",
        executable_missing: "cliMissing", timeout: "connectionTimeout"
      })[check.code]
        || ({ checking: "pending", unavailable: "disconnected" })[check.state] || "unchecked";
      const indicator = document.createElement("span");
      indicator.className = "ai-agent-connection";
      indicator.dataset.state = check.state || "unchecked";
      indicator.setAttribute("role", "status");
      indicator.textContent = tr(label);
      if (check.version) indicator.title = check.version;
      info.append(indicator);
    }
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
    const descriptor = records[group]?.[id];
    for (const mode of group === "agents" ? [] : ["static", "connectivity"]) {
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
    row.append(actions);
    return row;
  }

  /** Render configuration sections without discarding an open editor draft. */
  function render() {
    byId("aiSettingsOpenLabel").textContent = byId("aiSettingsTitle").textContent = tr("title");
    byId("aiSettingsSubtitle").textContent = tr("subtitle");
    byId("aiSettingsFooterNote").textContent = tr("footerNote");
    updateFooter();
    byId("aiSettingsClose").setAttribute("aria-label", tr("close"));
    byId("aiSettingsEditorClose").setAttribute("aria-label", tr("close"));
    byId("aiSettingsSave").textContent = tr("save");
    byId("aiSettingsDiscard").textContent = tr("discard");
    byId("aiSettingsRemove").textContent = tr("remove");
    byId("aiSettingsRemove").hidden = !draft || !(draft.id || (draft.group === "requirements" && config?.requirements_dir));
    if (!config) return;
    for (const label of fields.querySelectorAll("[data-label]")) {
      label.textContent = tr(label.dataset.label);
    }
    byId("aiFormTitle").textContent = draft ? tr(draft.group) : "";
    list.replaceChildren();
    for (const group of ["agents", "browser", "requirements", "tools"]) {
      const section = document.createElement("section");
      section.className = "ai-settings-card";
      section.dataset.group = group;
      const header = document.createElement("div");
      header.className = "ai-settings-card-header";
      const heading = document.createElement("h3");
      heading.textContent = tr(group);
      header.append(heading);
      section.append(header);
      if (group === "browser") {
        header.append(button("edit", () => edit(group)));
        const title = document.createElement("strong");
        title.textContent = "ego lite";
        const check = browserConnection || {};
        const indicator = document.createElement("span");
        indicator.className = "ai-agent-connection";
        indicator.dataset.state = check.state || "unchecked";
        indicator.setAttribute("role", "status");
        indicator.textContent = tr(check.state === "checking" ? "pending" : check.state === "available" ? "connected"
          : check.code === "executable_missing" ? "browserMissing" : check.code === "timeout" ? "connectionTimeout"
            : check.state === "unavailable" ? "browserUnavailable" : "unchecked");
        const path = document.createElement("p");
        path.textContent = config.browser?.executable || check.executable || tr("autoDetect");
        const hint = document.createElement("p");
        hint.textContent = tr("browserHint");
        section.append(title, indicator, path);
        if (check.version) {
          const version = document.createElement("p");
          version.textContent = check.version;
          section.append(version);
        }
        section.append(hint);
        list.append(section);
        continue;
      }
      if (group === "requirements") {
        const note = document.createElement("p");
        note.textContent = config.requirements_dir || tr("requirementsHint");
        header.append(button(config.requirements_dir ? "edit" : "add", () => edit(group)));
        section.append(note);
        list.append(section);
        continue;
      }
      header.append(button("add", () => edit(group)));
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
          updateConnection();
        };
        label.append(select);
        section.append(label);
      }
      for (const [id, entry] of Object.entries(config[group])) {
        section.append(describe(group, id, entry));
      }
      if (!Object.keys(config[group]).length) {
        const empty = document.createElement("p");
        empty.textContent = tr("none");
        section.append(empty);
      }
      list.append(section);
    }
    updateFooter();
  }

  /** Explain the current save state independently of connection readiness. */
  function updateFooter() {
    byId("aiSettingsDone").textContent = tr(draft || defaultDraft ? "saveReturn" : "done");
    byId("aiSettingsDone").disabled = writing;
    for (const id of ["aiSettingsDiscard", "aiSettingsRemove", "aiSettingsEditorClose"]) {
      byId(id).disabled = writing;
    }
  }

  /** Run and poll a bounded capability check, restoring its button when finished. */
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

  /** Create labeled controls without interpreting saved configuration as HTML. */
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

  /** Open a module-specific draft in the modal editor and remember its originating control. */
  function edit(group, id, entry = {}) {
    if (draft) {
      editorStatus.textContent = tr("resume");
      if (!editor.open) editor.showModal();
      return;
    }
    draft = { group, id, entry, revision: config.revision };
    editorStatus.textContent = "";
    fields.replaceChildren();
    let focus;
    if (group === "browser") {
      focus = field("executable", "browserPath", config.browser?.executable);
      focus.placeholder = tr("autoDetect");
    } else if (group === "requirements") {
      focus = field("requirements_dir", "requirements", config.requirements_dir);
      focus.placeholder = "docs/requirements";
    } else {
      focus = field("id", "id", id);
      focus.required = true;
      focus.readOnly = !!id;
      focus.pattern = "[a-z][a-z0-9_\\-]{0,63}";
      field("label", "label", entry.label);
      field("enabled", "enabled", entry.enabled !== false);
      if (group === "agents") {
        const currentDefault = defaultDraft ? defaultDraft.value : config.default_agent;
        field("default", "default", !!id && currentDefault === id);
      } else if (entry.kind === "http") field("health_path", "path", entry.health_path);
      else field("entrypoint_ref", "entrypoint", entry.entrypoint_ref).required = true;
    }
    form.hidden = false;
    render();
    editor.showModal();
    focus.focus();
  }

  /** Discard the local draft and restore focus to its originating configuration section. */
  function discard() {
    const origin = draft;
    draft = undefined;
    if (editor.open) editor.close();
    editorStatus.textContent = "";
    fields.replaceChildren();
    form.hidden = true;
    render();
    if (dialog.open && origin) {
      const section = [...list.children].find(node => node.dataset.group === origin.group);
      const row = origin.id && [...(section?.querySelectorAll(".ai-settings-item") || [])]
        .find(node => node.dataset.entryId === origin.id);
      (row?.querySelector("button") || section?.querySelector("button"))?.focus();
    }
  }

  /** Save or remove a revision-checked draft; keep validation failures available for correction. */
  async function submit(remove = false, close = false) {
    if (!draft || writing) return;
    const inputs = form.elements;
    const { group, revision } = draft;
    const id = inputs.id?.value.trim();
    const value = name => inputs[name].value.trim();
    let entry;
    if (group === "browser") entry = { executable: value("executable") || null };
    else if (group === "requirements") entry = remove ? null : value("requirements_dir") || null;
    else if (remove) entry = null;
    else {
      entry = { enabled: inputs.enabled.checked };
      if (value("label")) entry.label = value("label");
      if (group === "agents") entry.adapter = "codex";
      else {
        entry.kind = draft.entry.kind || "runner";
        if (entry.kind === "runner") entry.entrypoint_ref = value("entrypoint_ref");
        else {
          entry.environment_ref = draft.entry.environment_ref;
          if (value("health_path")) entry.health_path = value("health_path");
        }
      }
    }
    const changes = group === "browser" ? { browser: entry }
      : group === "requirements" ? { requirements_dir: entry } : { [group]: { [id]: entry } };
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
      if (dialog.open && group === "agents") updateConnection();
      if (dialog.open && group === "browser") updateBrowserConnection();
    } catch (error) {
      editorStatus.textContent = error.message;
    } finally {
      writing = false;
      updateFooter();
      byId("aiSettingsSave").disabled = false;
    }
  }

  open.onclick = async () => {
    dialog.showModal();
    status.textContent = draft || defaultDraft ? tr("resume") : "";
    try {
      await load();
      updateConnection();
      updateBrowserConnection();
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
  dialog.addEventListener("close", () => {
    connection = undefined;
    browserConnection = undefined;
    if (draft) discard();
    open.focus();
  });
  byId("aiSettingsDiscard").onclick = () => { if (!writing) discard(); };
  byId("aiSettingsEditorClose").onclick = () => { if (!writing) discard(); };
  editor.addEventListener("cancel", event => {
    event.preventDefault();
    if (!writing) discard();
  });
  byId("aiSettingsRemove").onclick = () => submit(true);
  form.onsubmit = event => { event.preventDefault(); submit(); };
  byId("languageToggle").addEventListener("change", render);
  // app.js restores the saved language in its earlier DOMContentLoaded handler.
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", render, { once: true });
  } else {
    render();
  }
})();
