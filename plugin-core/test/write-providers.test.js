import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';

import {
  DEFAULT_ANNOTATION_PROVIDER,
  DEFAULT_DECISION_PROVIDER,
  DEFAULT_PROVIDERS,
  resolveProvidersPath,
  syncProvidersJson,
  validateConfig,
} from '../lib/index.js';

function validConfig() {
  return {
    providers: structuredClone(DEFAULT_PROVIDERS),
    annotationProvider: DEFAULT_ANNOTATION_PROVIDER,
    decisionProvider: DEFAULT_DECISION_PROVIDER,
  };
}

function temporarySkillsDir() {
  return mkdtempSync(join(tmpdir(), 'langhuan-core-'));
}

test('损坏的 providers.json 不会被静默重建', () => {
  const root = temporarySkillsDir();
  const target = resolveProvidersPath(root);
  mkdirSync(dirname(target), { recursive: true });
  writeFileSync(target, '{not json', 'utf8');

  assert.throws(() => syncProvidersJson(root, validConfig()), SyntaxError);
  assert.equal(readFileSync(target, 'utf8'), '{not json');
  assert.deepEqual(readdirSync(dirname(target)), ['providers.json']);
});

test('唯一临时文件不会覆盖旧 .tmp，成功后不留下新临时文件', () => {
  const root = temporarySkillsDir();
  const target = resolveProvidersPath(root);
  mkdirSync(dirname(target), { recursive: true });
  writeFileSync(`${target}.tmp`, 'sentinel', 'utf8');

  const result = syncProvidersJson(root, validConfig());

  assert.equal(result.changed, true);
  assert.equal(readFileSync(`${target}.tmp`, 'utf8'), 'sentinel');
  assert.deepEqual(readdirSync(dirname(target)).sort(), ['providers.json', 'providers.json.tmp']);
  if (process.platform !== 'win32') assert.equal(statSync(target).mode & 0o777, 0o600);
});

test('apiKeyEnv 必须是可移植的环境变量名', () => {
  for (const value of ['1KEY', 'KEY-WITH-DASH', 'KEY=OTHER', 'KEY\nINJECTED=1', 'KEY WITH SPACE']) {
    const config = validConfig();
    config.providers.deepseek.apiKeyEnv = value;
    assert.ok(validateConfig(config).some((error) => error.includes('apiKeyEnv')), value);
  }
  for (const value of ['_PRIVATE_KEY', 'KEY2', 'lower_case']) {
    const config = validConfig();
    config.providers.deepseek.apiKeyEnv = value;
    assert.deepEqual(validateConfig(config), [], value);
  }
});

test('Base URL 拒绝内嵌账号密码，避免把凭据写入配置', () => {
  for (const value of ['https://user:secret@example.com/v1', 'https://token@example.com/v1']) {
    const config = validConfig();
    config.providers.deepseek.baseUrl = value;
    assert.ok(validateConfig(config).some((error) => error.includes('baseUrl')), value);
  }
});
