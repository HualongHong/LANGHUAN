'use strict';

import test from 'node:test';
import assert from 'node:assert/strict';
import { chmodSync, mkdtempSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { createDiagnosticLogger } from '../lib/diagnostics.js';

function temporaryDirectory() {
  return mkdtempSync(join(tmpdir(), 'langhuan-dsh-diagnostics-'));
}

test('诊断清理换行并限制单行长度，POSIX 权限收紧', () => {
  const root = temporaryDirectory();
  const directory = join(root, '.langhuan');
  const path = join(directory, 'dsh-plugin.log');
  const log = createDiagnosticLogger(path);

  log('first\nFORGED-ENTRY');
  log('x'.repeat(5000));

  const lines = readFileSync(path, 'utf8').trim().split('\n');
  assert.equal(lines.length, 2);
  assert.match(lines[0], /first FORGED-ENTRY/);
  assert.equal(lines[1].includes('\n'), false);
  assert.ok(lines[1].length <= 4030);
  if (process.platform !== 'win32') {
    assert.equal(statSync(directory).mode & 0o777, 0o700);
    assert.equal(statSync(path).mode & 0o777, 0o600);
  }
});

test('日志按大小轮转且只保留一份备份', () => {
  const root = temporaryDirectory();
  const path = join(root, 'dsh-plugin.log');
  writeFileSync(path, 'old-log', { encoding: 'utf8', mode: 0o644 });
  chmodSync(path, 0o644);
  const log = createDiagnosticLogger(path, { maxBytes: 180 });

  for (let i = 0; i < 12; i += 1) log(`entry-${i}-${'x'.repeat(60)}`);

  assert.deepEqual(readdirSync(root).sort(), ['dsh-plugin.log', 'dsh-plugin.log.1']);
  assert.ok(statSync(path).size <= 180);
  assert.ok(statSync(`${path}.1`).size > 0);
  assert.match(readFileSync(path, 'utf8'), /entry-11-/);
  if (process.platform !== 'win32') {
    assert.equal(statSync(path).mode & 0o777, 0o600);
    assert.equal(statSync(`${path}.1`).mode & 0o777, 0o600);
  }
});

test('日志路径不可写时静默失败', () => {
  const root = temporaryDirectory();
  const parentFile = join(root, 'not-a-directory');
  writeFileSync(parentFile, 'x', 'utf8');
  const log = createDiagnosticLogger(join(parentFile, 'dsh-plugin.log'));
  assert.doesNotThrow(() => log('ignored'));
});

test('volatile 配置读取异常不中断 apply，诊断不记录异常正文', async () => {
  const home = temporaryDirectory();
  const previousHome = process.env.HOME;
  const previousProfile = process.env.USERPROFILE;
  process.env.HOME = home;
  process.env.USERPROFILE = home;
  const { apply } = await import('../lib/index.js');
  const { DEFAULT_PROVIDERS } = await import('@langhuan/plugin-core');
  const effects = [];
  let provided = false;
  const ctx = {
    logger: { error() {}, info() {}, debug() {} },
    get: () => undefined,
    provide: () => { provided = true; },
    effect: (callback) => {
      const cleanup = callback();
      if (typeof cleanup === 'function') effects.push(cleanup);
    },
  };
  const config = {
    providers: structuredClone(DEFAULT_PROVIDERS),
    annotationProvider: 'deepseek',
    decisionProvider: 'deepseek',
    skillsDir: {
      get() {
        throw new Error('SENSITIVE-DIAGNOSTIC-TEXT');
      },
    },
  };

  try {
    assert.doesNotThrow(() => apply(ctx, config));
    assert.equal(provided, true);
    const text = readFileSync(join(home, '.langhuan', 'dsh-plugin.log'), 'utf8');
    assert.match(text, /SYNC-FAIL trigger=boot error=Error code=unknown/);
    assert.equal(text.includes('SENSITIVE-DIAGNOSTIC-TEXT'), false);
  } finally {
    for (const cleanup of effects) cleanup();
    if (previousHome === undefined) delete process.env.HOME;
    else process.env.HOME = previousHome;
    if (previousProfile === undefined) delete process.env.USERPROFILE;
    else process.env.USERPROFILE = previousProfile;
  }
});


test('正常 apply 完成 boot 同步并写入安全诊断', async () => {
  const home = temporaryDirectory();
  const skillsDir = temporaryDirectory();
  const previousHome = process.env.HOME;
  const previousProfile = process.env.USERPROFILE;
  process.env.HOME = home;
  process.env.USERPROFILE = home;
  const { apply } = await import('../lib/index.js');
  const {
    DEFAULT_ANNOTATION_PROVIDER,
    DEFAULT_DECISION_PROVIDER,
    DEFAULT_PROVIDERS,
  } = await import('@langhuan/plugin-core');
  const effects = [];
  let service;
  const ctx = {
    logger: { error() {}, info() {}, debug() {} },
    get: () => undefined,
    provide: (_name, value) => { service = value; },
    effect: (callback) => {
      const cleanup = callback();
      if (typeof cleanup === 'function') effects.push(cleanup);
    },
  };

  try {
    apply(ctx, {
      providers: structuredClone(DEFAULT_PROVIDERS),
      annotationProvider: DEFAULT_ANNOTATION_PROVIDER,
      decisionProvider: DEFAULT_DECISION_PROVIDER,
      skillsDir,
    });
    const providers = JSON.parse(readFileSync(service.path, 'utf8'));
    assert.equal(providers.providers.length, 11);
    assert.equal(providers.annotation_provider, DEFAULT_ANNOTATION_PROVIDER);
    const text = readFileSync(join(home, '.langhuan', 'dsh-plugin.log'), 'utf8');
    assert.match(text, /BOOT apply start/);
    assert.match(text, /SYNC-OK trigger=boot/);
  } finally {
    for (const cleanup of effects) cleanup();
    if (previousHome === undefined) delete process.env.HOME;
    else process.env.HOME = previousHome;
    if (previousProfile === undefined) delete process.env.USERPROFILE;
    else process.env.USERPROFILE = previousProfile;
  }
});
