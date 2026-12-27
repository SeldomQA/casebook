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
    disconnected: ["Connection failed", "连接失败"],
    adapter: ["Agent CLI", "Agent CLI"],
    quotaExceeded: ["Usage quota exhausted", "使用额度不足"],
    outdated: ["Version too old", "版本过低"],
    loginRequired: ["Awaiting authorization", "等待登录授权"],
    cliMissing: ["CLI not detected", "未检测到 CLI"],
    install: ["Download and install", "下载安装"],
    specify: ["Set path", "指定路径"],
    login: ["Authorize", "登录授权"],
    upgrade: ["How to upgrade", "查看升级方式"],
    usage: ["View usage", "查看额度"],
    retry: ["Recheck", "重新检测"],
    cliPath: ["Local CLI absolute path (optional)", "CLI 本机绝对路径（可选）"],
    duplicate: ["ID already exists", "标识已存在，请换一个标识"],
    copy: ["Copy command", "复制命令"],
    copied: ["Copied", "已复制"],
    official: ["Official installation guide", "官方安装说明"],
    npmHint: ["If using npm, run in Terminal. Otherwise see the official guide.", "使用 npm 时可在终端执行以下命令。其他安装方式见官方说明。"],
    loginHint: ["Run in Terminal, authorize in your browser, then recheck.", "在终端运行以下命令，完成浏览器授权后返回并重新检测。"],
    qoderLoginHint: ["Sign in to Qoder in your browser. This window will recheck automatically after authorization.",
      "请在浏览器中登录 Qoder，授权完成后本窗口会自动重新检测。"],
    authorizeLink: ["Open authorization link", "打开授权链接"],
    authorizePreparing: ["Preparing authorization link…", "正在生成授权链接…"],
    authorizeWaiting: ["Complete authorization in the browser. This panel will recheck automatically.",
      "请在浏览器完成授权，完成后会自动重新检测。"],
    authorizeReady: ["Authorization link is ready.", "授权链接已准备好。"],
    authorizeFailed: ["Could not create an authorization link. Try again or run the login command in Terminal.",
      "无法生成授权链接，请重试或在终端运行登录命令。"],
    desktopAuthHint: ["The bundled CLI cannot access your desktop session. Install the standalone CodeBuddy CLI and select its path.",
      "内置 CLI 未取得桌面授权。请安装独立的 CodeBuddy CLI，登录后指定独立 CLI 的路径。"],
    workbuddyLogin: ["Run in Terminal and follow the login prompts, then recheck.", "在终端运行以下命令，按提示登录后返回并重新检测。"],
    workbuddyBrowserLoginHint: ["Sign in to WorkBuddy in your browser. This window will recheck automatically after authorization.",
      "请在浏览器中登录 WorkBuddy，授权完成后本窗口会自动重新检测。"],
    codexUsage: ["Check the signed-in account’s usage.", "查看当前账号的 Codex 用量。"],
    qoderUsage: ["Open Settings → Usage on the Qoder site.", "登录 Qoder 官网，打开 Settings → Usage。"],
    "qoder-cnUsage": ["Enter /usage in Qoder CN CLI.", "在 Qoder CN CLI 交互会话中输入 /usage 查看剩余额度。"],
    workbuddyUsage: ["Open Profile → Plan and usage.", "进入个人中心 → 套餐与用量，查看剩余积分。"],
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
  const providers = {
    codex: { name: "Codex CLI", cli: "codex", pkg: "@openai/codex",
      docs: "https://developers.openai.com/codex/cli/", usage: "https://chatgpt.com/codex/settings/usage" },
    qoder: { name: "Qoder CLI", cli: "qodercli", pkg: "@qoder-ai/qodercli",
      docs: "https://docs.qoder.com/cli/installation", usage: "https://qoder.com/" },
    "qoder-cn": { name: "Qoder CN CLI", cli: "qoderclicn", pkg: "@qodercn-ai/qoderclicn",
      docs: "https://docs.qoder.cn/cli/installation", usage: "https://docs.qoder.cn/cli/usage" },
    workbuddy: { name: "WorkBuddy", cli: "codebuddy", pkg: "@tencent-ai/codebuddy-code",
      docs: "https://www.codebuddy.cn/docs/cli/installation", usage: "https://www.codebuddy.cn/docs/workbuddy/Usage" },
  };
  const connections = new Map();
  let browserConnection;

  function agentStatus(entry, check) {
    if (entry.enabled === false) return ["disabled", "disabled", "enabled"];
    if (!check || check.state === "checking") return ["checking", "pending"];
    switch (check.code) {
      case "executable_missing":
      case "executable_error":
      case "unexpected_executable": return ["unavailable", "cliMissing", "install", "specify"];
      case "authentication_required":
      case "desktop_auth_unavailable": return ["warning", "loginRequired", "login"];
      case "unsupported_cli": return ["warning", "outdated", "upgrade"];
      case "quota_exceeded": return ["warning", "quotaExceeded", "usage"];
      case "connected": return ["available", "connected", "retry"];
      default: return ["unavailable", "disconnected", "retry"];
    }
  }

  function updateConnection() {
    connections.clear();
    for (const [id, entry] of Object.entries(config.agents)) {
      if (entry.enabled !== false) checkAgent(id);
    }
    render();
  }

  async function checkAgent(id, retry = false) {
    const pending = { state: "checking" };
    connections.set(id, pending);
    if (retry) render();
    try {
      while (connections.get(id) === pending && dialog.open) {
        const result = await api("/api/agents/" + encodeURIComponent(id) + "/connection" + (retry ? "?retry=1" : ""), "POST", {});
        retry = false;
        if (connections.get(id) !== pending || !dialog.open) return;
        if (result.state !== "checking") {
          connections.set(id, result);
          render();
          return;
        }
        await new Promise(resolve => setTimeout(resolve, 750));
      }
    } catch {
      if (connections.get(id) === pending && dialog.open) {
        connections.set(id, { state: "unavailable" });
        render();
      }
    }
  }

  async function enableAgent(id, entry) {
    if (writing || draft) return;
    writing = true;
    updateFooter();
    try {
      config = await api("/api/ai/settings", "PUT", {
        revision: config.revision, changes: { agents: { [id]: { ...entry, enabled: true } } },
      });
      if (defaultDraft) defaultDraft.revision = config.revision;
      if (dialog.open) checkAgent(id, true);
    } catch (error) { status.textContent = error.message; }
    finally { writing = false; render(); }
  }

  function agentHelp(id, entry, check, action) {
    const adapter = check.variant || entry.adapter;
    const provider = providers[adapter];
    const help = document.createElement("dialog");
    help.className = "ai-settings-editor ai-agent-help";
    const add = (tag, text) => {
      const node = document.createElement(tag);
      node.textContent = text;
      help.append(node);
      return node;
    };
    const command = text => {
      const code = add("code", text);
      const copy = button("copy", async () => {
        try {
          await navigator.clipboard.writeText(text);
          copy.textContent = tr("copied");
        } catch { window.getSelection().selectAllChildren(code); }
      });
      help.append(copy);
    };
    const title = provider.name + " · " + tr(action);
    help.setAttribute("aria-label", title);
    add("h3", title);
    const bundled = check.code === "desktop_auth_unavailable";
    const extraActions = [];
    let pollTimer;
    if (action === "install" || action === "upgrade" || bundled) {
      if (bundled) add("p", tr("desktopAuthHint"));
      add("p", tr("npmHint"));
      command("npm install -g " + provider.pkg + "@latest");
    }
    if (action === "login") {
      const qoder = adapter === "qoder" || adapter === "qoder-cn";
      const browserLogin = qoder || adapter === "workbuddy" && check.code === "authentication_required";
      add("p", tr(qoder ? "qoderLoginHint" : browserLogin ? "workbuddyBrowserLoginHint"
        : adapter === "workbuddy" ? "workbuddyLogin" : "loginHint"));
      if (browserLogin) {
        const loginStatus = add("p", "");
        loginStatus.setAttribute("role", "status");
        let authorizationLink;
        const authorize = button("authorizeLink", async () => {
          if (authorize.disabled) return;
          authorize.disabled = true;
          authorizationLink?.remove();
          loginStatus.textContent = tr("authorizePreparing");
          let popup;
          try { popup = window.open("about:blank", "_blank"); } catch { /* Fall back to the link below. */ }
          try {
            const started = await api("/api/agents/" + encodeURIComponent(id) + "/login", "POST", {});
            if (!help.isConnected) {
              popup?.close();
              return;
            }
            if (started.state === "completed") {
              popup?.close();
              help.close();
              checkAgent(id, true);
              return;
            }
            if (started.state !== "waiting" || !started.url) throw new Error("authorization_unavailable");
            if (popup) {
              popup.opener = null;
              popup.location.href = started.url;
            } else {
              authorizationLink = document.createElement("a");
              authorizationLink.href = started.url;
              authorizationLink.target = "_blank";
              authorizationLink.rel = "noopener noreferrer";
              authorizationLink.textContent = tr("authorizeLink");
              help.insertBefore(authorizationLink, actions);
            }
            loginStatus.textContent = tr(popup ? "authorizeWaiting" : "authorizeReady");
            const poll = async () => {
              if (!help.isConnected) return;
              try {
                const current = await api("/api/agents/" + encodeURIComponent(id) + "/login");
                if (!help.isConnected) return;
                if (current.state === "completed") {
                  help.close();
                  checkAgent(id, true);
                  return;
                }
                if (current.state === "failed" || current.state === "idle") {
                  authorizationLink?.remove();
                  loginStatus.textContent = tr("authorizeFailed");
                  authorize.disabled = false;
                  return;
                }
                pollTimer = window.setTimeout(poll, 1000);
              } catch {
                pollTimer = window.setTimeout(poll, 2000);
              }
            };
            pollTimer = window.setTimeout(poll, 1000);
          } catch {
            popup?.close();
            authorizationLink?.remove();
            if (!help.isConnected) return;
            loginStatus.textContent = tr("authorizeFailed");
            authorize.disabled = false;
          }
        });
        extraActions.push(authorize);
      } else {
        command((check.command || provider.cli) + (adapter === "workbuddy" ? "" : " login"));
      }
    }
    if (action === "usage") add("p", tr(adapter + "Usage"));
    const link = add("a", tr(action === "usage" ? "usage" : "official"));
    link.href = action === "usage" ? provider.usage : provider.docs;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    const actions = add("div", "");
    actions.className = "ai-actions";
    if (bundled || action === "install") actions.append(button("specify", () => {
      help.close();
      edit("agents", id, entry, true);
    }));
    actions.append(...extraActions, button("retry", () => { help.close(); checkAgent(id, true); }),
      button("close", () => help.close()));
    help.onclose = () => {
      if (pollTimer) window.clearTimeout(pollTimer);
      help.remove();
    };
    document.body.append(help);
    help.showModal();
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
    const actions = document.createElement("div");
    actions.className = "ai-actions";
    if (group === "agents") {
      const check = connections.get(id);
      const [state, label, ...controls] = agentStatus(entry, check);
      const indicator = document.createElement("span");
      indicator.className = "ai-agent-connection";
      indicator.dataset.state = state;
      indicator.setAttribute("role", "status");
      indicator.textContent = tr(label);
      indicator.title = [check?.version, check?.code].filter(Boolean).join(" · ");
      info.append(indicator);
      for (const action of controls) {
        actions.append(button(action, () => {
          if (action === "enabled") return enableAgent(id, entry);
          if (action === "retry") return checkAgent(id, true);
          if (action === "specify") return edit(group, id, entry, true);
          agentHelp(id, entry, check, action);
        }));
      }
    } else if (entry.enabled === false) {
      const disabled = document.createElement("p");
      disabled.textContent = tr("disabled");
      info.append(disabled);
    }
    if (subtitle.textContent) info.append(subtitle);
    row.append(info);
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
          updateFooter();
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
  function edit(group, id, entry = {}, specify = false) {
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
      const name = field("label", "label", entry.label);
      field("enabled", "enabled", entry.enabled !== false);
      if (group === "agents") {
        const adapter = field("adapter", "adapter", entry.adapter || "codex", Object.keys(providers));
        const path = field("executable", "cliPath", config.agent_paths?.[id]);
        path.placeholder = tr("autoDetect");
        const identifier = focus;
        let lastId = "", lastLabel = "";
        const suggest = () => {
          if (id) return;
          const base = adapter.value + "-local";
          let suggestion = base;
          for (let n = 2; Object.hasOwn(config.agents, suggestion); n++) suggestion = base + "-" + n;
          if (!identifier.value || identifier.value === lastId) identifier.value = lastId = suggestion;
          if (!name.value || name.value === lastLabel) name.value = lastLabel = providers[adapter.value].name;
        };
        suggest();
        adapter.onchange = suggest;
        if (specify) focus = path;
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
      if (group === "agents") entry.adapter = value("adapter");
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
      if (!draft.id && Object.hasOwn(config.agents, id)) {
        editorStatus.textContent = tr("duplicate");
        return;
      }
      const path = remove ? "" : value("executable");
      if (path !== (config.agent_paths?.[id] || "") || (path && entry.adapter !== draft.entry.adapter)) {
        changes.agent_paths = { [id]: path || null };
      }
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
    connections.clear();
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
