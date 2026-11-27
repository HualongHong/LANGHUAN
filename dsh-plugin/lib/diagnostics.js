import {
  appendFileSync,
  chmodSync,
  mkdirSync,
  renameSync,
  rmSync,
  statSync,
} from 'node:fs';
import { dirname } from 'node:path';

const DEFAULT_MAX_BYTES = 256 * 1024;
const MAX_LINE_LENGTH = 4000;

export function createDiagnosticLogger(path, { maxBytes = DEFAULT_MAX_BYTES } = {}) {
  const directory = dirname(path);
  const backup = `${path}.1`;
  return (line) => {
    try {
      mkdirSync(directory, { recursive: true, mode: 0o700 });
      chmodSync(directory, 0o700);
      const clean = String(line).replace(/[\r\n\u2028\u2029]+/g, ' ').slice(0, MAX_LINE_LENGTH);
      const entry = `[${new Date().toISOString()}] ${clean}\n`;
      try {
        const size = statSync(path).size;
        if (size > 0 && size + Buffer.byteLength(entry, 'utf8') > maxBytes) {
          rmSync(backup, { force: true });
          renameSync(path, backup);
          chmodSync(backup, 0o600);
        }
      } catch (error) {
        if (error?.code !== 'ENOENT') throw error;
      }
      appendFileSync(path, entry, { encoding: 'utf8', mode: 0o600 });
      chmodSync(path, 0o600);
    } catch {
      // 诊断失败不得影响宿主启动或配置同步。
    }
  };
}
