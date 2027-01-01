import path from 'node:path';

/** src-python/.venv 里的 Python 解释器：Windows 在 Scripts\，macOS / Linux 在 bin/。 */
export function venvPython(repo, platform = process.platform) {
  const venv = path.join(repo, 'src-python', '.venv');
  return platform === 'win32' ? path.join(venv, 'Scripts', 'python.exe') : path.join(venv, 'bin', 'python');
}
