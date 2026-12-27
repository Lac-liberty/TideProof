/**
 * TideProof 验潮 — Host-side DSH plugin.
 *
 * Registers one model-facing tool. The numerical and rule work happens in the bundled
 * local Python engine; this adapter only resolves the workspace, starts the engine,
 * and returns a compact, typed summary plus paths to the full local reports.
 */
import { execFile, spawnSync } from 'node:child_process';
import { existsSync, realpathSync, statSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const execFileAsync = promisify(execFile);
const here = path.dirname(fileURLToPath(import.meta.url));
const enginePath = path.join(here, 'engine', 'cli.py');

export const name = 'tideproof';
export const inject = ['tools', 'workingDirectory'];

function emptyFailure(message) {
  return {
    ok: false,
    audit_id: '',
    verdict_label: '',
    verdict_title: '',
    headline: '',
    fail_count: 0,
    warn_count: 0,
    pass_count: 0,
    manual_count: 0,
    highlights: [],
    report_path: '',
    report_html_path: '',
    report_checklist_path: '',
    error: message || '未知错误',
  };
}

function humanSummary(value) {
  if (!value.ok) {
    return `验潮 TideProof 未能完成核验：${value.error}`;
  }
  const lines = [
    `验潮 TideProof｜${value.verdict_label} · ${value.verdict_title}`,
    value.headline,
    `检查结果：高风险 ${value.fail_count} 项 · 待确认 ${value.warn_count} 项 · 通过 ${value.pass_count} 项 · 需人工 ${value.manual_count} 项`,
  ];
  if (value.highlights.length > 0) {
    lines.push('优先阅读：');
    for (const item of value.highlights) {
      lines.push(`- [${item.status_label}] ${item.id} ${item.title}：${item.summary}`);
    }
  }
  lines.push(`完整报告（Markdown）：${value.report_path}`);
  lines.push(`可视化报告（HTML，直接用浏览器打开）：${value.report_html_path}`);
  lines.push(`逐项复核清单：${value.report_checklist_path}`);
  lines.push('提醒：绿色只表示本规则内复算一致；黄色/红色项须由作者或教师确认，本工具不替代正式审图。');
  return lines.join('\n');
}

function rawFailure(error, exec) {
  const message = error instanceof Error ? error.message : String(error);
  try {
    if (exec && typeof exec.deferContext === 'function') {
      // No session events are fabricated here; the failure is visible in the tool result.
    }
  } catch {
    // Best-effort only.
  }
  return emptyFailure(message);
}

export function apply(ctx, config = {}) {
  let cachedPython = null;

  function pythonCandidates() {
    const candidates = [];
    const add = (command, prefix = [], label = command) => {
      if (!command) return;
      const key = `${command}\u0000${prefix.join('\u0000')}`;
      if (!candidates.some((item) => item.key === key)) {
        candidates.push({ key, command, prefix, label });
      }
    };
    add(process.env.TIDEPROOF_PYTHON, [], 'TIDEPROOF_PYTHON');
    add(config?.pythonPath, [], 'config.pythonPath');
    if (process.platform === 'win32') {
      add(
        path.join(
          os.homedir(),
          '.dsh',
          'dsh-runtimes',
          'dsh-primary-runtime',
          'dependencies',
          'python',
          'python.exe',
        ),
        [],
        'DSH bundled Python',
      );
      add('python', [], 'python on PATH');
      add('py', ['-3'], 'py launcher');
    } else {
      add('python3', [], 'python3 on PATH');
      add('python', [], 'python on PATH');
    }
    return candidates;
  }

  function resolvePython() {
    if (cachedPython !== null) return cachedPython;
    for (const candidate of pythonCandidates()) {
      try {
        const result = spawnCheck(candidate.command, candidate.prefix);
        if (result) {
          cachedPython = candidate;
          return candidate;
        }
      } catch {
        // Try the next interpreter.
      }
    }
    return null;
  }

  function spawnCheck(command, prefix) {
    // Kept synchronous on purpose: resolving the interpreter is rare and local.
    const probe = spawnSync(command, [...prefix, '-c', 'import docx, pypdf'], {
      encoding: 'utf8',
      timeout: 12000,
      windowsHide: true,
    });
    return probe.status === 0;
  }

  ctx.tools.register({
    name: 'tideproof_audit',
    description:
      '用「验潮 TideProof」对当前工作区内的港口规划与布置课程设计做提交前核验。自动读取任务书、计算书 DOCX 与总平面图 PDF，独立复算关键公式，对照内置的 JTS 165—2025 规则包检查取值/公式/结论风险，并核对图文文字层一致性，输出带原文证据的本地报告。适用：用户说“核验课设/查错/看看能不能交/对照规范检查”等。结果仅是提交前预审，不替代正式审图或教师评分；失败项是需优先处理的高风险，待确认项仍需人工判断。',
    parameters: {
      type: 'object',
      additionalProperties: false,
      properties: {
        project_dir: {
          type: 'string',
          description:
            '包含任务书、计算书 DOCX 与总平面图 PDF 的项目文件夹。可填当前工作区内的相对路径，默认 materials。',
          default: 'materials',
        },
      },
    },
    output: {
      schema: {
        type: 'object',
        additionalProperties: false,
        properties: {
          ok: { type: 'boolean' },
          audit_id: { type: 'string' },
          verdict_label: { type: 'string' },
          verdict_title: { type: 'string' },
          headline: { type: 'string' },
          fail_count: { type: 'integer' },
          warn_count: { type: 'integer' },
          pass_count: { type: 'integer' },
          manual_count: { type: 'integer' },
          highlights: {
            type: 'array',
            items: {
              type: 'object',
              additionalProperties: false,
              properties: {
                id: { type: 'string' },
                status: { type: 'string' },
                status_label: { type: 'string' },
                title: { type: 'string' },
                summary: { type: 'string' },
                action: { type: 'string' },
              },
            },
          },
          report_path: { type: 'string' },
          report_html_path: { type: 'string' },
          report_checklist_path: { type: 'string' },
          error: { type: 'string' },
        },
      },
      render(_args, value) {
        return [{ type: 'text', text: humanSummary(value) }];
      },
    },
    timeoutMs: 120000,
    isConcurrencySafe() {
      return true;
    },
    presentCall(args) {
      const projectDir = typeof args?.project_dir === 'string' ? args.project_dir : 'materials';
      return {
        card: 'generic',
        title: '验潮 TideProof · 课设交付核验',
        kind: 'execute',
        rawInput: { project_dir: projectDir },
      };
    },
    async execute(args, exec) {
      try {
        const rawInput =
          args && typeof args === 'object' && typeof args.project_dir === 'string'
            ? args.project_dir.trim()
            : 'materials';
        if (!rawInput) throw new Error('project_dir 不能为空');

        let workspaceRoot = process.cwd();
        try {
          const session = exec?.agent?.session;
          if (session) workspaceRoot = ctx.workingDirectory.get(session) || workspaceRoot;
        } catch {
          // Fall back to the host process directory when no session working directory is available.
        }
        const realRoot = realpathSync(workspaceRoot);
        const unresolved = path.isAbsolute(rawInput) ? rawInput : path.resolve(realRoot, rawInput);
        if (!existsSync(unresolved)) {
          throw new Error(`找不到项目目录：${unresolved}。请把任务书、计算书 DOCX 与总平面 PDF 放进该目录后重试。`);
        }
        const projectDir = realpathSync(unresolved);
        if (!statSync(projectDir).isDirectory()) throw new Error(`project_dir 不是目录：${projectDir}`);
        const relative = path.relative(realRoot, projectDir);
        if (relative.startsWith('..') || path.isAbsolute(relative)) {
          throw new Error('为了限制读取范围，请把要核验的材料放在当前工作区目录内。');
        }

        const python = resolvePython();
        if (!python) {
          throw new Error(
            '未找到带 python-docx 与 pypdf 的 Python。请使用 DSH 自带运行时，或设置环境变量 TIDEPROOF_PYTHON 为可用解释器路径。',
          );
        }

        const options = {
          cwd: realRoot,
          encoding: 'utf8',
          env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONUTF8: '1' },
          timeout: 110000,
          maxBuffer: 16 * 1024 * 1024,
          windowsHide: true,
        };
        let stdout;
        try {
          const result = await execFileAsync(python.command, [...python.prefix, '-X', 'utf8', enginePath, projectDir], options);
          stdout = result.stdout;
        } catch (error) {
          stdout = error?.stdout;
          if (!stdout) {
            const stderr = String(error?.stderr || '');
            throw new Error(`核验引擎启动失败：${stderr.slice(0, 500) || error?.message || '未知错误'}`);
          }
        }
        const lines = String(stdout || '')
          .split(/\r?\n/)
          .map((line) => line.trim())
          .filter(Boolean);
        let parsed;
        try {
          parsed = JSON.parse(lines[lines.length - 1] || '{}');
        } catch {
          throw new Error('核验引擎返回了无法解析的输出。');
        }
        if (!parsed.ok) return emptyFailure(parsed.error || '核验未完成');

        const highlights = (parsed.top_findings || []).map((item) => ({
          id: String(item.id || ''),
          status: String(item.status || ''),
          status_label: String(item.status_label || ''),
          title: String(item.title || ''),
          summary: String(item.summary || ''),
          action: String(item.action || ''),
        }));
        const counts = parsed.counts || {};
        return {
          ok: true,
          audit_id: String(parsed.audit_id || ''),
          verdict_label: String(parsed.verdict?.label || ''),
          verdict_title: String(parsed.verdict?.title || ''),
          headline: String(parsed.verdict?.description || ''),
          fail_count: Number(counts.fail || 0),
          warn_count: Number(counts.warn || 0),
          pass_count: Number(counts.pass || 0),
          manual_count: Number(counts.manual || 0),
          highlights,
          report_path: String(parsed.report_path || ''),
          report_html_path: String(parsed.report_html_path || ''),
          report_checklist_path: String(parsed.review_checklist_path || ''),
          error: '',
        };
      } catch (error) {
        return rawFailure(error, exec);
      }
    },
  });
}
