const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const source = fs.readFileSync(path.join(__dirname, '../casebook/static/ai-settings.js'), 'utf8');

function settings(readyState, language = 'en') {
  const nodes = new Map();
  const events = new Map();
  function getElementById(id) {
    if (!nodes.has(id)) nodes.set(id, {
      value: '', textContent: '', listeners: {},
      addEventListener(name, callback) { this.listeners[name] = callback; },
      setAttribute() {},
    });
    return nodes.get(id);
  }
  getElementById('languageToggle').value = language;
  getElementById('aiSettingsOpenLabel').textContent = 'AI settings';
  vm.runInNewContext(source, {
    document: { readyState, getElementById, addEventListener(name, callback) { events.set(name, callback); } },
  });
  return { nodes, events };
}

test('saved Chinese is rendered on page initialization without opening AI settings', () => {
  const { nodes, events } = settings('loading');
  // The main workbench restores the saved selection in its earlier DOMContentLoaded handler.
  nodes.get('languageToggle').value = 'zh-CN';
  events.get('DOMContentLoaded')();
  assert.equal(nodes.get('aiSettingsOpenLabel').textContent, 'AI 配置');
  assert.equal(nodes.get('aiSettingsTitle').textContent, 'AI 配置');
  assert.equal(nodes.get('aiSettingsDiscard').textContent, '取消');
  nodes.get('languageToggle').value = 'en';
  nodes.get('languageToggle').listeners.change();
  assert.equal(nodes.get('aiSettingsOpenLabel').textContent, 'AI settings');
  nodes.get('languageToggle').value = 'zh-CN';
  nodes.get('languageToggle').listeners.change();
  assert.equal(nodes.get('aiSettingsOpenLabel').textContent, 'AI 配置');
});

test('a settings script loaded after DOM initialization renders the current language immediately', () => {
  const { nodes, events } = settings('complete', 'zh-CN');
  assert.equal(events.size, 0);
  assert.equal(nodes.get('aiSettingsOpenLabel').textContent, 'AI 配置');
});
