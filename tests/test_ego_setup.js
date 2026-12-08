const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;

async function fixture(t, actualUrl) {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'casebook-setup-'));
  t.after(() => fs.rm(directory, { recursive: true, force: true }));
  const target = 'https://example.test/todos/';
  await fs.writeFile(path.join(directory, 'browser-target.json'), JSON.stringify({ url: target, empty_selector: '.todo-list li' }));
  const calls = [];
  const page = {
    async goto(url) { calls.push(['goto', url]); }, async waitForLoadState() {},
    async url() { return actualUrl || target; },
    async snapshot() { return 'Existing unrelated todo; new todo input is available'; },
    async evaluate(_fn, selector) { return selector ? true : []; },
    async fill(selector, value) { calls.push(['fill', selector, value]); },
  };
  const script = new AsyncFunction('request', 'taskSpace', 'console',
    await fs.readFile(path.join(__dirname, '../casebook/ai/ego_step.js'), 'utf8'));
  async function run(action, args = {}) {
    let result;
    await script({ directory, action, ...args }, async () => ({
      spaceId: 1, ownership: 'agent', page: () => page,
    }), { log(line) { result = JSON.parse(line.slice('CASEBOOK_EGO_RESULT '.length)); } });
    return result;
  }
  return { run, calls };
}

test('existing data and legacy empty-selector config do not prevent the Agent preparing prerequisites', async t => {
  const { run, calls } = await fixture(t);
  const opened = await run('open');
  assert.equal(opened.error, undefined);
  assert.match(opened.snapshot, /Existing unrelated todo/);
  const prepared = await run('fill', { selector: '.new-todo', value: 'unique test todo' });
  assert.equal(prepared.error, undefined);
  assert.deepEqual(calls.at(-1), ['fill', '.new-todo', 'unique test todo']);
  assert.equal((await run('observe')).error, undefined);
});

test('removing the empty-list gate still checks the approved page target', async t => {
  const { run } = await fixture(t, 'https://other.test/');
  assert.match((await run('open')).error, /left the approved page/);
  assert.match((await run('fill', { selector: '.new-todo', value: 'test' })).error, /preflight/);
});
