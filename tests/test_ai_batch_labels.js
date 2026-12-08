const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const test = require('node:test');
const source = fs.readFileSync(require('node:path').join(__dirname, '../casebook/static/ai-batch.js'), 'utf8');
const helpers = source.slice(source.indexOf('  function outcomeLabel('), source.indexOf('  function renderBatch('));
const context = vm.createContext({ text: (_en, zh) => zh });
vm.runInContext(helpers, context);

test('result tags show the execution outcome independently of adoption', () => {
  for (const state of ['candidate', 'accepted', 'rejected']) {
    for (const status of ['passed', 'failed', 'blocked']) {
      assert.equal(context.outcomeFor({ state, record: { candidate: { status } } }), status);
    }
  }
});

test('queued, running and error states have explicit result labels', () => {
  for (const [state, label] of Object.entries({ queued: '排队中', running: '执行中', error: '错误',
    passed: '通过', failed: '失败', blocked: '阻塞', cancelled: '未执行', interrupted: '已中断' })) {
    assert.equal(context.outcomeLabel(context.outcomeFor({ state })), label);
  }
});
