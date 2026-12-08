// Run one Casebook browser action inside the ego runtime, which supplies request and taskSpace.
// Reuse the browser profile while keeping tab ownership scoped to this execution.

const fs = await import("node:fs/promises");
const file = name => request.directory + "/" + name;
const result = value => console.log("CASEBOOK_EGO_RESULT " + JSON.stringify(value));

/** Reopen only this execution task and refuse actions while the user owns the browser task. */
async function run() {
  const config = JSON.parse(await fs.readFile(file("browser-target.json"), "utf8"));
  const approved = new URL(config.url);
  let space;
  try {
    space = JSON.parse(await fs.readFile(file("ego-space.json"), "utf8"));
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
  }
  if (!space && request.action === "finish") return {};
  if (!space && request.action !== "open") throw new Error("Open the approved page first.");
  const task = space ? await taskSpace(space.id) : await taskSpace(`Casebook execution ${request.directory.split("/").at(-1)}`);
  if (!space) await fs.writeFile(file("ego-space.json"), JSON.stringify({ id: task.spaceId }));
  if (["user", "agentDelegatedToUser"].includes(task.ownership)) {
    throw new Error("The browser task is under user control.");
  }
  if (request.action === "finish") {
    await task.finish({ keep: [] });
    return {};
  }
  const page = task.page("p1");

  /** Allow in-page hash navigation but reject changes to the approved origin or path. */
  async function checkPage() {
    const actual = new URL(await page.url());
    if (actual.origin !== approved.origin || actual.pathname !== approved.pathname) {
      throw new Error("The browser left the approved page. Check the login state or target URL.");
    }
    return actual.href;
  }
  if (request.action === "open") {
    await fs.rm(file("ego-approved"), { force: true });
    await page.goto(approved.href);
    await page.waitForLoadState();
    await checkPage();
    await fs.writeFile(file("ego-approved"), "");
  } else {
    try {
      await fs.access(file("ego-approved"));
    } catch {
      throw new Error("The approved page did not pass its preflight checks.");
    }
    await checkPage();
  }
  const { action, selector, value } = request;
  if (action === "reload") await page.reload();
  else if (action === "fill") await page.fill(selector, value);
  else if (action === "press") await page.press(selector, value);
  else if (action === "click") await page.click(selector, { label: "Run approved case action" });
  else if (action === "double_click") await page.dblclick(selector, { label: "Edit approved case item" });
  else if (action === "hover") await page.hover(selector, { label: "Inspect approved case item" });

  const url = await checkPage();
  if (["fill", "press", "click", "double_click", "hover"].includes(action)) {
    return { url, action, selector, instruction: "Observe the page to verify the result." };
  }
  const snapshot = (await page.snapshot({ scope: "full_page" })).slice(0, 10000);
  const fields = await page.evaluate(() => Array.from(document.querySelectorAll("input, textarea"))
    .filter(element => element.checkVisibility()).slice(0, 50).map(element => ({
      label: element.getAttribute("aria-label") || element.placeholder,
      value: ["text", "search"].includes(element.type) || element.tagName === "TEXTAREA"
        ? element.value.slice(0, 200) : undefined,
      checked: ["checkbox", "radio"].includes(element.type) ? element.checked : undefined,
    })));
  if (request.capture) await page.screenshot({ path: file("browser-screenshot.png") });
  return { url, snapshot, fields };
}

try {
  result(await run());
} catch (error) {
  result({ error: String(error.message || error).split("\n")[0].slice(0, 250) });
}
