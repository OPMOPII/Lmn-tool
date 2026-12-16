import crypto from 'node:crypto';
import { execFile } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { promisify } from 'node:util';
import zlib from 'node:zlib';
import { generateAiText } from './geminiService.ts';

const execFileAsync = promisify(execFile);

export const VERSION = '2.4.0';
export const APP_NAME = 'Lmn Tool';
export const UPDATE_REPO = 'OPMOPII/Lmn-tool';
export const UPDATE_BRANCH = 'main';
export const UPDATE_TIMEOUT_MS = 10_000;

export const LMN_HOME = path.join(os.tmpdir(), 'lmn-tool-home');
const DATA_DIR = path.join(LMN_HOME, '.local', 'share', 'lmn-tool');
const CONFIG_DIR = path.join(LMN_HOME, '.config', 'lmn-tool');
const CONFIG_FILE = path.join(CONFIG_DIR, 'config.json');
const CACHE_DIR = path.join(LMN_HOME, '.cache', 'lmn-tool');
const NOTES_FILE = path.join(DATA_DIR, 'notes.txt');
const HISTORY_FILE = path.join(DATA_DIR, 'history.json');
const WORKSPACES_DIR = path.join(DATA_DIR, 'workspaces');
const PROJECTS_DIR = path.join(LMN_HOME, 'Projects');
const BACKUPS_DIR = path.join(LMN_HOME, 'LmnBackups');

export interface WizardState {
  step:
    | 'name'
    | 'type'
    | 'lang'
    | 'check-tool'
    | 'pkg'
    | 'readme'
    | 'git'
    | 'src'
    | 'runnable';
  name?: string;
  projectType?: string;
  language?: string;
  packageName?: string;
  withReadme?: boolean;
  withGit?: boolean;
  withSrc?: boolean;
  runnable?: boolean;
}

export interface CommandResult {
  stdout: string;
  stderr: string;
  exitCode: number;
  command: string;
  durationMs: number;
  meta?: {
    timerSeconds?: number;
    backupFile?: string;
    downloadUrl?: string;
    downloadName?: string;
    promptType?:
      | 'clean-confirm'
      | 'clean-smart-confirm'
      | 'notes-clear-confirm'
      | 'create-name'
      | 'notes-add'
      | 'install-action'
      | 'remove-confirm'
      | 'all-update-confirm'
      | 'history-undo-confirm'
      | 'backup-restore-confirm'
      | 'fix-confirm'
      | 'deploy-confirm'
      | 'profile-install-confirm'
      | 'import-confirm'
      | 'wizard';
    promptLabel?: string;
    options?: string[];
    defaultValue?: string;
    pkgName?: string;
    wizard?: WizardState;
    clearScreen?: boolean;
  };
}

interface LmnConfig {
  projects_dir: string;
  default_branch: string;
  ai_model: string;
  package_prefix: string;
  color: boolean;
}

const DEFAULT_CONFIG: LmnConfig = {
  projects_dir: '~/Projects',
  default_branch: 'main',
  ai_model: 'gemini-4-hydrogen',
  package_prefix: 'com.lmn',
  color: true,
};

const PROJECT_TYPES = ['Android', 'Website', 'Script', 'Library', 'CLI Tool'];
const LANGUAGES_BY_TYPE: Record<string, string[]> = {
  Android: ['Kotlin', 'Java', 'Flutter'],
  Website: ['HTML/CSS/JS', 'React', 'Next.js', 'Vite'],
  Script: ['Python', 'Bash', 'Node.js', 'Go'],
  Library: ['Python', 'Node.js', 'Kotlin'],
  'CLI Tool': ['Python', 'Node.js', 'Bash', 'Go'],
};

function paint(text: string, code: string): string {
  return `\x1b[${code}m${text}\x1b[0m`;
}

function ok(message: string): string {
  return paint('[OK] ', '32;1') + message;
}

function warn(message: string): string {
  return paint('[!]  ', '33;1') + message;
}

function errLine(message: string): string {
  return paint('[ERR] ', '31;1') + message;
}

function infoLine(message: string): string {
  return paint('[*]  ', '36;1') + message;
}

function title(message: string): string {
  return `\n${paint(message, '36;1')}\n${paint('─'.repeat(Math.max(12, message.length)), '36')}`;
}

export function humanBytes(size: number): string {
  let value = Number(size);
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  for (const unit of units) {
    if (value < 1024 || unit === 'TB') {
      return `${value.toFixed(1)} ${unit}`;
    }
    value /= 1024;
  }
  return `${value.toFixed(1)} TB`;
}

function htmlEscape(value: string): string {
  return value
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

function ensureSandboxSeeded(): void {
  fs.mkdirSync(LMN_HOME, { recursive: true });
  fs.mkdirSync(DATA_DIR, { recursive: true });
  fs.mkdirSync(CONFIG_DIR, { recursive: true });
  fs.mkdirSync(PROJECTS_DIR, { recursive: true });
}

function loadConfig(): LmnConfig {
  if (fs.existsSync(CONFIG_FILE)) {
    try {
      const parsed = JSON.parse(fs.readFileSync(CONFIG_FILE, 'utf-8')) as Partial<LmnConfig>;
      return { ...DEFAULT_CONFIG, ...parsed };
    } catch {
      return { ...DEFAULT_CONFIG };
    }
  }
  return { ...DEFAULT_CONFIG };
}

function saveConfig(cfg: LmnConfig): void {
  fs.mkdirSync(CONFIG_DIR, { recursive: true });
  fs.writeFileSync(CONFIG_FILE, JSON.stringify(cfg, null, 2) + '\n', 'utf-8');
}

function expandPath(rawPath: string): string {
  if (rawPath === '~') return LMN_HOME;
  if (rawPath.startsWith('~/')) return path.resolve(LMN_HOME, rawPath.slice(2));
  return path.resolve(process.cwd(), rawPath);
}

function isWithinAllowedRoots(target: string): boolean {
  const resolved = path.resolve(target);
  const allowedRoots = [path.resolve(process.cwd()), path.resolve(LMN_HOME)];
  return allowedRoots.some(
    (root) => resolved === root || resolved.startsWith(root + path.sep),
  );
}

function formatDisplayPath(resolvedPath: string): string {
  const homeResolved = path.resolve(LMN_HOME);
  if (resolvedPath === homeResolved) return '~';
  if (resolvedPath.startsWith(homeResolved + path.sep)) {
    return '~/' + path.relative(homeResolved, resolvedPath);
  }
  const cwdResolved = path.resolve(process.cwd());
  if (resolvedPath === cwdResolved) return '.';
  if (resolvedPath.startsWith(cwdResolved + path.sep)) {
    return './' + path.relative(cwdResolved, resolvedPath);
  }
  return resolvedPath;
}

export function tokenizeCommand(input: string): string[] {
  const tokens: string[] = [];
  let current = '';
  let quote: '"' | "'" | null = null;
  let escaping = false;

  for (let i = 0; i < input.length; i += 1) {
    const ch = input[i];
    if (escaping) {
      current += ch;
      escaping = false;
      continue;
    }
    if (ch === '\\' && quote !== "'") {
      escaping = true;
      continue;
    }
    if (quote) {
      if (ch === quote) quote = null;
      else current += ch;
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      continue;
    }
    if (/\s/.test(ch)) {
      if (current.length > 0) {
        tokens.push(current);
        current = '';
      }
      continue;
    }
    current += ch;
  }
  if (current.length > 0) tokens.push(current);
  return tokens;
}

function showBanner(cols = 80): string {
  if (cols < 44) {
    return `${paint(`== ${APP_NAME} v${VERSION} ==`, '35;1')}\n${paint('Termux & Linux Developer CLI', '36')}`;
  }
  const art = paint(
    ` _                _____           _
| |    _ __ ___  |_   _|__   ___ | |
| |   | '_ \` _ \\   | |/ _ \\ / _ \\| |
| |___| | | | | |  | | (_) | (_) | |
|_____|_| |_| |_|  |_|\\___/ \\___/|_|`,
    '35;1',
  );
  return `${art}\n${paint(`${APP_NAME} v${VERSION}`, '36;1')}`;
}

interface HelpSection {
  label: string;
  commands: Array<[string, string]>;
}

const HELP_SECTIONS: Record<string, HelpSection> = {
  core: {
    label: 'Core',
    commands: [
      ['help [section]', 'Show grouped commands or filter by section'],
      ['version', 'Show Lmn Tool version and build info'],
      ['status [--check]', 'Show environment status summary'],
      ['upgrade check', 'Check Lmn & tool updates safely'],
      ['update [core|plugins|all]', 'Update Lmn core and/or plugins'],
      ['all update [-y]', 'Update Lmn Tool and all installed dev tools'],
      ['doctor [--json]', 'Full check: SDKs, env, storage & net'],
      ['export [file]', 'Export tools & settings to ZIP'],
      ['import <zip>', 'Restore settings & tools from ZIP'],
      ['config [show|get|set|reset]', 'Inspect or update configuration'],
      ['history [undo]', 'Show action history or undo the last change'],
      ['self-test', 'Run built-in verification & smoke tests'],
    ],
  },
  sandbox: {
    label: 'Sandbox',
    commands: [
      ['sandbox python -c CODE', 'Run isolated Python code safely'],
      ['sandbox node -c CODE', 'Run isolated Node.js code safely'],
      ['sandbox python <file>', 'Execute Python script in sandbox'],
      ['sandbox node <file>', 'Execute Node script in sandbox'],
    ],
  },
  mcp: {
    label: 'MCP Server',
    commands: [
      ['mcp start [--remote|--stdio]', 'Start MCP server (local, remote, stdio)'],
      ['mcp stop', 'Stop background MCP server'],
      ['mcp restart', 'Restart background MCP server'],
      ['mcp status [--json]', 'Show MCP mode, TLS & endpoint'],
      ['mcp tools [--json]', 'List all registered MCP tools'],
      ['mcp token create <name>', 'Issue Bearer token for remote MCP'],
      ['mcp token list|rotate|revoke', 'Manage MCP authentication tokens'],
      ['mcp bundle [out.zip]', 'Build ChatGPT Plugin & MCP ZIP'],
    ],
  },
  project: {
    label: 'Project',
    commands: [
      ['new [name] [--template T]', 'Smart interactive project & template wizard'],
      ['template list', 'List reusable project templates'],
      ['analyze [path]', 'Detect project type, SDKs & gaps'],
      ['detect [path]', 'Detect stack & missing dependencies'],
      ['fix [path] [-y]', 'Smart auto-fix or AI error fix'],
      ['deploy [path] [-y]', 'Build & package APK, web or release'],
      ['project doctor [target]', 'Inspect project dependencies, Git & files'],
      ['open <name>', 'Show project path and files'],
      ['list [path]', 'List projects in ~/Projects (alias: projects)'],
      ['rename <old> <new>', 'Rename a project folder'],
      ['delete <name> [-y]', 'Delete a project folder'],
      ['search <query>', 'Search projects by name'],
    ],
  },
  workspace: {
    label: 'Workspace',
    commands: [
      ['workspace list', 'List workspace presets & saved stacks'],
      ['workspace create <name>', 'Create a developer stack preset'],
      ['workspace check [name]', 'Check readiness of workspace tools'],
      ['profile [name]', 'Inspect or apply a developer profile'],
    ],
  },
  install: {
    label: 'Install Manager',
    commands: [
      ['install <package>', 'Check, install, or update a dev tool'],
      ['install info <package>', 'Show size, requirements & version info'],
      ['install --help', 'List all available languages, SDKs & tools'],
      ['installed', 'Show installed vs missing dev tools'],
      ['remove <package>', 'Remove a tool with confirmation prompt'],
    ],
  },
  github: {
    label: 'GitHub',
    commands: [
      ['clone <repo> [dest]', 'Clone repository or owner/repo shorthand'],
      ['github status', 'Show concise Git status & remotes'],
      ['pull [remote] [branch]', 'Pull latest commits'],
      ['push [remote] [branch]', 'Push commits to remote'],
      ['sync', 'Fetch --all --prune & pull --rebase'],
      ['release <tag>', 'Create Git tag / GitHub release'],
    ],
  },
  android: {
    label: 'Android',
    commands: [
      ['build [task]', 'Build Android project (./gradlew assembleDebug)'],
      ['apk [path]', 'Scan and inspect generated APK files'],
      ['sign <apk>', 'Sign APK with apksigner or jarsigner'],
      ['gradle <args...>', 'Run ./gradlew or system gradle'],
      ['adb <args...>', 'Run adb (default: adb devices)'],
    ],
  },
  bridge: {
    label: 'Android Bridge',
    commands: [
      ['bridge status [--json]', 'Show ADB bridge connection & safety'],
      ['bridge connect [--approve]', 'Pair & approve real ADB device'],
      ['bridge actions', 'List allowlisted safe bridge actions'],
      ['bridge exec <action>', 'Run allowlisted read-only ADB action'],
      ['bridge stop | revoke', 'Emergency stop & revoke device access'],
    ],
  },
  flutter: {
    label: 'Flutter',
    commands: [
      ['flutter doctor', 'Check Flutter SDK & targets'],
      ['flutter devices', 'List connected Flutter devices'],
      ['flutter build [target]', 'Build Flutter app (default: apk)'],
      ['flutter run', 'Run Flutter app'],
    ],
  },
  web: {
    label: 'Web Development',
    commands: [
      ['web serve [dir]', 'Preview static web project'],
      ['web dev', 'Inspect package.json dev script'],
      ['web build', 'Inspect package.json build script'],
    ],
  },
  ai: {
    label: 'AI Assistant',
    commands: [
      ['ask <prompt...>', 'Ask a coding or Termux question'],
      ['explain <file|text>', 'Explain a file or code snippet'],
      ['review <file|text>', 'Review code for bugs & improvements'],
      ['fix <file|error>', 'Diagnose and suggest minimal fixes'],
      ['commit', 'Generate conventional commit message from git diff'],
    ],
  },
  plugin: {
    label: 'Plugins',
    commands: [
      ['plugin list', 'List built-in and user plugins'],
      ['plugin info <name>', 'Inspect plugin metadata & permissions'],
      ['plugin run <name> [args]', 'Run an installed plugin'],
    ],
  },
  security: {
    label: 'Security',
    commands: [
      ['security scan [path]', 'Scan project for exposed secrets & risks'],
    ],
  },
  package: {
    label: 'Package Manager',
    commands: [
      ['pkg install <pkgs...>', 'Install OS packages via pkg/apt/pip/npm'],
      ['pkg uninstall <pkgs...>', 'Uninstall OS packages'],
      ['pkg update', 'Update OS package manager indexes'],
      ['pkg search <query>', 'Search OS packages'],
      ['pkg list', 'List OS-installed packages'],
    ],
  },
  system: {
    label: 'System',
    commands: [
      ['info', 'Show platform, runtime, Termux & home info'],
      ['cpu', 'Show CPU architecture, cores & model'],
      ['ram', 'Show memory usage (alias: memory)'],
      ['storage [path]', 'Show disk usage'],
      ['battery', 'Show battery percentage & status'],
      ['network', 'Show hostname, local IP, DNS & GitHub HTTPS'],
    ],
  },
  utils: {
    label: 'Utilities (v1.x compatible)',
    commands: [
      ['find <name>', 'Search projects, repos, APKs, files & tools'],
      ['notes [add|list|search|clear]', 'Manage session notes'],
      ['backup <path>', 'Create downloadable ZIP archive'],
      ['backup auto | restore [zip]', 'Auto backup environment or restore archive'],
      ['clean [-y]', 'Clean Lmn Tool cache'],
      ['clean smart [-y]', 'Scan & clean cache, build dirs & old zips'],
      ['tree [path] [--depth N]', 'Display folder tree'],
      ['size <path>', 'Measure file or folder size'],
      ['hash <path>', 'Calculate SHA-256 checksum'],
      ['timer <seconds>', 'Live countdown timer (0-86400s)'],
      ['random [min] [max]', 'Generate random integer'],
      ['date [--utc]', 'Show local or UTC date/time'],
    ],
  },
};

const SECTION_ALIASES: Record<string, string> = {
  core: 'core',
  basics: 'core',
  upgrade: 'core',
  sandbox: 'sandbox',
  mcp: 'mcp',
  project: 'project',
  projects: 'project',
  template: 'project',
  templates: 'project',
  analyze: 'project',
  deploy: 'project',
  workspace: 'workspace',
  workspaces: 'workspace',
  profile: 'workspace',
  profiles: 'workspace',
  install: 'install',
  installer: 'install',
  github: 'github',
  git: 'github',
  android: 'android',
  flutter: 'flutter',
  web: 'web',
  ai: 'ai',
  development: 'development',
  dev: 'development',
  plugin: 'plugin',
  plugins: 'plugin',
  security: 'security',
  sec: 'security',
  package: 'package',
  packages: 'package',
  pkg: 'package',
  system: 'system',
  sys: 'system',
  utils: 'utils',
  util: 'utils',
};

function wrapWords(text: string, width: number): string[] {
  const words = text.split(/\s+/).filter(Boolean);
  if (words.length === 0) return [''];
  const result: string[] = [];
  let line = '';
  for (const w of words) {
    if (!line) {
      line = w;
    } else if (line.length + 1 + w.length <= width) {
      line += ` ${w}`;
    } else {
      result.push(line);
      line = w;
    }
  }
  if (line) result.push(line);
  return result;
}

function formatHelpItems(commands: Array<[string, string]>, cols: number): string[] {
  const out: string[] = [];
  if (cols < 72) {
    const wrapWidth = Math.max(24, cols - 4);
    for (const [usage, desc] of commands) {
      out.push(`  ${paint(usage, '32;1')}`);
      for (const line of wrapWords(desc, wrapWidth)) {
        out.push(`    ${line}`);
      }
    }
  } else {
    const colWidth = 28;
    const descWidth = Math.max(28, cols - colWidth - 4);
    for (const [usage, desc] of commands) {
      const wrapped = wrapWords(desc, descWidth);
      out.push(`  ${paint(usage.padEnd(colWidth, ' '), '32;1')} ${wrapped[0]}`);
      for (const extra of wrapped.slice(1)) {
        out.push(`  ${' '.repeat(colWidth)} ${extra}`);
      }
    }
  }
  return out;
}

function showHelp(section?: string, cols = 80): { stdout: string; stderr: string; exitCode: number } {
  if (section) {
    const key = SECTION_ALIASES[section.toLowerCase()];
    if (key === 'development') {
      const lines = [title('Development (android, flutter, web, ai)')];
      for (const devKey of ['android', 'flutter', 'web', 'ai']) {
        const sec = HELP_SECTIONS[devKey];
        lines.push(title(`${sec.label}  [${devKey}]`));
        lines.push(...formatHelpItems(sec.commands, cols));
      }
      lines.push(`\nTip: Run ${paint('lmn help', '36')} to view all groups.`);
      return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
    }
    if (!key || !HELP_SECTIONS[key]) {
      return {
        stdout: '',
        stderr:
          errLine(`Unknown help section: '${section}'.`) +
          `\nAvailable sections: ${[...Object.keys(HELP_SECTIONS), 'development'].join(', ')}`,
        exitCode: 2,
      };
    }
    const sec = HELP_SECTIONS[key];
    const lines = [title(sec.label), ...formatHelpItems(sec.commands, cols)];
    if (key === 'install') {
      lines.push(`\nTip: Run ${paint('lmn install --help', '36')} to list all 19 managed packages.`);
    } else {
      lines.push(`\nTip: Run ${paint('lmn help', '36')} to view all groups.`);
    }
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }

  const lines = [
    showBanner(cols),
    '',
    ...(cols < 64
      ? [
          'Usage: lmn <cmd>  |  lmn <group> <cmd>',
          'Filter: lmn help <section>',
          ...wrapWords(`Sections: ${[...Object.keys(HELP_SECTIONS), 'development'].join(', ')}`, Math.max(24, cols - 1)),
        ]
      : [
          'Usage: lmn <command> [options]  |  lmn <group> <command> [options]',
          'Filter: lmn help <core|project|install|development|github|android|flutter|web|ai|system|utils>',
        ]),
  ];

  for (const [key, sec] of Object.entries(HELP_SECTIONS)) {
    lines.push(title(`${sec.label}  [${key}]`));
    lines.push(...formatHelpItems(sec.commands, cols));
  }

  lines.push('\nExamples:');
  lines.push('  lmn install flutter');
  lines.push('  lmn installed');
  lines.push('  lmn new my app');
  lines.push('  lmn help install');
  lines.push('  lmn doctor');
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

function cmdInfo(): { stdout: string; stderr: string; exitCode: number } {
  const lines = [
    title('System information'),
    `Platform       : ${os.platform()}-${os.release()}-${os.arch()}`,
    `System         : ${os.type()} ${os.release()}`,
    `Machine        : ${os.machine ? os.machine() : os.arch()}`,
    `Runtime        : Node.js ${process.version.replace(/^v/, '')}`,
    `Architecture   : ${process.arch.includes('64') ? '64-bit' : '32-bit'}`,
    `Termux         : ${
      (process.env.PREFIX ?? '').startsWith('/data/data/com.termux')
        ? 'Yes'
        : 'Not detected'
    }`,
    `Home           : ~ (${LMN_HOME})`,
  ];
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

function isTermuxEnv(): boolean {
  return (process.env.PREFIX ?? '').startsWith('/data/data/com.termux');
}

function getToolExtraBins(): string[] {
  return [
    path.join(LMN_HOME, '.local', 'bin'),
    path.join(LMN_HOME, '.local', 'share', 'flutter', 'bin'),
    path.join(LMN_HOME, '.local', 'share', 'kotlin', 'kotlinc', 'bin'),
    path.join(LMN_HOME, '.cargo', 'bin'),
    path.join(LMN_HOME, '.npm-global', 'bin'),
    path.join(LMN_HOME, 'bin'),
  ];
}

function getToolExecEnv(): NodeJS.ProcessEnv {
  const extra = getToolExtraBins();
  const currentPath = (process.env.PATH ?? '')
    .split(path.delimiter)
    .filter((p) => p && !p.endsWith(`${path.sep}node_modules${path.sep}.bin`) && p !== 'node_modules/.bin');
  const mergedPath = [...extra, ...currentPath.filter((p) => !extra.includes(p))].join(path.delimiter);
  const env: NodeJS.ProcessEnv = {
    ...process.env,
    HOME: LMN_HOME,
    PATH: mergedPath,
    DEBIAN_FRONTEND: 'noninteractive',
  };
  const isRoot = typeof process.getuid === 'function' && process.getuid() === 0;
  let usrLocalWritable = false;
  try {
    fs.accessSync('/usr/local', fs.constants.W_OK);
    usrLocalWritable = true;
  } catch {
    usrLocalWritable = false;
  }
  if (!isTermuxEnv() && !isRoot && !usrLocalWritable && !env.NPM_CONFIG_PREFIX && !env.npm_config_prefix) {
    const npmGlobalDir = path.join(LMN_HOME, '.npm-global');
    fs.mkdirSync(npmGlobalDir, { recursive: true });
    env.NPM_CONFIG_PREFIX = npmGlobalDir;
    env.npm_config_prefix = npmGlobalDir;
  }
  return env;
}

function prepareShellStep(rawStep: string): string {
  const trimmed = rawStep.trim();
  if (trimmed.startsWith('sudo ')) {
    const isRoot = typeof process.getuid === 'function' && process.getuid() === 0;
    if (isTermuxEnv() || isRoot || !fs.existsSync('/usr/bin/sudo')) {
      return trimmed.slice(5).trim();
    }
  }
  return trimmed;
}

async function runShellStep(
  rawStep: string,
  timeoutMs = 120_000,
): Promise<{ exitCode: number; output: string }> {
  const cmdStr = prepareShellStep(rawStep);
  const bashBin = fs.existsSync('/bin/bash') ? '/bin/bash' : '/bin/sh';
  try {
    const { stdout, stderr } = await execFileAsync(bashBin, ['-c', cmdStr], {
      env: getToolExecEnv(),
      timeout: timeoutMs,
      maxBuffer: 4 * 1024 * 1024,
    });
    return { exitCode: 0, output: `${stdout || ''}\n${stderr || ''}`.trim() };
  } catch (err: unknown) {
    const execErr = err as { code?: number | string; stdout?: string; stderr?: string; message?: string };
    const exitCode = typeof execErr.code === 'number' ? execErr.code : 1;
    const combined = `${execErr.stdout || ''}\n${execErr.stderr || ''}`.trim() || execErr.message || 'Command failed';
    return { exitCode, output: combined };
  }
}

async function executePackageSteps(
  steps: string[],
  actionLabel: string,
): Promise<{ ok: boolean; logs: string[] }> {
  const logs: string[] = [];
  if (steps.length === 0) {
    logs.push(warn(`No automated commands defined for ${actionLabel}.`));
    return { ok: false, logs };
  }
  for (let i = 0; i < steps.length; i += 1) {
    const cmdStr = prepareShellStep(steps[i]);
    logs.push(`  [${i + 1}/${steps.length}] ${cmdStr}`);
    const res = await runShellStep(cmdStr);
    if (res.output) {
      const tail = res.output.split(/\r?\n/).filter(Boolean).slice(-6);
      for (const line of tail) logs.push(`    ${line}`);
    }
    if (res.exitCode !== 0) {
      logs.push(errLine(`Command failed with exit code ${res.exitCode}: ${cmdStr}`));
      return { ok: false, logs };
    }
  }
  return { ok: true, logs };
}

async function whichExecutable(name: string): Promise<string | null> {
  for (const dir of getToolExtraBins()) {
    const candidate = path.join(dir, name);
    try {
      fs.accessSync(candidate, fs.constants.X_OK);
      if (fs.statSync(candidate).isFile()) return candidate;
    } catch {
      // continue
    }
  }
  try {
    const { stdout } = await execFileAsync('which', [name], {
      env: getToolExecEnv(),
      timeout: 3000,
    });
    return stdout.trim() || null;
  } catch {
    return null;
  }
}

interface PackageSpec {
  name: string;
  display_name: string;
  description: string;
  category: string;
  category_label: string;
  order: number;
  binary: string;
  binaries?: string[];
  check: string;
  version_regex?: string;
  size_hint?: string;
  required_for?: string[];
  requirements?: string[];
  homepage?: string;
  latest_strategy?: { type: string; repo?: string; package?: string; url?: string };
  install?: { termux?: string[]; linux?: string[]; notes?: string };
  update?: { termux?: string[]; linux?: string[] };
  remove?: { termux?: string[]; linux?: string[] };
}

const PKG_CATEGORY_ORDER = ['languages', 'mobile', 'web', 'tools', 'system'];
const PKG_ALIASES: Record<string, string> = {
  py: 'python',
  python3: 'python',
  nodejs: 'node',
  'node.js': 'node',
  jdk: 'java',
  openjdk: 'java',
  kotlinc: 'kotlin',
  golang: 'go',
  rustc: 'rust',
  cargo: 'rust',
  adb: 'android-tools',
  android: 'android-tools',
  gh: 'github-cli',
  github: 'github-cli',
};

function loadPackageSpecs(): Record<string, PackageSpec> {
  const pkgDir = path.join(process.cwd(), 'packages');
  const registry: Record<string, PackageSpec> = {};
  if (!fs.existsSync(pkgDir)) return registry;
  for (const file of fs.readdirSync(pkgDir).sort()) {
    if (!file.endsWith('.json')) continue;
    try {
      const parsed = JSON.parse(fs.readFileSync(path.join(pkgDir, file), 'utf-8')) as PackageSpec;
      const name = String(parsed.name || file.replace(/\.json$/, '')).toLowerCase();
      registry[name] = {
        ...parsed,
        name,
        display_name: parsed.display_name || name,
        order: Number(parsed.order ?? 999),
        binaries: parsed.binaries?.length ? parsed.binaries : [parsed.binary || name],
      };
    } catch {
      // ignore invalid json
    }
  }
  return registry;
}

function resolvePkgSpec(query: string, registry: Record<string, PackageSpec>): PackageSpec | null {
  const key = query.trim().toLowerCase();
  if (registry[key]) return registry[key];
  const alias = PKG_ALIASES[key];
  return alias && registry[alias] ? registry[alias] : null;
}

async function inspectPackageStatus(
  spec: PackageSpec,
): Promise<{ installed: boolean; version: string; raw: string }> {
  let foundPath: string | null = null;
  for (const binName of spec.binaries ?? [spec.binary]) {
    const resolved = binName === 'node' ? process.execPath : await whichExecutable(binName);
    if (resolved) {
      foundPath = resolved;
      break;
    }
  }
  if (!foundPath) return { installed: false, version: '', raw: '' };

  const parts = (spec.check || `${spec.binary} --version`).split(/\s+/);
  let raw = 'Installed';
  try {
    const res = await execFileAsync(foundPath, parts.slice(1), { env: getToolExecEnv(), timeout: 4000 });
    const combined = `${res.stdout || ''}\n${res.stderr || ''}`.trim();
    const first = combined.split(/\r?\n/).find((l) => l.trim().length > 0);
    if (first) raw = first.trim();
  } catch (err: unknown) {
    const execErr = err as { stdout?: string; stderr?: string };
    const combined = `${execErr.stdout || ''}\n${execErr.stderr || ''}`.trim();
    const first = combined.split(/\r?\n/).find((l) => l.trim().length > 0);
    if (first) raw = first.trim();
  }

  let version = '';
  if (spec.version_regex) {
    const m = raw.match(new RegExp(spec.version_regex));
    if (m?.[1]) version = m[1];
  }
  if (!version) {
    const m = raw.match(/v?(\d+\.\d+(?:\.\d+)?)/);
    if (m?.[1]) version = m[1];
  }
  return { installed: true, version, raw };
}

function isOutdatedVersion(currentVer: string, latestVer: string | null): boolean {
  if (!currentVer || !latestVer) return false;
  try {
    const curMatch = currentVer.match(/(\d+(?:\.\d+){0,3})/);
    const latMatch = latestVer.match(/(\d+(?:\.\d+){0,3})/);
    if (!curMatch || !latMatch) return false;
    const cur = curMatch[1].split('.').map((p) => Number.parseInt(p, 10));
    const lat = latMatch[1].split('.').map((p) => Number.parseInt(p, 10));
    return compareVersions(cur, lat) < 0;
  } catch {
    return false;
  }
}

async function fetchLatestPkgVersion(spec: PackageSpec): Promise<string | null> {
  const st = spec.latest_strategy;
  if (!st || !st.type || st.type === 'none') return null;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 3500);
  try {
    const headers = { 'User-Agent': `lmn-tool/${VERSION}`, Accept: 'application/json' };
    if (st.type === 'npm' && st.package) {
      const r = await fetch(`https://registry.npmjs.org/${st.package}/latest`, { headers, signal: controller.signal });
      if (!r.ok) return null;
      const data = (await r.json()) as { version?: string };
      return data.version ?? null;
    }
    if (st.type === 'github_release' && st.repo) {
      const r = await fetch(`https://api.github.com/repos/${st.repo}/releases/latest`, { headers, signal: controller.signal });
      if (!r.ok) return null;
      const data = (await r.json()) as { tag_name?: string };
      if (!data.tag_name) return null;
      const stripped = data.tag_name.replace(/^v/, '');
      const m = stripped.match(/(\d+(?:[._]\d+){1,3})/);
      return m ? m[1].replaceAll('_', '.') : stripped;
    }
    if (st.type === 'flutter_releases' && st.url) {
      const r = await fetch(st.url, { headers, signal: controller.signal });
      if (!r.ok) return null;
      const data = (await r.json()) as { current_release?: { stable?: string }; releases?: Array<{ hash?: string; version?: string }> };
      const match = data.releases?.find((item) => item.hash === data.current_release?.stable);
      return match?.version ? match.version.replace(/^v/, '') : null;
    }
    if (st.type === 'node_lts' && st.url) {
      const r = await fetch(st.url, { headers, signal: controller.signal });
      if (!r.ok) return null;
      const data = (await r.json()) as Array<{ lts?: unknown; version?: string }>;
      const item = data.find((d) => Boolean(d.lts));
      return item?.version ? item.version.replace(/^v/, '') : null;
    }
    if (st.type === 'go_dl') {
      const r = await fetch(st.url || 'https://go.dev/dl/?mode=json', { headers, signal: controller.signal });
      if (!r.ok) return null;
      const data = (await r.json()) as Array<{ version?: string }>;
      return data[0]?.version ? data[0].version.replace(/^go/, '') : null;
    }
    if (st.type === 'endoflife' && st.url) {
      const r = await fetch(st.url, { headers, signal: controller.signal });
      if (!r.ok) return null;
      const data = (await r.json()) as Array<{ latest?: string }>;
      return data[0]?.latest ? String(data[0].latest) : null;
    }
    if (st.type === 'adoptium_lts' && st.url) {
      const r = await fetch(st.url, { headers, signal: controller.signal });
      if (!r.ok) return null;
      const data = (await r.json()) as { most_recent_lts?: number | string };
      return data.most_recent_lts ? String(data.most_recent_lts) : null;
    }
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
  return null;
}

const DOCTOR_CORE_PACKAGES = [
  'python',
  'git',
  'java',
  'kotlin',
  'flutter',
  'gradle',
  'node',
  'npm',
  'android-tools',
];

async function cmdDoctor(cols = 80): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const registry = loadPackageSpecs();
  const lines: string[] = [title('Lmn Doctor — Environment Health'), `\n${paint('Development Tools:', '36;1')}`];
  let found = 0;

  const statuses = await Promise.all(
    DOCTOR_CORE_PACKAGES.map(async (pkgName) => {
      const spec = registry[pkgName];
      if (!spec) return null;
      const st = await inspectPackageStatus(spec);
      return { spec, st };
    }),
  );

  for (const item of statuses) {
    if (!item) continue;
    const { spec, st } = item;
    if (st.installed) {
      found += 1;
      let verLabel = st.version || st.raw;
      const maxLen = Math.max(12, cols - 24);
      if (verLabel.length > maxLen) verLabel = verLabel.slice(0, maxLen - 1) + '…';
      lines.push(`  ${paint('✓', '32;1')} ${spec.display_name.padEnd(14, ' ')} ${verLabel}`);
    } else if (cols >= 56) {
      lines.push(`  ${paint('✗', '31')} ${spec.display_name.padEnd(14, ' ')} Install: lmn install ${spec.name}`);
    } else {
      lines.push(`  ${paint('✗', '31')} ${spec.display_name}`);
      lines.push(`      -> lmn install ${spec.name}`);
    }
  }
  lines.push(`\nDetected ${found} of ${DOCTOR_CORE_PACKAGES.length} core tools.`);

  lines.push(`\n${paint('Storage:', '36;1')}`);
  try {
    const st = fs.statfsSync(LMN_HOME);
    const total = Number(st.blocks) * Number(st.bsize);
    const free = Number(st.bavail) * Number(st.bsize);
    const mark = free >= 500 * 1024 * 1024 ? paint('✓', '32;1') : paint('!', '33;1');
    lines.push(`  ${mark} Disk (~)        : ${humanBytes(free)} free / ${humanBytes(total)} total`);
  } catch {
    lines.push(`  ${paint('✗', '31')} Could not read disk usage.`);
  }

  lines.push(`\n${paint('Permissions & Paths:', '36;1')}`);
  const lmnEntry = path.join(process.cwd(), 'lmn');
  if (fs.existsSync(lmnEntry)) {
    try {
      fs.accessSync(lmnEntry, fs.constants.X_OK);
      lines.push(`  ${paint('✓', '32;1')} CLI entrypoint : executable`);
    } catch {
      lines.push(`  ${paint('✗', '31')} CLI entrypoint : run chmod +x ./lmn`);
    }
  }
  for (const [label, dir] of [
    ['Projects dir', PROJECTS_DIR],
    ['Backups dir', BACKUPS_DIR],
    ['Config dir', CONFIG_DIR],
  ] as const) {
    let probe = dir;
    while (!fs.existsSync(probe) && path.dirname(probe) !== probe) {
      probe = path.dirname(probe);
    }
    let writable = false;
    try {
      fs.accessSync(probe, fs.constants.W_OK);
      writable = true;
    } catch {
      writable = false;
    }
    lines.push(`  ${writable ? paint('✓', '32;1') : paint('✗', '31')} ${label.padEnd(14, ' ')}: ${writable ? 'writable' : 'not writable'}`);
  }
  lines.push("\nTip: Run 'lmn installed' for all 19 tools or 'lmn install <name>' to inspect setup steps.");
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

function cmdConfig(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  const action = args[0] ?? 'show';
  const cfg = loadConfig();

  if (action === 'show') {
    const lines = [title(`Configuration (${formatDisplayPath(CONFIG_FILE)})`)];
    for (const [k, v] of Object.entries(cfg)) {
      lines.push(`${k.padEnd(16, ' ')}: ${String(v)}`);
    }
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  if (action === 'get') {
    const key = args[1] as keyof LmnConfig | undefined;
    if (!key) return { stdout: '', stderr: errLine('Usage: lmn config get KEY'), exitCode: 2 };
    if (!(key in cfg)) return { stdout: '', stderr: errLine(`Unknown config key: ${key}`), exitCode: 2 };
    return { stdout: String(cfg[key]), stderr: '', exitCode: 0 };
  }
  if (action === 'set') {
    const key = args[1] as keyof LmnConfig | undefined;
    const val = args[2];
    if (!key || val === undefined) {
      return { stdout: '', stderr: errLine('Usage: lmn config set KEY VALUE'), exitCode: 2 };
    }
    if (!(key in cfg)) {
      return { stdout: '', stderr: errLine(`Unknown config key: ${key}`), exitCode: 2 };
    }
    if (key === 'color') {
      cfg.color = ['1', 'true', 'yes', 'on'].includes(val.toLowerCase());
    } else {
      cfg[key] = val;
    }
    saveConfig(cfg);
    return { stdout: ok(`Updated config: ${key} = ${String(cfg[key])}`), stderr: '', exitCode: 0 };
  }
  if (action === 'reset') {
    saveConfig({ ...DEFAULT_CONFIG });
    return { stdout: ok('Configuration reset to defaults.'), stderr: '', exitCode: 0 };
  }
  return {
    stdout: '',
    stderr: errLine('Unknown config action. Use show, get, set, or reset.'),
    exitCode: 2,
  };
}

async function cmdSelfTest(): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const lines = [title('Lmn Tool self-test')];
  let passed = 0;
  let failed = 0;

  const check = (label: string, fn: () => void) => {
    try {
      fn();
      lines.push(ok(label));
      passed += 1;
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : String(e);
      lines.push(errLine(`${label}: ${msg}`));
      failed += 1;
    }
  };

  check('Version is semantic', () => {
    versionTuple(VERSION);
  });
  check('Human bytes formatting', () => {
    if (humanBytes(1024) !== '1.0 KB') throw new Error('Expected 1.0 KB');
  });
  check('All help sections populated', () => {
    if (Object.keys(HELP_SECTIONS).length < 10) throw new Error('Missing sections');
  });
  check('Packages JSON registry', () => {
    const pkgs = loadPackageSpecs();
    if (Object.keys(pkgs).length < 15) throw new Error('Expected >= 15 packages/*.json files');
  });
  check('Configuration loader', () => {
    const cfg = loadConfig();
    if (!cfg.ai_model) throw new Error('Missing ai_model');
  });
  check('Local version.json consistency', () => {
    const manifestPath = path.join(process.cwd(), 'version.json');
    if (fs.existsSync(manifestPath)) {
      const data = JSON.parse(fs.readFileSync(manifestPath, 'utf-8')) as {
        version?: string;
        sha256?: string;
        files?: Record<string, string>;
      };
      if (data.version !== VERSION) {
        throw new Error(`version.json (${data.version}) != ${VERSION}`);
      }
      const lmnPath = path.join(process.cwd(), 'lmn');
      if (fs.existsSync(lmnPath)) {
        const digest = crypto.createHash('sha256').update(fs.readFileSync(lmnPath)).digest('hex');
        if (digest !== data.sha256) throw new Error('lmn sha256 mismatch');
      }
    }
  });

  // Also run Python CLI self-test if python3 and ./lmn exist
  const pythonBin = await whichExecutable('python3');
  const lmnEntry = path.join(process.cwd(), 'lmn');
  if (pythonBin && fs.existsSync(lmnEntry)) {
    try {
      await execFileAsync(pythonBin, [lmnEntry, 'self-test'], { cwd: process.cwd(), timeout: 8000 });
      lines.push(ok('Python Termux CLI self-test (lmn self-test)'));
      passed += 1;
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : String(e);
      lines.push(errLine(`Python CLI self-test failed: ${msg}`));
      failed += 1;
    }
  }

  lines.push(`\nSelf-test summary: ${passed} passed, ${failed} failed.`);
  return { stdout: lines.join('\n'), stderr: '', exitCode: failed === 0 ? 0 : 1 };
}

function cmdStorage(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  const rawPath = args[0] ?? '~';
  const target = rawPath === '/' ? '/' : expandPath(rawPath);
  if (target !== '/' && !isWithinAllowedRoots(target)) {
    return { stdout: '', stderr: errLine('Access outside workspace and Lmn home is restricted.'), exitCode: 2 };
  }
  if (!fs.existsSync(target)) {
    return { stdout: '', stderr: errLine(`Path does not exist: ${target}`), exitCode: 2 };
  }
  try {
    const stat = fs.statfsSync(target);
    const total = Number(stat.blocks) * Number(stat.bsize);
    const free = Number(stat.bavail) * Number(stat.bsize);
    const used = Math.max(0, total - Number(stat.bfree) * Number(stat.bsize));
    const lines = [
      title(`Storage: ${target === '/' ? '/' : formatDisplayPath(target)}`),
      `Total : ${humanBytes(total)}`,
      `Used  : ${humanBytes(used)}`,
      `Free  : ${humanBytes(free)}`,
    ];
    if (total > 0) lines.push(`Usage : ${((used / total) * 100).toFixed(1)}%`);
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  } catch (exc: unknown) {
    const msg = exc instanceof Error ? exc.message : String(exc);
    return { stdout: '', stderr: errLine(`Could not read storage information: ${msg}`), exitCode: 1 };
  }
}

function cmdMemory(): { stdout: string; stderr: string; exitCode: number } {
  const lines = [title('Memory (RAM) information')];
  const meminfoPath = '/proc/meminfo';
  let total: number | undefined;
  let available: number | undefined;
  let swapTotal: number | undefined;

  if (fs.existsSync(meminfoPath)) {
    try {
      const content = fs.readFileSync(meminfoPath, 'utf-8');
      const values: Record<string, number> = {};
      for (const line of content.split(/\r?\n/)) {
        const parts = line.trim().split(/\s+/);
        if (parts.length >= 2 && parts[0].endsWith(':')) {
          const kb = Number.parseInt(parts[1], 10);
          if (!Number.isNaN(kb)) values[parts[0].slice(0, -1)] = kb * 1024;
        }
      }
      total = values.MemTotal;
      available = values.MemAvailable ?? values.MemFree;
      swapTotal = values.SwapTotal;
    } catch {
      // Fallback
    }
  }
  if (total === undefined) {
    total = os.totalmem();
    available = os.freemem();
  }
  lines.push(`Total     : ${humanBytes(total)}`);
  if (available !== undefined) {
    const used = Math.max(0, total - available);
    const pct = total > 0 ? ((used / total) * 100).toFixed(1) : '0.0';
    lines.push(`Available : ${humanBytes(available)}`);
    lines.push(`In use*   : ${humanBytes(used)} (${pct}%)`);
  }
  if (swapTotal) lines.push(`Swap      : ${humanBytes(swapTotal)}`);
  lines.push('*Approximate system reading; container/OS limits may restrict visibility.');
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

function cmdCpu(): { stdout: string; stderr: string; exitCode: number } {
  let model: string | null = null;
  const cpuinfoPath = '/proc/cpuinfo';
  if (fs.existsSync(cpuinfoPath)) {
    try {
      const content = fs.readFileSync(cpuinfoPath, 'utf-8');
      for (const line of content.split(/\r?\n/)) {
        const lower = line.toLowerCase();
        if (
          lower.startsWith('model name') ||
          lower.startsWith('hardware') ||
          lower.startsWith('processor\t') ||
          lower.startsWith('cpu model')
        ) {
          const candidate = line.split(':').slice(1).join(':').trim();
          if (candidate && !/^\d+$/.test(candidate)) {
            model = candidate;
            break;
          }
        }
      }
    } catch {
      // Fallback
    }
  }
  const cpus = os.cpus();
  if (!model && cpus.length > 0 && cpus[0].model) model = cpus[0].model;

  return {
    stdout: [
      title('CPU information'),
      `Architecture : ${os.arch() || 'Unknown'}`,
      `Logical cores: ${cpus.length || 'Unknown'}`,
      `CPU model    : ${model || 'Not exposed by the system'}`,
    ].join('\n'),
    stderr: '',
    exitCode: 0,
  };
}

async function cmdBattery(): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const lines = [title('Battery information')];
  const powerDir = '/sys/class/power_supply';
  if (fs.existsSync(powerDir)) {
    try {
      for (const entry of fs.readdirSync(powerDir)) {
        const capPath = path.join(powerDir, entry, 'capacity');
        if (fs.existsSync(capPath)) {
          const pct = fs.readFileSync(capPath, 'utf-8').trim();
          const stPath = path.join(powerDir, entry, 'status');
          const status = fs.existsSync(stPath) ? fs.readFileSync(stPath, 'utf-8').trim() : 'Unknown';
          lines.push(`Device      : ${entry}`);
          lines.push(`Percentage  : ${pct}%`);
          lines.push(`Status      : ${status}`);
          return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
        }
      }
    } catch {
      // ignore
    }
  }
  lines.push(warn('Battery telemetry unavailable in container. On Termux, install Termux:API (pkg install termux-api).'));
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdNetwork(): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const lines = [title('Network status'), `Hostname    : ${os.hostname()}`];
  const nets = os.networkInterfaces();
  let localIp = 'Unavailable';
  for (const list of Object.values(nets)) {
    for (const iface of list ?? []) {
      if (iface.family === 'IPv4' && !iface.internal) {
        localIp = iface.address;
        break;
      }
    }
    if (localIp !== 'Unavailable') break;
  }
  lines.push(`Local IP    : ${localIp}`);

  try {
    const controller = new AbortController();
    const t = setTimeout(() => controller.abort(), 5000);
    const res = await fetch('https://api.github.com/zen', {
      headers: { 'User-Agent': 'lmn-tool' },
      signal: controller.signal,
    });
    clearTimeout(t);
    lines.push(`GitHub HTTPS: OK (HTTP ${res.status})`);
  } catch (e: unknown) {
    const msg = e instanceof Error ? e.message : String(e);
    lines.push(`GitHub HTTPS: Failed (${msg})`);
  }
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

function safeProjectName(name: string): boolean {
  return Boolean(
    name &&
      name !== '.' &&
      name !== '..' &&
      !name.includes('/') &&
      !name.includes('\\') &&
      !name.includes('\0'),
  );
}

function slugify(name: string): string {
  return name.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '') || 'my-app';
}

function defaultPackageName(name: string, projectType: string, language: string): string {
  const cfg = loadConfig();
  const slug = name.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'myapp';
  if (language === 'Flutter') return slug;
  if (projectType === 'Android' || language === 'Kotlin') {
    return `${cfg.package_prefix}.${slug.replaceAll('_', '')}`;
  }
  if (projectType === 'Website' || ['Node.js', 'React', 'Next.js', 'Vite'].includes(language)) {
    return slugify(name);
  }
  return slug;
}

export function scaffoldProjectFiles(opts: {
  name: string;
  root: string;
  projectType: string;
  language: string;
  packageName: string;
  withReadme: boolean;
  withGit: boolean;
  withSrc: boolean;
  runnable: boolean;
}): string {
  const target = path.join(opts.root, opts.name);
  fs.mkdirSync(target, { recursive: true });

  if (opts.withReadme) {
    fs.writeFileSync(
      path.join(target, 'README.md'),
      `# ${opts.name}\n\n- Type: ${opts.projectType}\n- Stack: ${opts.language}\n- Package: \`${opts.packageName}\`\n\nScaffolded with Lmn Tool v${VERSION}.\n`,
      'utf-8',
    );
  }

  fs.writeFileSync(
    path.join(target, '.gitignore'),
    '__pycache__/\n*.py[cod]\n.env\n.venv/\nnode_modules/\ndist/\nbuild/\n.gradle/\n*.apk\n.dart_tool/\n.flutter-plugins\n',
    'utf-8',
  );

  const srcDir = path.join(target, 'src');
  if (opts.withSrc && opts.language !== 'Flutter') fs.mkdirSync(srcDir, { recursive: true });

  if (opts.projectType === 'Android' && opts.language === 'Flutter') {
    let dartPkg = opts.packageName.toLowerCase().replace(/[^a-z0-9_]/g, '_').replace(/^_+|_+$/g, '') || 'my_flutter_app';
    if (/^\d/.test(dartPkg)) dartPkg = `app_${dartPkg}`;
    fs.writeFileSync(
      path.join(target, 'pubspec.yaml'),
      `name: ${dartPkg}\ndescription: ${opts.name} Flutter application.\npublish_to: 'none'\nversion: 1.0.0+1\n\nenvironment:\n  sdk: '>=3.3.0 <4.0.0'\n\ndependencies:\n  flutter:\n    sdk: flutter\n\ndev_dependencies:\n  flutter_test:\n    sdk: flutter\n\nflutter:\n  uses-material-design: true\n`,
      'utf-8',
    );
    fs.mkdirSync(path.join(target, 'lib'), { recursive: true });
    fs.mkdirSync(path.join(target, 'test'), { recursive: true });
    if (opts.runnable) {
      fs.writeFileSync(
        path.join(target, 'lib', 'main.dart'),
        `import 'package:flutter/material.dart';\n\nvoid main() => runApp(const LmnFlutterApp());\n\nclass LmnFlutterApp extends StatelessWidget {\n  const LmnFlutterApp({super.key});\n\n  @override\n  Widget build(BuildContext context) {\n    return MaterialApp(\n      title: '${opts.name}',\n      home: Scaffold(\n        appBar: AppBar(title: const Text('${opts.name}')),\n        body: const Center(child: Text('Hello from ${opts.name}!')),\n      ),\n    );\n  }\n}\n`,
        'utf-8',
      );
      fs.writeFileSync(
        path.join(target, 'test', 'widget_test.dart'),
        `import 'package:flutter_test/flutter_test.dart';\nimport 'package:${dartPkg}/main.dart';\n\nvoid main() {\n  testWidgets('App renders title', (WidgetTester tester) async {\n    await tester.pumpWidget(const LmnFlutterApp());\n    expect(find.text('${opts.name}'), findsOneWidget);\n  });\n}\n`,
        'utf-8',
      );
    }
  } else if (opts.projectType === 'Android') {
    const pkgParts = opts.packageName.split('.');
    const javaRoot = path.join(target, 'app', 'src', 'main', 'java', ...pkgParts);
    const resLayout = path.join(target, 'app', 'src', 'main', 'res', 'layout');
    fs.mkdirSync(javaRoot, { recursive: true });
    fs.mkdirSync(resLayout, { recursive: true });
    fs.writeFileSync(path.join(target, 'settings.gradle.kts'), `rootProject.name = "${opts.name}"\ninclude(":app")\n`, 'utf-8');
    fs.writeFileSync(path.join(target, 'build.gradle.kts'), '// Top-level build file\n', 'utf-8');
    fs.writeFileSync(
      path.join(target, 'app', 'build.gradle.kts'),
      `plugins {\n    id("com.android.application")\n}\n\nandroid {\n    namespace = "${opts.packageName}"\n    compileSdk = 35\n    defaultConfig {\n        applicationId = "${opts.packageName}"\n        minSdk = 24\n        targetSdk = 35\n    }\n}\n`,
      'utf-8',
    );
    fs.writeFileSync(
      path.join(target, 'app', 'src', 'main', 'AndroidManifest.xml'),
      `<manifest xmlns:android="http://schemas.android.com/apk/res/android">\n    <application android:label="${htmlEscape(opts.name)}">\n        <activity android:name=".MainActivity" android:exported="true" />\n    </application>\n</manifest>\n`,
      'utf-8',
    );
    if (opts.runnable) {
      if (opts.language === 'Java') {
        fs.writeFileSync(
          path.join(javaRoot, 'MainActivity.java'),
          `package ${opts.packageName};\n\nimport android.app.Activity;\nimport android.os.Bundle;\n\npublic class MainActivity extends Activity {\n    @Override protected void onCreate(Bundle savedInstanceState) { super.onCreate(savedInstanceState); }\n}\n`,
          'utf-8',
        );
      } else {
        fs.writeFileSync(
          path.join(javaRoot, 'MainActivity.kt'),
          `package ${opts.packageName}\n\nimport android.app.Activity\nimport android.os.Bundle\n\nclass MainActivity : Activity() {\n    override fun onCreate(savedInstanceState: Bundle?) { super.onCreate(savedInstanceState) }\n}\n`,
          'utf-8',
        );
      }
    }
  } else if (opts.projectType === 'Website') {
    const safeTitle = htmlEscape(opts.name);
    if (opts.language === 'HTML/CSS/JS') {
      fs.writeFileSync(
        path.join(target, 'index.html'),
        `<!doctype html>\n<html lang="en">\n<head>\n  <meta charset="utf-8">\n  <meta name="viewport" content="width=device-width, initial-scale=1">\n  <title>${safeTitle}</title>\n  <link rel="stylesheet" href="style.css">\n</head>\n<body>\n  <main><h1>${safeTitle}</h1><p>Ready to build.</p></main>\n  <script src="app.js"></script>\n</body>\n</html>\n`,
        'utf-8',
      );
      fs.writeFileSync(path.join(target, 'style.css'), 'body { font-family: system-ui, sans-serif; margin: 3rem; }\n', 'utf-8');
      fs.writeFileSync(path.join(target, 'app.js'), '"use strict";\nconsole.log("Ready");\n', 'utf-8');
    } else {
      fs.writeFileSync(
        path.join(target, 'package.json'),
        JSON.stringify(
          {
            name: slugify(opts.packageName),
            version: '0.1.0',
            private: true,
            type: 'module',
            scripts:
              opts.language === 'Next.js'
                ? { dev: 'next dev', build: 'next build' }
                : { dev: 'vite', build: 'vite build' },
          },
          null,
          2,
        ) + '\n',
        'utf-8',
      );
      const entryDir = opts.withSrc ? srcDir : target;
      fs.mkdirSync(entryDir, { recursive: true });
      if (opts.runnable) {
        fs.writeFileSync(
          path.join(entryDir, 'main.jsx'),
          `import React from "react";\nimport { createRoot } from "react-dom/client";\ncreateRoot(document.getElementById("root")).render(<h1>Hello from ${safeTitle}!</h1>);\n`,
          'utf-8',
        );
      }
    }
  } else {
    const codeDir = opts.withSrc ? srcDir : target;
    fs.mkdirSync(codeDir, { recursive: true });
    if (opts.language === 'Python') {
      fs.writeFileSync(path.join(target, 'requirements.txt'), '', 'utf-8');
      if (opts.runnable) {
        fs.writeFileSync(
          path.join(codeDir, 'main.py'),
          `def main():\n    print("Hello from ${opts.name}!")\n\nif __name__ == "__main__":\n    main()\n`,
          'utf-8',
        );
      }
    } else if (opts.language === 'Bash') {
      if (opts.runnable) {
        fs.writeFileSync(path.join(codeDir, 'run.sh'), `#!/usr/bin/env bash\necho "Hello from ${opts.name}!"\n`, 'utf-8');
      }
    } else if (opts.language === 'Node.js') {
      fs.writeFileSync(
        path.join(target, 'package.json'),
        JSON.stringify(
          {
            name: slugify(opts.packageName),
            version: '0.1.0',
            type: 'module',
            scripts: { start: `node ${opts.withSrc ? 'src/' : ''}index.js` },
          },
          null,
          2,
        ) + '\n',
        'utf-8',
      );
      if (opts.runnable) {
        fs.writeFileSync(path.join(codeDir, 'index.js'), `console.log("Hello from ${opts.name}!");\n`, 'utf-8');
      }
    } else if (opts.language === 'Go') {
      fs.writeFileSync(path.join(target, 'go.mod'), `module ${slugify(opts.packageName)}\n\ngo 1.22\n`, 'utf-8');
      if (opts.runnable) {
        fs.writeFileSync(path.join(codeDir, 'main.go'), `package main\nimport "fmt"\nfunc main() { fmt.Println("Hello from ${opts.name}!") }\n`, 'utf-8');
      }
    } else if (opts.language === 'Kotlin' && opts.runnable) {
      fs.writeFileSync(path.join(codeDir, 'Main.kt'), `fun main() { println("Hello from ${opts.name}!") }\n`, 'utf-8');
    }
  }

  return target;
}

function cmdNewStart(args: string[]): {
  stdout: string;
  stderr: string;
  exitCode: number;
  meta?: CommandResult['meta'];
} {
  let typeFlag: string | undefined;
  let langFlag: string | undefined;
  let pkgFlag: string | undefined;
  let templateFlag: string | undefined;
  let readmeFlag: boolean | undefined;
  let gitFlag: boolean | undefined;
  let srcFlag: boolean | undefined;
  let runnableFlag: boolean | undefined;
  const positional: string[] = [];

  for (let i = 0; i < args.length; i += 1) {
    const a = args[i];
    if (a === '--template' && i + 1 < args.length) {
      templateFlag = args[++i];
    } else if (a === '--type' && i + 1 < args.length) {
      typeFlag = args[++i];
    } else if (a === '--lang' && i + 1 < args.length) {
      langFlag = args[++i];
    } else if (a === '--pkg' && i + 1 < args.length) {
      pkgFlag = args[++i];
    } else if (a === '--readme') {
      readmeFlag = true;
    } else if (a === '--no-readme') {
      readmeFlag = false;
    } else if (a === '--git') {
      gitFlag = true;
    } else if (a === '--no-git') {
      gitFlag = false;
    } else if (a === '--src') {
      srcFlag = true;
    } else if (a === '--no-src') {
      srcFlag = false;
    } else if (a === '--runnable') {
      runnableFlag = true;
    } else if (a === '--no-runnable') {
      runnableFlag = false;
    } else if (!a.startsWith('-')) {
      positional.push(a);
    }
  }

  const rawName = positional.join(' ').trim();
  if (!rawName) {
    return {
      stdout: title('Interactive Project Wizard (lmn new)'),
      stderr: '',
      exitCode: 0,
      meta: {
        promptType: 'wizard',
        promptLabel: 'Project name: ',
        wizard: { step: 'name' },
      },
    };
  }

  const folderName = rawName.replaceAll(' ', '-');
  if (!safeProjectName(folderName)) {
    return { stdout: '', stderr: errLine('Use a simple project name without slashes.'), exitCode: 2 };
  }
  const target = path.join(PROJECTS_DIR, folderName);
  if (fs.existsSync(target)) {
    return { stdout: '', stderr: errLine(`Project already exists: ${formatDisplayPath(target)}`), exitCode: 2 };
  }

  if (templateFlag) {
    const tpls = loadTemplates();
    const key = templateFlag.toLowerCase();
    const tpl =
      tpls[key] ??
      Object.values(tpls).find((t) => (t.aliases ?? []).some((al) => al.toLowerCase() === key));
    if (!tpl) {
      return {
        stdout: '',
        stderr: errLine(`Unknown template: '${templateFlag}'. Run 'lmn template list'.`),
        exitCode: 2,
      };
    }
    const created = scaffoldProjectFiles({
      name: folderName,
      root: PROJECTS_DIR,
      projectType: tpl.project_type,
      language: tpl.language,
      packageName: pkgFlag ?? defaultPackageName(folderName, tpl.project_type, tpl.language),
      withReadme: readmeFlag ?? true,
      withGit: gitFlag ?? false,
      withSrc: srcFlag ?? true,
      runnable: runnableFlag ?? true,
    });
    recordHistoryEvent('project_create', `${folderName} (${tpl.project_type}/${tpl.language})`, {
      type: 'remove_dir',
      path: created,
    });
    return {
      stdout: ok(`Created ${tpl.project_type} (${tpl.language}) project: ${formatDisplayPath(created)}`),
      stderr: '',
      exitCode: 0,
    };
  }

  if (typeFlag && langFlag) {
    const created = scaffoldProjectFiles({
      name: folderName,
      root: PROJECTS_DIR,
      projectType: typeFlag,
      language: langFlag,
      packageName: pkgFlag ?? defaultPackageName(folderName, typeFlag, langFlag),
      withReadme: readmeFlag ?? true,
      withGit: gitFlag ?? false,
      withSrc: srcFlag ?? true,
      runnable: runnableFlag ?? true,
    });
    recordHistoryEvent('project_create', `${folderName} (${typeFlag}/${langFlag})`, {
      type: 'remove_dir',
      path: created,
    });
    return {
      stdout: ok(`Created ${typeFlag} (${langFlag}) project: ${formatDisplayPath(created)}`),
      stderr: '',
      exitCode: 0,
    };
  }

  return {
    stdout: `${title(`New Project: ${folderName}`)}\n1) What type of project?`,
    stderr: '',
    exitCode: 0,
    meta: {
      promptType: 'wizard',
      promptLabel: 'Project type: ',
      options: PROJECT_TYPES,
      wizard: { step: 'type', name: folderName },
    },
  };
}

export async function advanceWizardStep(
  wizard: WizardState,
  answer: string,
): Promise<CommandResult> {
  const started = Date.now();
  const trimmed = answer.trim();

  const finish = (
    stdout: string,
    stderr: string,
    exitCode: number,
    meta?: CommandResult['meta'],
  ): CommandResult => ({
    stdout,
    stderr,
    exitCode,
    command: trimmed || '(default)',
    durationMs: Date.now() - started,
    meta,
  });

  if (wizard.step === 'name') {
    if (!trimmed) return finish('Cancelled.', '', 130);
    const folderName = trimmed.replaceAll(' ', '-');
    if (!safeProjectName(folderName)) {
      return finish('', errLine('Invalid project name.'), 2);
    }
    if (fs.existsSync(path.join(PROJECTS_DIR, folderName))) {
      return finish('', errLine(`Project already exists: ~/Projects/${folderName}`), 2);
    }
    return finish(`1) What type of project for '${folderName}'?`, '', 0, {
      promptType: 'wizard',
      promptLabel: 'Project type: ',
      options: PROJECT_TYPES,
      wizard: { ...wizard, step: 'type', name: folderName },
    });
  }

  if (wizard.step === 'type') {
    let chosen = PROJECT_TYPES[0];
    if (trimmed) {
      const idx = Number.parseInt(trimmed, 10) - 1;
      const byNum = !Number.isNaN(idx) ? PROJECT_TYPES[idx] : undefined;
      const byName = PROJECT_TYPES.find((t) => t.toLowerCase() === trimmed.toLowerCase());
      if (!byNum && !byName) {
        return finish('', errLine(`Choose one of: ${PROJECT_TYPES.join(', ')}`), 2);
      }
      chosen = byNum ?? byName!;
    }
    const langs = LANGUAGES_BY_TYPE[chosen] ?? ['Python'];
    return finish(`2) Choose language / stack for ${chosen}:`, '', 0, {
      promptType: 'wizard',
      promptLabel: 'Language / Stack: ',
      options: langs,
      wizard: { ...wizard, step: 'lang', projectType: chosen },
    });
  }

  if (wizard.step === 'lang') {
    const langs = LANGUAGES_BY_TYPE[wizard.projectType ?? 'Script'] ?? ['Python'];
    let chosen = langs[0];
    if (trimmed) {
      const idx = Number.parseInt(trimmed, 10) - 1;
      const byNum = !Number.isNaN(idx) ? langs[idx] : undefined;
      const byName = langs.find((l) => l.toLowerCase() === trimmed.toLowerCase());
      if (!byNum && !byName) {
        return finish('', errLine(`Choose one of: ${langs.join(', ')}`), 2);
      }
      chosen = byNum ?? byName!;
    }
    if (chosen === 'Flutter') {
      const registry = loadPackageSpecs();
      const flutterSpec = registry.flutter;
      const status = flutterSpec ? await inspectPackageStatus(flutterSpec) : { installed: false, version: '', raw: '' };
      if (!status.installed) {
        return finish(
          `Checking Flutter...\n${warn('Flutter is required.')}\nInstall now? [y/n]`,
          '',
          0,
          {
            promptType: 'wizard',
            promptLabel: 'Install Flutter now? [Y/n]: ',
            options: ['Yes', 'No'],
            wizard: { ...wizard, step: 'check-tool', language: chosen },
          },
        );
      }
    }
    const defPkg = defaultPackageName(wizard.name ?? 'app', wizard.projectType ?? 'Script', chosen);
    return finish(`3) Package / module name (default: ${defPkg}):`, '', 0, {
      promptType: 'wizard',
      promptLabel: `Package [${defPkg}]: `,
      defaultValue: defPkg,
      wizard: { ...wizard, step: 'pkg', language: chosen },
    });
  }

  if (wizard.step === 'check-tool') {
    const yes = !trimmed || ['y', 'yes', '1', 'true'].includes(trimmed.toLowerCase());
    const registry = loadPackageSpecs();
    const flutterSpec = registry.flutter;
    const stepsText = (flutterSpec?.install?.termux ?? []).map((s) => `  $ ${s}`).join('\n');
    const note = yes
      ? `${infoLine('Termux/Linux install steps for Flutter:')}\n${stepsText}\n${warn('In web sandbox, run "lmn install flutter" on Termux/Linux to download SDK; continuing scaffolding.')}`
      : warn("Skipped Flutter install. You can install later via: lmn install flutter");
    const defPkg = defaultPackageName(wizard.name ?? 'app', wizard.projectType ?? 'Android', wizard.language ?? 'Flutter');
    return finish(`${note}\n\n3) Package / module name (default: ${defPkg}):`, '', 0, {
      promptType: 'wizard',
      promptLabel: `Package [${defPkg}]: `,
      defaultValue: defPkg,
      wizard: { ...wizard, step: 'pkg' },
    });
  }

  if (wizard.step === 'pkg') {
    const defPkg = defaultPackageName(
      wizard.name ?? 'app',
      wizard.projectType ?? 'Script',
      wizard.language ?? 'Python',
    );
    const pkg = trimmed || defPkg;
    return finish('4) Include README.md?', '', 0, {
      promptType: 'wizard',
      promptLabel: 'Include README.md? [Y/n]: ',
      options: ['Yes', 'No'],
      wizard: { ...wizard, step: 'readme', packageName: pkg },
    });
  }

  if (wizard.step === 'readme') {
    const yes = !trimmed || ['y', 'yes', '1', 'true'].includes(trimmed.toLowerCase());
    return finish('5) Initialize Git repository (git init)?', '', 0, {
      promptType: 'wizard',
      promptLabel: 'Git init? [Y/n]: ',
      options: ['Yes', 'No'],
      wizard: { ...wizard, step: 'git', withReadme: yes },
    });
  }

  if (wizard.step === 'git') {
    const yes = !trimmed || ['y', 'yes', '1', 'true'].includes(trimmed.toLowerCase());
    return finish('6) Create src/ folder?', '', 0, {
      promptType: 'wizard',
      promptLabel: 'Create src/? [Y/n]: ',
      options: ['Yes', 'No'],
      wizard: { ...wizard, step: 'src', withGit: yes },
    });
  }

  if (wizard.step === 'src') {
    const yes = !trimmed || ['y', 'yes', '1', 'true'].includes(trimmed.toLowerCase());
    return finish('7) Generate runnable starter files?', '', 0, {
      promptType: 'wizard',
      promptLabel: 'Runnable starter? [Y/n]: ',
      options: ['Yes', 'No'],
      wizard: { ...wizard, step: 'runnable', withSrc: yes },
    });
  }

  const runnable = !trimmed || ['y', 'yes', '1', 'true'].includes(trimmed.toLowerCase());
  const created = scaffoldProjectFiles({
    name: wizard.name ?? 'MyApp',
    root: PROJECTS_DIR,
    projectType: wizard.projectType ?? 'Script',
    language: wizard.language ?? 'Python',
    packageName: wizard.packageName ?? 'my_app',
    withReadme: wizard.withReadme ?? true,
    withGit: wizard.withGit ?? true,
    withSrc: wizard.withSrc ?? true,
    runnable,
  });

  if (wizard.withGit) {
    const gitBin = await whichExecutable('git');
    if (gitBin) {
      await execFileAsync('git', ['init', '-q'], { cwd: created, timeout: 4000 }).catch(() => {});
    }
  }

  recordHistoryEvent('project_create', `${wizard.name ?? 'MyApp'} (${wizard.projectType}/${wizard.language})`, {
    type: 'remove_dir',
    path: created,
  });

  return finish(
    `${ok(`Created ${wizard.projectType} (${wizard.language}) project: ${formatDisplayPath(created)}`)}\nInspect files with: lmn tree ${formatDisplayPath(created)}`,
    '',
    0,
  );
}

function cmdProjects(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  const dir = args[0] ? expandPath(args[0]) : PROJECTS_DIR;
  if (!isWithinAllowedRoots(dir)) {
    return { stdout: '', stderr: errLine('Access outside workspace and Lmn home is restricted.'), exitCode: 2 };
  }
  const lines = [title(`Projects: ${formatDisplayPath(dir)}`)];
  if (!fs.existsSync(dir)) {
    lines.push('No projects folder yet. Create one with: lmn new MyProject');
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  if (!fs.statSync(dir).isDirectory()) {
    return { stdout: '', stderr: errLine(`Not a directory: ${formatDisplayPath(dir)}`), exitCode: 2 };
  }
  const entries = fs.readdirSync(dir, { withFileTypes: true }).sort((a, b) => {
    if (a.isDirectory() !== b.isDirectory()) return a.isDirectory() ? -1 : 1;
    return a.name.toLowerCase().localeCompare(b.name.toLowerCase());
  });
  if (entries.length === 0) {
    lines.push('The folder is empty.');
    lines.push('Start the interactive wizard with: lmn new MyApp');
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  for (const entry of entries) {
    const marker = entry.isDirectory() ? '[DIR] ' : '[FILE]';
    lines.push(`${marker.padEnd(7, ' ')} ${entry.name}`);
  }
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

function cmdProjectOpen(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  const name = args[0];
  if (!name || !safeProjectName(name)) {
    return { stdout: '', stderr: errLine('Usage: lmn project open <name>'), exitCode: 2 };
  }
  const target = path.join(PROJECTS_DIR, name);
  if (!fs.existsSync(target)) {
    return { stdout: '', stderr: errLine(`Project not found: ~/Projects/${name}`), exitCode: 2 };
  }
  return cmdTree([formatDisplayPath(target), '--depth', '2']);
}

function cmdProjectRename(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  const [oldName, newName] = args;
  if (!oldName || !newName || !safeProjectName(oldName) || !safeProjectName(newName)) {
    return { stdout: '', stderr: errLine('Usage: lmn project rename <old> <new>'), exitCode: 2 };
  }
  const src = path.join(PROJECTS_DIR, oldName);
  const dst = path.join(PROJECTS_DIR, newName);
  if (!fs.existsSync(src)) return { stdout: '', stderr: errLine(`Project not found: ${oldName}`), exitCode: 2 };
  if (fs.existsSync(dst)) return { stdout: '', stderr: errLine(`Target already exists: ${newName}`), exitCode: 2 };
  fs.renameSync(src, dst);
  return { stdout: ok(`Renamed project: ${oldName} -> ${newName}`), stderr: '', exitCode: 0 };
}

function cmdProjectDelete(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  const name = args.find((a) => !a.startsWith('-'));
  if (!name || !safeProjectName(name)) {
    return { stdout: '', stderr: errLine('Usage: lmn project delete <name> -y'), exitCode: 2 };
  }
  const target = path.join(PROJECTS_DIR, name);
  if (!fs.existsSync(target)) return { stdout: '', stderr: errLine(`Project not found: ${name}`), exitCode: 2 };
  fs.rmSync(target, { recursive: true, force: true });
  return { stdout: ok(`Deleted project: ${name}`), stderr: '', exitCode: 0 };
}

function cmdProjectSearch(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  const query = (args[0] ?? '').toLowerCase();
  if (!query) return { stdout: '', stderr: errLine('Usage: lmn project search <query>'), exitCode: 2 };
  const lines = [title(`Searching projects for '${args[0]}'`)];
  if (!fs.existsSync(PROJECTS_DIR)) {
    lines.push('No projects folder yet.');
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  const matches = fs.readdirSync(PROJECTS_DIR).filter((name) => name.toLowerCase().includes(query));
  if (matches.length === 0) lines.push('No matching projects found.');
  else matches.forEach((m) => lines.push(`  [DIR] ${m}  (~/Projects/${m})`));
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

function cmdCreateLegacy(args: string[]): {
  stdout: string;
  stderr: string;
  exitCode: number;
  meta?: CommandResult['meta'];
} {
  const name = args[0];
  if (!name) {
    return {
      stdout: '',
      stderr: '',
      exitCode: 0,
      meta: { promptType: 'create-name', promptLabel: 'Project name: ' },
    };
  }
  if (!safeProjectName(name)) {
    return { stdout: '', stderr: errLine('Use a simple folder name without slashes.'), exitCode: 2 };
  }
  const kind = args[1] ?? 'basic';
  const target = path.join(PROJECTS_DIR, name);
  if (fs.existsSync(target)) {
    return { stdout: '', stderr: errLine(`Project already exists: ${formatDisplayPath(target)}`), exitCode: 2 };
  }
  const ptype = kind === 'web' ? 'Website' : 'Script';
  const lang = kind === 'web' ? 'HTML/CSS/JS' : 'Python';
  scaffoldProjectFiles({
    name,
    root: PROJECTS_DIR,
    projectType: ptype,
    language: lang,
    packageName: defaultPackageName(name, ptype, lang),
    withReadme: true,
    withGit: false,
    withSrc: true,
    runnable: kind !== 'basic',
  });
  return { stdout: ok(`Created ${kind} project: ${formatDisplayPath(target)}`), stderr: '', exitCode: 0 };
}

function cmdClean(args: string[]): {
  stdout: string;
  stderr: string;
  exitCode: number;
  meta?: CommandResult['meta'];
} {
  if (args[0]?.toLowerCase() === 'smart') {
    return cmdCleanSmart(args.slice(1));
  }
  const skipConfirm = args.includes('-y') || args.includes('--yes');
  const lines = [title('Lmn Tool cache cleanup')];
  if (!fs.existsSync(CACHE_DIR)) {
    lines.push("Nothing to clean. Lmn Tool's own cache folder does not exist.");
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  if (!skipConfirm) {
    return {
      stdout: `${lines.join('\n')}\nTarget: ${formatDisplayPath(CACHE_DIR)}`,
      stderr: '',
      exitCode: 0,
      meta: { promptType: 'clean-confirm', promptLabel: 'Delete only this Lmn Tool cache? [y/N]: ' },
    };
  }
  fs.rmSync(CACHE_DIR, { recursive: true, force: true });
  lines.push(ok('Lmn Tool cache removed.'));
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdGit(args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const gitPath = await whichExecutable('git');
  if (!gitPath) {
    return { stdout: '', stderr: errLine('Git is not installed.'), exitCode: 127 };
  }
  const gitArgs = args.length > 0 ? args : ['status'];
  const allowed = new Set(['status', 'log', 'branch', 'diff', 'show', 'rev-parse', 'tag', 'remote', '--version']);
  if (!allowed.has(gitArgs[0])) {
    return {
      stdout: '',
      stderr: errLine(`Git subcommand '${gitArgs[0]}' is restricted in web sandbox. Allowed: status, log, branch, diff, show, rev-parse, tag, remote`),
      exitCode: 2,
    };
  }
  try {
    const res = await execFileAsync('git', gitArgs, { cwd: process.cwd(), timeout: 8000 });
    return { stdout: res.stdout.trimEnd(), stderr: res.stderr.trimEnd(), exitCode: 0 };
  } catch (err: unknown) {
    const execErr = err as { stdout?: string; stderr?: string; code?: number };
    return {
      stdout: (execErr.stdout || '').trimEnd(),
      stderr: (execErr.stderr || '').trimEnd(),
      exitCode: typeof execErr.code === 'number' ? execErr.code : 1,
    };
  }
}

async function cmdGithub(sub: string, args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  if (sub === 'status') {
    const res = await cmdGit(['status', '-sb']);
    if (res.exitCode !== 0) return res;
    const rem = await cmdGit(['remote', '-v']);
    return {
      stdout: `${title('Git repository status')}\n${res.stdout}${rem.stdout ? `\n\nRemotes:\n${rem.stdout}` : ''}`,
      stderr: res.stderr,
      exitCode: 0,
    };
  }
  if (sub === 'clone') {
    const repo = args[0];
    if (!repo) return { stdout: '', stderr: errLine('Usage: lmn github clone <owner/repo|url> [dest]'), exitCode: 2 };
    const normalized = repo.startsWith('http') || repo.startsWith('git@') ? repo : `https://github.com/${repo}.git`;
    return {
      stdout: `${title('GitHub clone')}\nRepository: ${normalized}\n${warn('Networked git clone into workspace is disabled in web preview; run this command on Termux/Linux.')}`,
      stderr: '',
      exitCode: 0,
    };
  }
  if (['pull', 'push', 'sync', 'release'].includes(sub)) {
    return {
      stdout: `${title(`GitHub ${sub}`)}\n${warn(`Remote mutation ('git ${sub}') requires your local SSH/HTTPS credentials; run on Termux/Linux.`)}`,
      stderr: '',
      exitCode: 0,
    };
  }
  return showHelp('github');
}

async function cmdAndroid(sub: string, args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  if (sub === 'apk') {
    const raw = args[0] ?? '.';
    const root = expandPath(raw);
    if (!isWithinAllowedRoots(root) || !fs.existsSync(root)) {
      return { stdout: '', stderr: errLine(`Invalid path: ${raw}`), exitCode: 2 };
    }
    const apks: string[] = [];
    const walk = (dir: string) => {
      for (const item of fs.readdirSync(dir, { withFileTypes: true })) {
        if (item.name === 'node_modules' || item.name === '.git') continue;
        const full = path.join(dir, item.name);
        if (item.isDirectory()) walk(full);
        else if (item.isFile() && item.name.endsWith('.apk')) {
          apks.push(`${humanBytes(fs.statSync(full).size).padStart(10, ' ')}  ${formatDisplayPath(full)}`);
        }
      }
    };
    walk(root);
    return {
      stdout: `${title(`Scanning APKs in ${formatDisplayPath(root)}`)}\n${
        apks.length > 0 ? apks.join('\n') : warn('No .apk files found. Build one with: lmn android build')
      }`,
      stderr: '',
      exitCode: 0,
    };
  }
  if (sub === 'adb') {
    const adbPath = await whichExecutable('adb');
    if (!adbPath) {
      return {
        stdout: '',
        stderr: errLine('adb is not installed in this container. On Termux: pkg install android-tools'),
        exitCode: 127,
      };
    }
    try {
      const res = await execFileAsync('adb', args.length ? args : ['devices'], { timeout: 5000 });
      return { stdout: res.stdout.trimEnd(), stderr: res.stderr.trimEnd(), exitCode: 0 };
    } catch (e: unknown) {
      const msg = e instanceof Error ? e.message : String(e);
      return { stdout: '', stderr: errLine(`adb failed: ${msg}`), exitCode: 1 };
    }
  }
  if (sub === 'build' || sub === 'gradle') {
    const gradlew = path.join(process.cwd(), 'gradlew');
    const hasGradle = fs.existsSync(gradlew) || Boolean(await whichExecutable('gradle'));
    if (!hasGradle) {
      return {
        stdout: '',
        stderr: errLine('Neither ./gradlew nor system gradle was found in this environment.'),
        exitCode: 127,
      };
    }
    return { stdout: ok(`Gradle ready. Run './gradlew ${args[0] ?? 'assembleDebug'}' inside an Android project.`), stderr: '', exitCode: 0 };
  }
  if (sub === 'sign') {
    return {
      stdout: '',
      stderr: errLine('apksigner is not installed in this container. Use Android build-tools on Termux/Linux.'),
      exitCode: 127,
    };
  }
  return showHelp('android');
}

async function cmdAi(sub: string, args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const cfg = loadConfig();
  const readInput = (raw: string): { content: string; isFile: boolean } => {
    const resolved = expandPath(raw);
    if (isWithinAllowedRoots(resolved) && fs.existsSync(resolved) && fs.statSync(resolved).isFile()) {
      const text = fs.readFileSync(resolved, 'utf-8');
      return { content: `File: ${formatDisplayPath(resolved)}\n\n${text.slice(0, 14_000)}`, isFile: true };
    }
    return { content: raw, isFile: false };
  };

  try {
    if (sub === 'ask') {
      const prompt = args.join(' ').trim();
      if (!prompt) return { stdout: '', stderr: errLine('Usage: lmn ai ask <prompt>'), exitCode: 2 };
      const reply = await generateAiText(
        prompt,
        'You are a concise, practical Termux and Linux software engineering assistant. Respond in plain terminal-friendly text without excessive markdown.',
        cfg.ai_model,
      );
      return { stdout: `${title('Lmn AI • ask')}\n${reply}`, stderr: '', exitCode: 0 };
    }
    if (sub === 'explain') {
      const raw = args.join(' ').trim();
      if (!raw) return { stdout: '', stderr: errLine('Usage: lmn ai explain <file|snippet>'), exitCode: 2 };
      const { content, isFile } = readInput(raw);
      const reply = await generateAiText(
        `Explain clearly what this does, key parts, and gotchas:\n\n${content}`,
        'Explain code and commands concisely for developers in a terminal.',
        cfg.ai_model,
      );
      return { stdout: `${title(`Lmn AI • explain (${isFile ? 'file' : 'snippet'})`)}\n${reply}`, stderr: '', exitCode: 0 };
    }
    if (sub === 'review') {
      const raw = args.join(' ').trim();
      if (!raw) return { stdout: '', stderr: errLine('Usage: lmn ai review <file|snippet>'), exitCode: 2 };
      const { content } = readInput(raw);
      const reply = await generateAiText(
        `Review this for bugs, edge cases, security issues, and improvements:\n\n${content}`,
        'You are a senior code reviewer. Be direct, prioritized, and concise.',
        cfg.ai_model,
      );
      return { stdout: `${title('Lmn AI • review')}\n${reply}`, stderr: '', exitCode: 0 };
    }
    if (sub === 'fix') {
      const raw = args.join(' ').trim();
      if (!raw) return { stdout: '', stderr: errLine('Usage: lmn ai fix <file|error>'), exitCode: 2 };
      const { content } = readInput(raw);
      const reply = await generateAiText(
        `Diagnose the issue and provide a concrete minimal fix:\n\n${content}`,
        'You are a debugging specialist. Provide exact root cause and fix.',
        cfg.ai_model,
      );
      return { stdout: `${title('Lmn AI • fix')}\n${reply}`, stderr: '', exitCode: 0 };
    }
    if (sub === 'commit') {
      const diffRes = await cmdGit(['diff']);
      const diff = diffRes.stdout.trim();
      if (!diff) {
        return { stdout: `${title('Lmn AI • commit')}\n${warn('No unstaged/staged git diff found in workspace.')}`, stderr: '', exitCode: 0 };
      }
      const reply = await generateAiText(
        `Write a single concise Conventional Commit message for this diff:\n\n${diff.slice(0, 12_000)}`,
        'Return only a single-line conventional commit message.',
        cfg.ai_model,
      );
      return { stdout: `${title('Lmn AI • commit message')}\n${reply}`, stderr: '', exitCode: 0 };
    }
    return showHelp('ai');
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : String(err);
    return { stdout: '', stderr: errLine(`AI error: ${msg}`), exitCode: 1 };
  }
}

function renderInstallHelp(cols = 80): { stdout: string; stderr: string; exitCode: number } {
  const registry = loadPackageSpecs();
  const byCat: Record<string, PackageSpec[]> = {};
  const labels: Record<string, string> = {};
  for (const spec of Object.values(registry)) {
    labels[spec.category] = spec.category_label;
    (byCat[spec.category] ??= []).push(spec);
  }
  const lines = [title('Lmn Install Manager'), '\nAvailable packages:'];
  for (const cat of PKG_CATEGORY_ORDER) {
    const list = byCat[cat];
    if (!list?.length) continue;
    list.sort((a, b) => a.order - b.order || a.name.localeCompare(b.name));
    lines.push(`\n${paint(`${labels[cat]}:`, '36;1')}`);
    for (const wrapped of wrapWords(list.map((i) => i.name).join('  '), Math.max(24, cols - 4))) {
      lines.push(`  ${wrapped}`);
    }
  }
  lines.push('\nCommands:');
  const cmds: Array<[string, string]> = [
    ['lmn install <package>', 'Check, install, or update a tool'],
    ['lmn installed', 'Show installed vs missing dev tools'],
    ['lmn remove <package>', 'Remove a tool with confirmation'],
  ];
  if (cols < 64) {
    for (const [usage, desc] of cmds) {
      lines.push(`  ${paint(usage, '32;1')}`);
      for (const wrapped of wrapWords(desc, Math.max(24, cols - 4))) {
        lines.push(`    ${wrapped}`);
      }
    }
  } else {
    for (const [usage, desc] of cmds) {
      lines.push(`  ${usage.padEnd(24, ' ')} ${desc}`);
    }
  }
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdInstalled(cols = 80): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const registry = loadPackageSpecs();
  const byCat: Record<string, PackageSpec[]> = {};
  const labels: Record<string, string> = {};
  for (const spec of Object.values(registry)) {
    labels[spec.category] = spec.category_label;
    (byCat[spec.category] ??= []).push(spec);
  }

  const lines = [title('Installed Development Environment')];
  let installedCount = 0;
  let totalCount = 0;

  for (const cat of PKG_CATEGORY_ORDER) {
    const list = byCat[cat];
    if (!list?.length) continue;
    list.sort((a, b) => a.order - b.order || a.name.localeCompare(b.name));
    lines.push(`\n${paint(`${labels[cat]}:`, '36;1')}`);
    const statuses = await Promise.all(list.map((spec) => inspectPackageStatus(spec).then((st) => ({ spec, st }))));
    for (const { spec, st } of statuses) {
      totalCount += 1;
      if (st.installed) {
        installedCount += 1;
        const ver = st.version ? ` ${st.version}` : '';
        lines.push(`  ${paint('✓', '32;1')} ${spec.display_name}${ver}`);
      } else {
        const hint = cols >= 54 ? ` (lmn install ${spec.name})` : '';
        lines.push(`  ${paint('✗', '31')} ${spec.display_name}${hint}`);
      }
    }
  }
  lines.push(`\nDetected ${installedCount} of ${totalCount} managed tools.`);
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdInstall(
  args: string[],
  cols = 80,
): Promise<{ stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] }> {
  if (args.length === 0 || args.includes('--help') || args.includes('-h')) {
    return renderInstallHelp(cols);
  }
  if (args[0]?.toLowerCase() === 'info') {
    const infoPkg = args[1];
    if (!infoPkg) {
      return { stdout: '', stderr: errLine('Usage: lmn install info <package>'), exitCode: 2 };
    }
    const registry = loadPackageSpecs();
    const spec = resolvePkgSpec(infoPkg, registry);
    if (!spec) {
      return { stdout: '', stderr: errLine(`Unknown package: '${infoPkg}'.`), exitCode: 2 };
    }
    const [st, latest] = await Promise.all([inspectPackageStatus(spec), fetchLatestPkgVersion(spec)]);
    const lines = [
      title(`${spec.display_name} (${spec.name})`),
      spec.description,
      '',
      `Category    : ${spec.category_label}`,
      `Size        : ${spec.size_hint ?? 'Varies by platform'}`,
      `Requirements: ${spec.requirements?.length ? spec.requirements.join(', ') : 'None'}`,
      ...(spec.homepage ? [`Homepage    : ${spec.homepage}`] : []),
      `Status      : ${st.installed ? paint(`Installed (${st.version || 'detected'}) ✓`, '32;1') : paint('Not installed ✗', '31')}`,
      `Latest      : ${latest ?? 'Unavailable offline'}`,
      ...(spec.required_for?.length ? ['Used for    :', ...spec.required_for.map((r) => `  - ${r}`)] : []),
    ];
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }

  const showInfo = args.includes('--info');
  const autoYes = args.includes('-y') || args.includes('--yes');
  const pkgArg = args.find((a) => !a.startsWith('-'));
  if (!pkgArg) return renderInstallHelp(cols);

  const registry = loadPackageSpecs();
  const spec = resolvePkgSpec(pkgArg, registry);
  if (!spec) {
    return {
      stdout: '',
      stderr: errLine(`Unknown package: '${pkgArg}'. Run 'lmn install --help' to list managed packages.`),
      exitCode: 2,
    };
  }

  if (showInfo) {
    const lines = [
      title(`${spec.display_name} (${spec.name})`),
      spec.description,
      ...(spec.homepage ? [`Homepage    : ${spec.homepage}`] : []),
      `Requires    : ${spec.requirements?.length ? spec.requirements.join(', ') : 'None'}`,
      ...(spec.required_for?.length ? ['Required for:', ...spec.required_for.map((r) => `  - ${r}`)] : []),
      'Termux steps:',
      ...(spec.install?.termux ?? []).map((s) => `  $ ${s}`),
      'Linux steps:',
      ...(spec.install?.linux ?? []).map((s) => `  $ ${s}`),
      `\nInstall ${spec.display_name} now?`,
    ];
    return {
      stdout: lines.join('\n'),
      stderr: '',
      exitCode: 0,
      meta: {
        promptType: 'install-action',
        promptLabel: `Install ${spec.display_name}? [y/n]: `,
        options: ['Yes', 'No'],
        pkgName: spec.name,
      },
    };
  }

  const lines = [`Checking ${spec.display_name}...`];
  const st = await inspectPackageStatus(spec);
  const platformKey = isTermuxEnv() ? 'termux' : 'linux';

  if (st.installed) {
    lines.push(`${paint('✓', '32;1')} ${spec.display_name} installed`);
    lines.push(`Current version: ${st.raw || st.version}`);
    lines.push('\nChecking updates...');
    const latest = await fetchLatestPkgVersion(spec);
    if (autoYes) {
      const steps = spec.update?.[platformKey] ?? spec.update?.linux ?? spec.update?.termux ?? [];
      lines.push(`\nUpdating ${spec.display_name}...`);
      const runRes = await executePackageSteps(steps, spec.display_name);
      lines.push(...runRes.logs);
      if (!runRes.ok) {
        return { stdout: lines.join('\n'), stderr: errLine(`Update for ${spec.display_name} did not complete.`), exitCode: 1 };
      }
      const after = await inspectPackageStatus(spec);
      if (latest && after.version && after.version === st.version && isOutdatedVersion(after.version, latest)) {
        lines.push(warn(`${spec.display_name} remained at ${after.version} (system repository may not provide ${latest} yet).`));
        return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
      }
      recordHistoryEvent('tool_update', `${spec.display_name} ${st.version} -> ${after.version || latest || 'latest'}`);
      lines.push(`${paint('✓', '32;1')} ${spec.display_name} updated successfully (${after.version || latest || 'latest'})`);
      return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
    }
    if (isOutdatedVersion(st.version, latest)) {
      lines.push('A newer version is available.');
      lines.push(`Installed: ${st.version}`);
      lines.push(`Latest: ${latest}`);
      lines.push(`\nUpdate ${spec.display_name} now? [y/n]`);
      return {
        stdout: lines.join('\n'),
        stderr: '',
        exitCode: 0,
        meta: {
          promptType: 'install-action',
          promptLabel: `Update ${spec.display_name}? [y/n]: `,
          options: ['Yes', 'No'],
          pkgName: spec.name,
        },
      };
    }
    lines.push(
      latest
        ? ok(`${spec.display_name} is up to date (${st.version || latest}).`)
        : infoLine('Could not check remote release version right now.'),
    );
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }

  if (autoYes) {
    for (const reqName of spec.requirements ?? []) {
      const reqSpec = resolvePkgSpec(reqName, registry);
      if (!reqSpec) continue;
      const reqStatus = await inspectPackageStatus(reqSpec);
      if (reqStatus.installed) continue;
      lines.push(warn(`Missing dependency: ${reqSpec.display_name} (${reqSpec.name})`));
      lines.push(`Installing dependency ${reqSpec.display_name}...`);
      const reqSteps = reqSpec.install?.[platformKey] ?? reqSpec.install?.linux ?? reqSpec.install?.termux ?? [];
      const reqRun = await executePackageSteps(reqSteps, reqSpec.display_name);
      lines.push(...reqRun.logs);
      if (!reqRun.ok) {
        return {
          stdout: lines.join('\n'),
          stderr: errLine(`Prerequisites for ${spec.display_name} failed to install.`),
          exitCode: 1,
        };
      }
    }

    const steps = spec.install?.[platformKey] ?? spec.install?.linux ?? spec.install?.termux ?? [];
    lines.push(`\nInstalling ${spec.display_name}...`);
    const runRes = await executePackageSteps(steps, spec.display_name);
    lines.push(...runRes.logs);
    if (!runRes.ok) {
      return {
        stdout: lines.join('\n'),
        stderr: errLine(`Could not complete ${spec.display_name} installation.`),
        exitCode: 1,
      };
    }
    const after = await inspectPackageStatus(spec);
    recordHistoryEvent('tool_install', `${spec.display_name}${after.version ? ` (${after.version})` : ''}`);
    if (after.installed) {
      const verLabel = after.version ? ` (${after.version})` : '';
      lines.push(`${paint('✓', '32;1')} ${spec.display_name}${verLabel} installed successfully`);
    } else {
      lines.push(warn(`${spec.display_name} files were installed, but '${spec.binary}' was not detected in PATH.`));
    }
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }

  lines.push(`${spec.display_name} was not found.`);
  if (spec.required_for?.length) {
    lines.push('\nRequired for:');
    for (const r of spec.required_for) lines.push(`- ${r}`);
  }
  lines.push(`\nInstall ${spec.display_name} now?`);
  lines.push('[y] Yes  [n] No  [i] Information');
  return {
    stdout: lines.join('\n'),
    stderr: '',
    exitCode: 0,
    meta: {
      promptType: 'install-action',
      promptLabel: `Install ${spec.display_name}? [y/n/i]: `,
      options: ['Yes', 'No', 'Information'],
      pkgName: spec.name,
    },
  };
}

async function cmdRemove(
  args: string[],
): Promise<{ stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] }> {
  const autoYes = args.includes('-y') || args.includes('--yes');
  const pkgArg = args.find((a) => !a.startsWith('-'));
  if (!pkgArg) {
    return { stdout: '', stderr: errLine('Usage: lmn remove <package>'), exitCode: 2 };
  }
  const registry = loadPackageSpecs();
  const spec = resolvePkgSpec(pkgArg, registry);
  const display = spec ? spec.display_name : pkgArg;
  if (spec) {
    const st = await inspectPackageStatus(spec);
    if (!st.installed) {
      return { stdout: warn(`${display} does not appear to be installed.`), stderr: '', exitCode: 0 };
    }
  }
  if (!autoYes) {
    return {
      stdout: warn(`Warning: You are removing ${display}. Continue? [y/n]`),
      stderr: '',
      exitCode: 0,
      meta: {
        promptType: 'remove-confirm',
        promptLabel: `Remove ${display}? [y/N]: `,
        options: ['Yes', 'No'],
        pkgName: spec ? spec.name : pkgArg,
      },
    };
  }
  const platformKey = isTermuxEnv() ? 'termux' : 'linux';
  const steps = spec
    ? spec.remove?.[platformKey] ?? spec.remove?.linux ?? spec.remove?.termux ?? []
    : [`apt-get remove -y ${pkgArg}`];
  const lines = [title(`Removing ${display}`)];
  const runRes = await executePackageSteps(steps, display);
  lines.push(...runRes.logs);
  if (!runRes.ok) {
    return { stdout: lines.join('\n'), stderr: errLine(`Could not remove ${display}.`), exitCode: 1 };
  }
  recordHistoryEvent('tool_remove', display);
  lines.push(ok(`Removed ${display}.`));
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdFlutter(sub: string, args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const action = sub || 'doctor';
  const flutterBin = await whichExecutable('flutter');
  if (!flutterBin) {
    return {
      stdout: `${warn('Flutter SDK was not found in this container.')}\nRun ${paint('lmn install flutter', '36')} on Termux/Linux to install it.`,
      stderr: '',
      exitCode: 127,
    };
  }
  if (action === 'doctor' || action === 'devices') {
    const res = await execFileAsync(flutterBin, [action, ...args], { timeout: 10000 }).catch((e) => e as { stdout?: string; stderr?: string });
    return { stdout: (res.stdout || '').trim(), stderr: (res.stderr || '').trim(), exitCode: 0 };
  }
  return {
    stdout: `${title(`Flutter (${action})`)}\nReady: flutter ${[action, ...args].join(' ')}`,
    stderr: '',
    exitCode: 0,
  };
}

function cmdWeb(sub: string): { stdout: string; stderr: string; exitCode: number } {
  const action = sub || 'serve';
  const pkgJsonPath = path.join(process.cwd(), 'package.json');
  if (fs.existsSync(pkgJsonPath)) {
    const pkg = JSON.parse(fs.readFileSync(pkgJsonPath, 'utf-8')) as { scripts?: Record<string, string> };
    return {
      stdout: `${title(`Web Development (${action})`)}\nScripts: ${Object.keys(pkg.scripts ?? {}).join(', ')}\nRun on Termux/Linux: lmn web ${action}`,
      stderr: '',
      exitCode: 0,
    };
  }
  return { stdout: `${title('Web serve')}\nRun on Termux/Linux: lmn web serve`, stderr: '', exitCode: 0 };
}

async function cmdPackage(sub: string, args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const pkgJsonPath = path.join(process.cwd(), 'package.json');
  if (sub === 'list') {
    const lines = [title('Installed packages (workspace npm)')];
    if (fs.existsSync(pkgJsonPath)) {
      const pkg = JSON.parse(fs.readFileSync(pkgJsonPath, 'utf-8')) as {
        dependencies?: Record<string, string>;
        devDependencies?: Record<string, string>;
      };
      for (const [k, v] of Object.entries(pkg.dependencies ?? {})) {
        lines.push(`  ${paint(k.padEnd(26, ' '), '32')} ${v}`);
      }
      for (const [k, v] of Object.entries(pkg.devDependencies ?? {})) {
        lines.push(`  ${paint(k.padEnd(26, ' '), '36')} ${v} (dev)`);
      }
    }
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  if (sub === 'search') {
    const query = args[0];
    if (!query) return { stdout: '', stderr: errLine('Usage: lmn pkg search <query>'), exitCode: 2 };
    const lines = [title(`Package search: ${query}`)];
    lines.push(`On Termux: pkg search ${query}`);
    lines.push(`On Debian/Ubuntu: apt-cache search ${query}`);
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  if (['install', 'uninstall', 'update'].includes(sub)) {
    const target = args.join(' ');
    return {
      stdout: `${title(`Package manager (${sub})`)}\n${warn(
        `System package mutations ('pkg ${sub}${target ? ` ${target}` : ''}') run directly on your Termux/Linux device.`,
      )}`,
      stderr: '',
      exitCode: 0,
    };
  }
  return showHelp('package');
}

// Pure Node.js CRC32 + PKZIP builder
const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n += 1) {
    let c = n;
    for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  return table;
})();

function crc32(buf: Buffer): number {
  let c = 0xffffffff;
  for (let i = 0; i < buf.length; i += 1) c = CRC_TABLE[(c ^ buf[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

function buildZipBuffer(entries: Array<{ name: string; data: Buffer }>): Buffer {
  const localParts: Buffer[] = [];
  const centralParts: Buffer[] = [];
  let offset = 0;
  const now = new Date();
  const dosTime = ((now.getHours() & 0x1f) << 11) | ((now.getMinutes() & 0x3f) << 5) | ((now.getSeconds() >> 1) & 0x1f);
  const dosDate = (((Math.max(1980, now.getFullYear()) - 1980) & 0x7f) << 9) | (((now.getMonth() + 1) & 0x0f) << 5) | (now.getDate() & 0x1f);

  for (const entry of entries) {
    const nameBuf = Buffer.from(entry.name.replaceAll('\\', '/'), 'utf-8');
    const compressed = zlib.deflateRawSync(entry.data, { level: 6 });
    const sum = crc32(entry.data);

    const localHeader = Buffer.alloc(30);
    localHeader.writeUInt32LE(0x04034b50, 0);
    localHeader.writeUInt16LE(20, 4);
    localHeader.writeUInt16LE(0x0800, 6);
    localHeader.writeUInt16LE(8, 8);
    localHeader.writeUInt16LE(dosTime, 10);
    localHeader.writeUInt16LE(dosDate, 12);
    localHeader.writeUInt32LE(sum, 14);
    localHeader.writeUInt32LE(compressed.length, 18);
    localHeader.writeUInt32LE(entry.data.length, 22);
    localHeader.writeUInt16LE(nameBuf.length, 26);
    localHeader.writeUInt16LE(0, 28);
    localParts.push(localHeader, nameBuf, compressed);

    const centralHeader = Buffer.alloc(46);
    centralHeader.writeUInt32LE(0x02014b50, 0);
    centralHeader.writeUInt16LE(20, 4);
    centralHeader.writeUInt16LE(20, 6);
    centralHeader.writeUInt16LE(0x0800, 8);
    centralHeader.writeUInt16LE(8, 10);
    centralHeader.writeUInt16LE(dosTime, 12);
    centralHeader.writeUInt16LE(dosDate, 14);
    centralHeader.writeUInt32LE(sum, 16);
    centralHeader.writeUInt32LE(compressed.length, 20);
    centralHeader.writeUInt32LE(entry.data.length, 24);
    centralHeader.writeUInt16LE(nameBuf.length, 28);
    centralHeader.writeUInt32LE(offset, 42);
    centralParts.push(centralHeader, nameBuf);
    offset += localHeader.length + nameBuf.length + compressed.length;
  }

  const centralDir = Buffer.concat(centralParts);
  const endRecord = Buffer.alloc(22);
  endRecord.writeUInt32LE(0x06054b50, 0);
  endRecord.writeUInt16LE(entries.length, 8);
  endRecord.writeUInt16LE(entries.length, 10);
  endRecord.writeUInt32LE(centralDir.length, 12);
  endRecord.writeUInt32LE(offset, 16);
  return Buffer.concat([...localParts, centralDir, endRecord]);
}

function cmdBackup(args: string[]): {
  stdout: string;
  stderr: string;
  exitCode: number;
  meta?: CommandResult['meta'];
} {
  const rawArg = args[0];
  if (!rawArg) return { stdout: '', stderr: errLine('Usage: lmn backup <path|auto|restore> [archive]'), exitCode: 2 };
  if (rawArg.toLowerCase() === 'auto') return cmdBackupAuto();
  if (rawArg.toLowerCase() === 'restore') return cmdBackupRestore(args.slice(1));
  const source = expandPath(rawArg);
  if (!isWithinAllowedRoots(source)) {
    return { stdout: '', stderr: errLine('Backup source must be inside ~/Projects, ~, or workspace.'), exitCode: 2 };
  }
  if (!fs.existsSync(source)) {
    return { stdout: '', stderr: errLine(`Source does not exist: ${formatDisplayPath(source)}`), exitCode: 2 };
  }
  try {
    fs.mkdirSync(BACKUPS_DIR, { recursive: true });
    const now = new Date();
    const pad = (n: number) => String(n).padStart(2, '0');
    const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
    const safeName = path.basename(source) || 'root';
    const filename = `${safeName}_${stamp}.zip`;
    const destination = path.join(BACKUPS_DIR, filename);

    const entries: Array<{ name: string; data: Buffer }> = [];
    const ignored = new Set(['.git', '__pycache__', '.venv', 'node_modules']);
    const stat = fs.statSync(source);
    if (stat.isFile()) {
      entries.push({ name: path.basename(source), data: fs.readFileSync(source) });
    } else {
      const walk = (dir: string) => {
        for (const item of fs.readdirSync(dir, { withFileTypes: true })) {
          if (item.isSymbolicLink() || ignored.has(item.name)) continue;
          const full = path.join(dir, item.name);
          if (item.isDirectory()) walk(full);
          else if (item.isFile()) entries.push({ name: path.join(safeName, path.relative(source, full)), data: fs.readFileSync(full) });
        }
      };
      walk(source);
    }

    const zipBuf = buildZipBuffer(entries);
    fs.writeFileSync(destination, zipBuf);
    return {
      stdout: `${ok(`Backup created: ${formatDisplayPath(destination)}`)}\nSize: ${humanBytes(zipBuf.length)} (${entries.length} file${entries.length === 1 ? '' : 's'})`,
      stderr: '',
      exitCode: 0,
      meta: { backupFile: filename },
    };
  } catch (exc: unknown) {
    const msg = exc instanceof Error ? exc.message : String(exc);
    return { stdout: '', stderr: errLine(`Backup failed: ${msg}`), exitCode: 1 };
  }
}

function cmdNotes(args: string[]): {
  stdout: string;
  stderr: string;
  exitCode: number;
  meta?: CommandResult['meta'];
} {
  fs.mkdirSync(DATA_DIR, { recursive: true });
  const skipConfirm = args.includes('-y') || args.includes('--yes');
  const filtered = args.filter((a) => a !== '-y' && a !== '--yes');
  const first = filtered[0];
  const validActions = new Set(['add', 'list', 'search', 'clear']);
  const action = first && validActions.has(first) ? first : 'add';
  const textParts = first && validActions.has(first) ? filtered.slice(1) : filtered;

  if (action === 'add') {
    const content = textParts.join(' ').trim();
    if (!content) {
      return { stdout: '', stderr: '', exitCode: 0, meta: { promptType: 'notes-add', promptLabel: 'Note: ' } };
    }
    const now = new Date();
    const pad = (n: number) => String(n).padStart(2, '0');
    const stamp = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
    fs.appendFileSync(NOTES_FILE, `[${stamp}] ${content}\n`, 'utf-8');
    return { stdout: ok('Note saved.'), stderr: '', exitCode: 0 };
  }
  if (action === 'list') {
    if (!fs.existsSync(NOTES_FILE)) return { stdout: 'No notes yet. Add one with: lmn notes add Your note', stderr: '', exitCode: 0 };
    const lines = fs.readFileSync(NOTES_FILE, 'utf-8').split(/\r?\n/).filter(Boolean);
    return {
      stdout: lines.length ? lines.map((l, i) => `${String(i + 1).padStart(3, ' ')}. ${l}`).join('\n') : 'No notes yet.',
      stderr: '',
      exitCode: 0,
    };
  }
  if (action === 'search') {
    const keyword = textParts.join(' ').trim();
    if (!keyword) return { stdout: '', stderr: errLine('Usage: lmn notes search KEYWORD'), exitCode: 2 };
    if (!fs.existsSync(NOTES_FILE)) return { stdout: 'No notes found.', stderr: '', exitCode: 0 };
    const matches = fs.readFileSync(NOTES_FILE, 'utf-8').split(/\r?\n/).filter((l) => l && l.toLowerCase().includes(keyword.toLowerCase()));
    return { stdout: matches.length ? matches.join('\n') : 'No matching notes.', stderr: '', exitCode: 0 };
  }
  if (action === 'clear') {
    if (!fs.existsSync(NOTES_FILE)) return { stdout: 'No notes to clear.', stderr: '', exitCode: 0 };
    if (!skipConfirm) {
      return { stdout: '', stderr: '', exitCode: 0, meta: { promptType: 'notes-clear-confirm', promptLabel: 'Delete all Lmn notes? [y/N]: ' } };
    }
    fs.rmSync(NOTES_FILE, { force: true });
    return { stdout: ok('Notes cleared.'), stderr: '', exitCode: 0 };
  }
  return { stdout: '', stderr: errLine('Unknown notes action.'), exitCode: 2 };
}

function cmdTimer(args: string[]): { stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] } {
  if (!args[0]) return { stdout: '', stderr: errLine('Usage: lmn timer <seconds>'), exitCode: 2 };
  const seconds = Number.parseInt(args[0], 10);
  if (Number.isNaN(seconds) || seconds < 0 || seconds > 86400) {
    return { stdout: '', stderr: errLine('Timer duration must be between 0 and 86400 seconds.'), exitCode: 2 };
  }
  if (seconds === 0) return { stdout: 'Timer finished!', stderr: '', exitCode: 0 };
  return { stdout: '', stderr: '', exitCode: 0, meta: { timerSeconds: seconds } };
}

function cmdRandom(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  const min = args[0] !== undefined ? Number.parseInt(args[0], 10) : 1;
  const max = args[1] !== undefined ? Number.parseInt(args[1], 10) : 100;
  if (Number.isNaN(min) || Number.isNaN(max) || min > max) {
    return { stdout: '', stderr: errLine('Usage: lmn random [min] [max] (with min <= max)'), exitCode: 2 };
  }
  return { stdout: String(crypto.randomInt(min, max + 1)), stderr: '', exitCode: 0 };
}

function cmdSize(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  if (!args[0]) return { stdout: '', stderr: errLine('Usage: lmn size <path>'), exitCode: 2 };
  const target = expandPath(args[0]);
  if (!isWithinAllowedRoots(target) || !fs.existsSync(target)) {
    return { stdout: '', stderr: errLine(`Path not found or restricted: ${args[0]}`), exitCode: 2 };
  }
  let total = 0;
  let fileCount = 0;
  const stat = fs.lstatSync(target);
  if (stat.isFile()) {
    total = stat.size;
    fileCount = 1;
  } else if (stat.isDirectory()) {
    const walk = (dir: string) => {
      for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        if (entry.isSymbolicLink() || entry.name === 'node_modules') continue;
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) walk(full);
        else if (entry.isFile()) {
          total += fs.statSync(full).size;
          fileCount += 1;
        }
      }
    };
    walk(target);
  }
  return {
    stdout: `Path  : ${formatDisplayPath(target)}\nFiles : ${fileCount}\nSize  : ${humanBytes(total)}`,
    stderr: '',
    exitCode: 0,
  };
}

function cmdTree(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  let pathArg = '.';
  let maxDepth = 3;
  let limit = 300;
  for (let i = 0; i < args.length; i += 1) {
    if (args[i] === '--depth' && i + 1 < args.length) maxDepth = Math.max(0, Number.parseInt(args[++i], 10) || 3);
    else if (args[i] === '--limit' && i + 1 < args.length) limit = Math.max(1, Number.parseInt(args[++i], 10) || 300);
    else if (!args[i].startsWith('-')) pathArg = args[i];
  }
  const root = expandPath(pathArg);
  if (!isWithinAllowedRoots(root) || !fs.existsSync(root) || !fs.statSync(root).isDirectory()) {
    return { stdout: '', stderr: errLine(`Not a directory: ${pathArg}`), exitCode: 2 };
  }
  const lines: string[] = [path.basename(root) || root];
  let shown = 0;
  let truncated = false;
  const walk = (folder: string, prefix: string, depth: number) => {
    if (depth >= maxDepth || shown >= limit) return;
    const entries = fs
      .readdirSync(folder, { withFileTypes: true })
      .filter((e) => e.name !== 'node_modules')
      .sort((a, b) => (a.isDirectory() !== b.isDirectory() ? (a.isDirectory() ? -1 : 1) : a.name.localeCompare(b.name)));
    for (let idx = 0; idx < entries.length; idx += 1) {
      if (shown >= limit) {
        truncated = true;
        return;
      }
      const item = entries[idx];
      const last = idx === entries.length - 1;
      lines.push(`${prefix}${last ? '└── ' : '├── '}${item.name}${item.isDirectory() ? '/' : ''}`);
      shown += 1;
      if (item.isDirectory() && !item.isSymbolicLink()) {
        walk(path.join(folder, item.name), prefix + (last ? '    ' : '│   '), depth + 1);
      }
    }
  };
  walk(root, '', 0);
  if (truncated) lines.push(warn(`Output limited to ${limit} entries.`));
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

function cmdHash(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  if (!args[0]) return { stdout: '', stderr: errLine('Usage: lmn hash <path>'), exitCode: 2 };
  const target = expandPath(args[0]);
  if (!isWithinAllowedRoots(target) || !fs.existsSync(target) || !fs.statSync(target).isFile()) {
    return { stdout: '', stderr: errLine(`Not a file: ${args[0]}`), exitCode: 2 };
  }
  const digest = crypto.createHash('sha256').update(fs.readFileSync(target)).digest('hex');
  return { stdout: `SHA256  ${digest}  ${formatDisplayPath(target)}`, stderr: '', exitCode: 0 };
}

function cmdDate(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  const isUtc = args.includes('--utc');
  const now = new Date();
  const pad = (n: number) => String(n).padStart(2, '0');
  if (isUtc) {
    return {
      stdout: `${now.getUTCFullYear()}-${pad(now.getUTCMonth() + 1)}-${pad(now.getUTCDate())} ${pad(now.getUTCHours())}:${pad(now.getUTCMinutes())}:${pad(now.getUTCSeconds())} UTC`,
      stderr: '',
      exitCode: 0,
    };
  }
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || 'LOCAL';
  return {
    stdout: `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())} ${tz}`,
    stderr: '',
    exitCode: 0,
  };
}

function versionTuple(value: string): number[] {
  if (!/^\d+(?:\.\d+){1,3}$/.test(value)) throw new Error('Invalid version format.');
  return value.split('.').map((p) => Number.parseInt(p, 10));
}

function compareVersions(a: number[], b: number[]): number {
  const len = Math.max(a.length, b.length);
  for (let i = 0; i < len; i += 1) {
    const av = a[i] ?? 0;
    const bv = b[i] ?? 0;
    if (av !== bv) return av > bv ? 1 : -1;
  }
  return 0;
}

async function runPythonLmn(cliArgs: string[], timeoutMs = 15_000): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const pythonBin = await whichExecutable('python3');
  const lmnEntry = path.join(process.cwd(), 'lmn');
  if (!pythonBin || !fs.existsSync(lmnEntry)) {
    return {
      stdout: '',
      stderr: errLine('Python 3 CLI entrypoint not found in workspace.'),
      exitCode: 1,
    };
  }
  try {
    const { stdout, stderr } = await execFileAsync(pythonBin, [lmnEntry, ...cliArgs], {
      cwd: process.cwd(),
      timeout: timeoutMs,
      maxBuffer: 1024 * 1024,
      env: { ...process.env, HOME: LMN_HOME },
    });
    return { stdout: stdout.trimEnd(), stderr: stderr.trimEnd(), exitCode: 0 };
  } catch (exc: unknown) {
    const e = exc as { stdout?: string; stderr?: string; code?: number; message?: string };
    return {
      stdout: String(e.stdout ?? '').trimEnd(),
      stderr: String(e.stderr ?? e.message ?? 'Command failed').trimEnd(),
      exitCode: typeof e.code === 'number' ? e.code : 1,
    };
  }
}

async function cmdSandbox(args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  if (args.length === 0) return showHelp('sandbox');
  return runPythonLmn(['sandbox', ...args], 30_000);
}

async function cmdMcp(
  args: string[],
): Promise<{ stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] }> {
  const first = args[0]?.toLowerCase() ?? '';
  if (first === 'help') return showHelp('mcp');

  if (first === 'start' && args.includes('--stdio')) {
    const probe = await new Promise<{ stdout: string; stderr: string; exitCode: number }>((resolve) => {
      const lmnEntry = path.join(process.cwd(), 'lmn');
      import('node:child_process').then(({ spawn }) => {
        const child = spawn('python3', [lmnEntry, 'mcp', 'start', '--stdio'], {
          cwd: process.cwd(),
          env: { ...process.env, HOME: LMN_HOME },
          stdio: ['pipe', 'pipe', 'pipe'],
        });
        let out = '';
        let err = '';
        child.stdout.on('data', (chunk: Buffer) => {
          out += chunk.toString('utf-8');
        });
        child.stderr.on('data', (chunk: Buffer) => {
          err += chunk.toString('utf-8');
        });
        const timer = setTimeout(() => {
          child.kill('SIGTERM');
        }, 5000);
        child.on('close', (code) => {
          clearTimeout(timer);
          resolve({ stdout: out.trim(), stderr: err.trim(), exitCode: code ?? 0 });
        });
        child.stdin.end('{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}\n');
      }).catch((e) => resolve({ stdout: '', stderr: String(e), exitCode: 1 }));
    });
    if (probe.exitCode === 0 && probe.stdout) {
      return {
        stdout: [
          ok('Stdio MCP handshake verified (one-shot probe).'),
          probe.stdout,
          'Use "lmn mcp start --stdio" inside your desktop/IDE MCP host config.',
        ].join('\n'),
        stderr: probe.stderr,
        exitCode: 0,
      };
    }
    return probe;
  }

  if (first === 'start' && args.includes('--foreground')) {
    return {
      stdout: '',
      stderr: errLine('Foreground mode blocks interactive web terminal; run "lmn mcp start" for background daemon mode.'),
      exitCode: 2,
    };
  }

  if (first === 'bundle' || first === 'export-zip') {
    const res = await runPythonLmn(['mcp', ...args], 15_000);
    if (res.exitCode === 0) {
      return {
        ...res,
        meta: {
          downloadUrl: '/api/mcp/bundle.zip',
          downloadName: 'lmn-chatgpt-mcp-plugin.zip',
        },
      };
    }
    return res;
  }

  return runPythonLmn(['mcp', ...args], 15_000);
}

async function cmdUpdate(args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const pythonBin = await whichExecutable('python3');
  const lmnEntry = path.join(process.cwd(), 'lmn');
  if (pythonBin && fs.existsSync(lmnEntry)) {
    return runPythonLmn(['update', ...args], 60_000);
  }
  const checkOnly = args.includes('--check');
  const lines = [
    title('Lmn Tool updater'),
    `Installed version : ${VERSION}`,
    `Update repository : ${UPDATE_REPO} (${UPDATE_BRANCH})`,
    'Checking GitHub...',
  ];

  try {
    const url = `https://raw.githubusercontent.com/${UPDATE_REPO}/${UPDATE_BRANCH}/version.json?cb=${Date.now()}`;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), UPDATE_TIMEOUT_MS);
    const response = await fetch(url, {
      headers: { 'User-Agent': `lmn-tool/${VERSION}`, Accept: 'application/json', 'Cache-Control': 'no-cache' },
      signal: controller.signal,
    });
    clearTimeout(timer);

    if (!response.ok) {
      return { stdout: lines.join('\n'), stderr: errLine(`GitHub returned HTTP ${response.status}`), exitCode: 1 };
    }
    const manifest = (await response.json()) as { version?: string; files?: Record<string, string> };
    const latestVersion = String(manifest.version ?? '').trim();
    const latestTuple = versionTuple(latestVersion);
    const currentTuple = versionTuple(VERSION);
    lines.push(`Latest version    : ${latestVersion}`);

    const cmp = compareVersions(latestTuple, currentTuple);
    if (cmp === 0) {
      lines.push(ok('Lmn Tool is already up to date.'));
      return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
    }
    if (cmp < 0) {
      lines.push(warn('Remote version is older than the local version.'));
      return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
    }
    const fileCount = manifest.files ? Object.keys(manifest.files).length : 1;
    if (checkOnly) {
      lines.push(ok(`Update available: ${VERSION} -> ${latestVersion} (${fileCount} file(s))`));
      return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
    }
    const pythonBin = await whichExecutable('python3');
    const lmnEntry = path.join(process.cwd(), 'lmn');
    if (pythonBin && fs.existsSync(lmnEntry)) {
      lines.push(`Downloading & verifying ${fileCount} file(s)...`);
      const res = await runShellStep(`${pythonBin} "${lmnEntry}" update`, 60_000);
      if (res.output) lines.push(res.output);
      return {
        stdout: lines.join('\n'),
        stderr: res.exitCode === 0 ? '' : errLine('Lmn Tool update did not complete.'),
        exitCode: res.exitCode,
      };
    }
    lines.push(warn(`Update available (${VERSION} -> ${latestVersion}); run 'lmn update' on Termux/Linux.`));
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  } catch (exc: unknown) {
    const msg = exc instanceof Error ? exc.message : String(exc);
    return { stdout: lines.join('\n'), stderr: errLine(`Could not check for updates: ${msg}`), exitCode: 1 };
  }
}

interface TemplateSpec {
  name: string;
  display_name?: string;
  description: string;
  project_type: string;
  language: string;
  required_tools?: string[];
  aliases?: string[];
}

function loadTemplates(): Record<string, TemplateSpec> {
  const out: Record<string, TemplateSpec> = {};
  const dir = path.join(process.cwd(), 'templates');
  if (!fs.existsSync(dir)) return out;
  for (const file of fs.readdirSync(dir).sort()) {
    if (!file.endsWith('.json')) continue;
    try {
      const parsed = JSON.parse(fs.readFileSync(path.join(dir, file), 'utf-8')) as TemplateSpec;
      const name = String(parsed.name || file.replace(/\.json$/, '')).toLowerCase();
      out[name] = { ...parsed, name };
    } catch {
      // ignore invalid json
    }
  }
  return out;
}

interface HistoryEntry {
  timestamp: string;
  kind: string;
  summary: string;
  undo?: { type?: string; path?: string };
  undone?: boolean;
}

function loadHistory(): HistoryEntry[] {
  if (!fs.existsSync(HISTORY_FILE)) return [];
  try {
    const parsed = JSON.parse(fs.readFileSync(HISTORY_FILE, 'utf-8'));
    return Array.isArray(parsed) ? (parsed as HistoryEntry[]) : [];
  } catch {
    return [];
  }
}

function recordHistoryEvent(kind: string, summary: string, undo?: { type: string; path: string }): void {
  fs.mkdirSync(DATA_DIR, { recursive: true });
  const entries = loadHistory();
  entries.push({
    timestamp: new Date().toISOString().replace('T', ' ').slice(0, 19),
    kind,
    summary,
    undo,
    undone: false,
  });
  fs.writeFileSync(HISTORY_FILE, JSON.stringify(entries.slice(-200), null, 2) + '\n', 'utf-8');
}

function cmdVersion(): { stdout: string; stderr: string; exitCode: number } {
  const pkgCount = Object.keys(loadPackageSpecs()).length;
  const tplCount = Object.keys(loadTemplates()).length;
  const lines = [
    `${APP_NAME} ${VERSION}`,
    `Build   : v${VERSION} (${UPDATE_REPO}@${UPDATE_BRANCH})`,
    `System  : ${os.type()} ${os.arch()} (${(process.env.PREFIX ?? '').startsWith('/data/data/com.termux') ? 'Termux' : 'Linux / Sandbox'})`,
    `Runtime : Node.js ${process.version.replace(/^v/, '')}`,
    `Updater : GitHub raw + SHA-256 verification`,
    `Catalog : ${pkgCount} packages, ${tplCount} templates`,
  ];
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdStatus(args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const registry = loadPackageSpecs();
  const specs = Object.values(registry);
  const statuses = await Promise.all(specs.map((s) => inspectPackageStatus(s)));
  const installedCount = statuses.filter((s) => s.installed).length;
  const projectCount = fs.existsSync(PROJECTS_DIR)
    ? fs.readdirSync(PROJECTS_DIR, { withFileTypes: true }).filter((e) => e.isDirectory() && !e.name.startsWith('.')).length
    : 0;
  let freeStr = 'Unknown';
  try {
    const st = fs.statfsSync(LMN_HOME);
    freeStr = humanBytes(Number(st.bavail) * Number(st.bsize));
  } catch {
    // ignore
  }
  const coreMissing = ['python', 'git', 'node'].filter((pkg, idx) => {
    void idx;
    const i = specs.findIndex((s) => s.name === pkg);
    return i !== -1 && !statuses[i].installed;
  }).length;
  let issues = coreMissing;
  const lmnEntry = path.join(process.cwd(), 'lmn');
  if (fs.existsSync(lmnEntry)) {
    try {
      fs.accessSync(lmnEntry, fs.constants.X_OK);
    } catch {
      issues += 1;
    }
  }
  try {
    const st = fs.statfsSync(LMN_HOME);
    const freeBytes = Number(st.bavail) * Number(st.bsize);
    if (freeBytes < 200 * 1024 * 1024) issues += 1;
  } catch {
    // ignore
  }

  const lines = [
    title('Lmn Status'),
    `Lmn      : ${VERSION}`,
    `Tools    : ${installedCount}/${specs.length} installed`,
    `Projects : ${projectCount}`,
    `Storage  : ${freeStr} free`,
    `Issues   : ${issues === 0 ? paint('0 detected ✓', '32;1') : paint(`${issues} detected (run 'lmn doctor')`, '33;1')}`,
  ];
  if (args.includes('--check')) {
    let updates = 0;
    await Promise.all(
      specs.map(async (s, i) => {
        if (!statuses[i].installed || !statuses[i].version) return;
        const latest = await fetchLatestPkgVersion(s);
        if (isOutdatedVersion(statuses[i].version, latest)) updates += 1;
      }),
    );
    lines.push(`Updates  : ${updates} available`);
  } else {
    lines.push("Updates  : Run 'lmn all update' or 'lmn upgrade check'");
  }
  const gitBin = await whichExecutable('git');
  if (gitBin && fs.existsSync(path.join(process.cwd(), '.git'))) {
    const br = await cmdGit(['rev-parse', '--abbrev-ref', 'HEAD']);
    if (br.exitCode === 0 && br.stdout) {
      lines.push(`Git      : branch ${br.stdout.trim()} (lmn github status for details)`);
    }
  }
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdAllUpdate(
  args: string[],
): Promise<{ stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] }> {
  const autoYes = args.includes('-y') || args.includes('--yes');
  const lines = [title('Lmn Full Update'), 'Checking Lmn Tool release...'];
  let lmnHasUpdate = false;
  try {
    const url = `https://raw.githubusercontent.com/${UPDATE_REPO}/${UPDATE_BRANCH}/version.json`;
    const r = await fetch(url, { headers: { 'User-Agent': `lmn-tool/${VERSION}` } });
    if (r.ok) {
      const m = (await r.json()) as { version?: string };
      const remote = String(m.version ?? '').trim();
      if (remote && compareVersions(versionTuple(remote), versionTuple(VERSION)) > 0) {
        lmnHasUpdate = true;
        lines.push(`  ↑ Lmn Tool     : ${VERSION} -> ${remote} (update available)`);
      } else {
        lines.push(`  ✓ Lmn Tool     : ${VERSION} (up to date)`);
      }
    }
  } catch {
    lines.push(warn('  Could not reach GitHub for Lmn Tool update.'));
  }

  lines.push('\nChecking installed developer tools...');
  const registry = loadPackageSpecs();
  const specs = Object.values(registry);
  const statuses = await Promise.all(specs.map((spec) => inspectPackageStatus(spec)));
  const installedList = specs
    .map((spec, idx) => ({ spec, st: statuses[idx] }))
    .filter((entry) => entry.st.installed);

  const latestList = await Promise.all(installedList.map((entry) => fetchLatestPkgVersion(entry.spec)));
  const outdated: Array<{ spec: PackageSpec; current: string; latest: string }> = [];

  for (let i = 0; i < installedList.length; i += 1) {
    const { spec, st } = installedList[i];
    const latest = latestList[i];
    if (isOutdatedVersion(st.version, latest) && latest) {
      outdated.push({ spec, current: st.version, latest });
      lines.push(`  ↑ ${spec.display_name.padEnd(14, ' ')}: ${st.version} -> ${latest} (update available)`);
    } else {
      lines.push(`  ✓ ${spec.display_name.padEnd(14, ' ')}: ${st.version || 'installed'} (up to date)`);
    }
  }

  lines.push(`\nChecked Lmn Tool and ${installedList.length} installed tool(s).`);
  if (!lmnHasUpdate && outdated.length === 0) {
    lines.push(ok('Everything is up to date.'));
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  const pendingCount = (lmnHasUpdate ? 1 : 0) + outdated.length;
  lines.push(`Updates pending: ${pendingCount}`);
  if (!autoYes) {
    return {
      stdout: lines.join('\n'),
      stderr: '',
      exitCode: 0,
      meta: {
        promptType: 'all-update-confirm',
        promptLabel: 'Continue? [y/n]: ',
        options: ['Yes', 'No'],
      },
    };
  }

  let exitCode = 0;
  if (lmnHasUpdate) {
    const updRes = await cmdUpdate([]);
    if (updRes.stdout) lines.push(updRes.stdout);
    if (updRes.stderr) lines.push(updRes.stderr);
    if (updRes.exitCode !== 0) exitCode = updRes.exitCode;
  } else if (outdated.length > 0) {
    const snap = cmdBackupAuto();
    if (snap.meta?.backupFile) {
      lines.push(`Pre-update backup : ~/LmnBackups/${snap.meta.backupFile}`);
      recordHistoryEvent('all_update_backup', `Pre-update snapshot before updating ${outdated.length} tool(s)`);
    }
  }

  const platformKey = isTermuxEnv() ? 'termux' : 'linux';
  for (const item of outdated) {
    const { spec, current, latest } = item;
    const steps = spec.update?.[platformKey] ?? spec.update?.linux ?? spec.update?.termux ?? [];
    lines.push(`\nUpdating ${spec.display_name} (${current} -> ${latest})...`);
    const runRes = await executePackageSteps(steps, spec.display_name);
    lines.push(...runRes.logs);
    if (runRes.ok) {
      const after = await inspectPackageStatus(spec);
      if (after.version && after.version === current && isOutdatedVersion(after.version, latest)) {
        lines.push(
          warn(
            `${spec.display_name} stayed at ${after.version} (system repository may not include ${latest} yet).`,
          ),
        );
      } else {
        const finalVer = after.version || latest;
        recordHistoryEvent('tool_update', `${spec.display_name} ${current} -> ${finalVer}`);
        lines.push(ok(`Updated ${spec.display_name} (${current} -> ${finalVer}).`));
      }
    } else {
      lines.push(warn(`Could not finish updating ${spec.display_name}.`));
      exitCode = 1;
    }
  }

  return { stdout: lines.join('\n'), stderr: '', exitCode };
}

function cmdTemplateList(): { stdout: string; stderr: string; exitCode: number } {
  const templates = loadTemplates();
  const lines = [title('Project Templates')];
  for (const [name, tpl] of Object.entries(templates)) {
    const reqs = (tpl.required_tools ?? []).join(', ');
    lines.push(`  ${paint(name.padEnd(18, ' '), '32;1')} ${tpl.description} [${reqs}]`);
  }
  lines.push('\nUsage: lmn new <AppName> --template <template-name>');
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdProjectDoctor(args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const raw = args[0] ?? '.';
  let target = expandPath(raw);
  if (!fs.existsSync(target) && fs.existsSync(path.join(PROJECTS_DIR, raw))) {
    target = path.join(PROJECTS_DIR, raw);
  }
  if (!isWithinAllowedRoots(target) || !fs.existsSync(target) || !fs.statSync(target).isDirectory()) {
    return { stdout: '', stderr: errLine(`Project directory not found: ${raw}`), exitCode: 2 };
  }
  const registry = loadPackageSpecs();
  const lines = [title(`Project Doctor: ${path.basename(target)}`), `Path: ${formatDisplayPath(target)}\n`, paint('Stack & SDKs:', '36;1')];
  let issues = 0;
  let warnings = 0;
  const checkTool = async (pkgName: string) => {
    const spec = registry[pkgName];
    if (!spec) return;
    const st = await inspectPackageStatus(spec);
    if (st.installed) lines.push(`  ${paint('✓', '32;1')} ${spec.display_name.padEnd(16, ' ')} ${st.version || 'Installed'}`);
    else {
      issues += 1;
      lines.push(`  ${paint('✗', '31')} ${spec.display_name.padEnd(16, ' ')} Fix: lmn install ${spec.name}`);
    }
  };
  const stacks: string[] = [];
  if (fs.existsSync(path.join(target, 'pubspec.yaml'))) {
    stacks.push('Flutter');
    await checkTool('flutter');
  }
  if (fs.existsSync(path.join(target, 'build.gradle.kts')) || fs.existsSync(path.join(target, 'settings.gradle.kts'))) {
    stacks.push('Android / Gradle');
    await checkTool('java');
    await checkTool('gradle');
  }
  if (fs.existsSync(path.join(target, 'package.json'))) {
    stacks.push('Node.js / Web');
    await checkTool('node');
    await checkTool('npm');
    if (!fs.existsSync(path.join(target, 'node_modules'))) {
      warnings += 1;
      lines.push(`  ${paint('!', '33;1')} Dependencies     node_modules missing (run: npm install)`);
    }
  }
  if (fs.existsSync(path.join(target, 'requirements.txt')) || fs.existsSync(path.join(target, 'src', 'main.py'))) {
    stacks.push('Python');
    await checkTool('python');
  }
  if (fs.existsSync(path.join(target, 'go.mod'))) {
    stacks.push('Go');
    await checkTool('go');
  }
  if (stacks.length === 0) stacks.push('Generic');
  lines.push(`\n${paint('Git & Project Files:', '36;1')}`);
  lines.push(`  ${fs.existsSync(path.join(target, '.git')) ? paint('✓', '32;1') : paint('!', '33;1')} Git repository`);
  for (const fname of ['README.md', '.gitignore']) {
    if (fs.existsSync(path.join(target, fname))) lines.push(`  ${paint('✓', '32;1')} ${fname}`);
    else {
      warnings += 1;
      lines.push(`  ${paint('!', '33;1')} Missing ${fname}`);
    }
  }
  lines.push(`\nSummary: Stack=[${stacks.join(', ')}], ${issues} missing tool(s), ${warnings} warning(s).`);
  return { stdout: lines.join('\n'), stderr: '', exitCode: issues === 0 ? 0 : 1 };
}

const WORKSPACE_PRESETS: Record<string, { description: string; tools: string[] }> = {
  'mobile-dev': { description: 'Mobile & Android / Flutter development stack', tools: ['flutter', 'java', 'android-tools', 'git', 'gradle'] },
  'web-dev': { description: 'Modern web frontend & Node.js development stack', tools: ['node', 'npm', 'vite', 'git'] },
  'python-dev': { description: 'Python scripting, CLI, and API development stack', tools: ['python', 'git', 'curl'] },
  'ai-dev': { description: 'AI, automation & Python/Node scripting stack', tools: ['python', 'node', 'git', 'curl'] },
  'systems-dev': { description: 'Go, Rust, and native C/C++ build toolchain', tools: ['go', 'rust', 'cmake', 'make', 'git'] },
};

const WORKSPACE_ALIASES: Record<string, string> = {
  mobile: 'mobile-dev',
  android: 'mobile-dev',
  web: 'web-dev',
  ai: 'ai-dev',
  python: 'python-dev',
  systems: 'systems-dev',
};

async function cmdWorkspace(args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const action = (args[0] ?? 'list').toLowerCase();
  const rawName = args[1];
  const name = rawName ? WORKSPACE_ALIASES[rawName.toLowerCase()] ?? rawName : undefined;
  if (action === 'list') {
    const lines = [title('Developer Workspaces'), `\n${paint('Built-in Presets:', '36;1')}`];
    for (const [pname, spec] of Object.entries(WORKSPACE_PRESETS)) {
      lines.push(`  ${paint(pname.padEnd(14, ' '), '32;1')} ${spec.description} [${spec.tools.join(', ')}]`);
    }
    if (fs.existsSync(WORKSPACES_DIR)) {
      const saved = fs.readdirSync(WORKSPACES_DIR).filter((f) => f.endsWith('.json'));
      if (saved.length > 0) {
        lines.push(`\n${paint('Saved Workspaces:', '36;1')}`);
        for (const f of saved) lines.push(`  ${paint(f.replace(/\.json$/, '').padEnd(14, ' '), '36;1')} saved`);
      }
    }
    lines.push('\nShortcuts: mobile, web, ai, python, systems');
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  const registry = loadPackageSpecs();
  if (action === 'create') {
    if (!name || !safeProjectName(name)) {
      return { stdout: '', stderr: errLine('Usage: lmn workspace create <name> [--tools t1,t2]'), exitCode: 2 };
    }
    const toolsIdx = args.indexOf('--tools');
    const customTools = toolsIdx !== -1 && args[toolsIdx + 1] ? args[toolsIdx + 1].split(',').map((t) => t.trim()).filter(Boolean) : null;
    const tools = customTools ?? WORKSPACE_PRESETS[name]?.tools ?? ['git', 'python', 'node'];
    fs.mkdirSync(WORKSPACES_DIR, { recursive: true });
    const dest = path.join(WORKSPACES_DIR, `${name}.json`);
    fs.writeFileSync(dest, JSON.stringify({ name, tools }, null, 2) + '\n', 'utf-8');
    recordHistoryEvent('workspace_create', `${name} (${tools.join(', ')})`, { type: 'remove_file', path: dest });
    const lines = [title(`Workspace Created: ${name}`), `Tools: ${tools.join(', ')}\n`];
    for (const t of tools) {
      const spec = resolvePkgSpec(t, registry);
      if (!spec) continue;
      const st = await inspectPackageStatus(spec);
      lines.push(`  ${st.installed ? paint('✓', '32;1') : paint('✗', '31')} ${spec.display_name} (${st.installed ? st.version || 'installed' : 'missing'})`);
    }
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  if (action === 'check') {
    const targetName = name ?? 'mobile-dev';
    const file = path.join(WORKSPACES_DIR, `${targetName}.json`);
    let tools: string[] | undefined = WORKSPACE_PRESETS[targetName]?.tools;
    if (fs.existsSync(file)) {
      const parsed = JSON.parse(fs.readFileSync(file, 'utf-8')) as { tools?: string[] };
      if (Array.isArray(parsed.tools)) {
        tools = parsed.tools;
      }
    }
    if (!tools) return { stdout: '', stderr: errLine(`Workspace '${targetName}' not found.`), exitCode: 2 };
    const lines = [title(`Workspace Check: ${targetName}`)];
    let ready = 0;
    for (const t of tools) {
      const spec = resolvePkgSpec(t, registry);
      if (!spec) continue;
      const st = await inspectPackageStatus(spec);
      if (st.installed) {
        ready += 1;
        lines.push(`  ${paint('✓', '32;1')} ${spec.display_name.padEnd(16, ' ')} ${st.version || 'Installed'}`);
      } else {
        lines.push(`  ${paint('✗', '31')} ${spec.display_name.padEnd(16, ' ')} Fix: lmn install ${spec.name}`);
      }
    }
    lines.push(`\nWorkspace readiness: ${ready}/${tools.length} tools ready.`);
    return { stdout: lines.join('\n'), stderr: '', exitCode: ready === tools.length ? 0 : 1 };
  }
  return { stdout: '', stderr: errLine('Unknown workspace action. Use list, create, or check.'), exitCode: 2 };
}

function cmdFind(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  const query = args.join(' ').trim();
  if (!query) return { stdout: '', stderr: errLine('Usage: lmn find <name>'), exitCode: 2 };
  const q = query.toLowerCase();
  const lines = [title(`Find results for '${query}'`)];
  const projs: string[] = [];
  const apks: Array<{ path: string; size: string }> = [];
  const files: Array<{ path: string; size: string }> = [];
  if (fs.existsSync(PROJECTS_DIR)) {
    for (const e of fs.readdirSync(PROJECTS_DIR)) {
      if (e.toLowerCase().includes(q)) projs.push(e);
    }
  }
  const seen = new Set<string>();
  const walk = (dir: string, depth: number) => {
    if (depth > 4) return;
    for (const item of fs.readdirSync(dir, { withFileTypes: true })) {
      if (item.name === '.git' || item.name === 'node_modules' || item.name === '.venv') continue;
      const full = path.join(dir, item.name);
      if (seen.has(full)) continue;
      if (item.isDirectory()) walk(full, depth + 1);
      else if (item.isFile()) {
        seen.add(full);
        const sizeStr = humanBytes(fs.statSync(full).size);
        if (item.name.endsWith('.apk') && (item.name.toLowerCase().includes(q) || q === 'apk')) {
          apks.push({ path: formatDisplayPath(full), size: sizeStr });
        } else if (item.name.toLowerCase().includes(q) && files.length < 20) {
          files.push({ path: formatDisplayPath(full), size: sizeStr });
        }
      }
    }
  };
  walk(process.cwd(), 0);
  if (fs.existsSync(PROJECTS_DIR)) walk(PROJECTS_DIR, 0);
  const pkgs = Object.keys(loadPackageSpecs()).filter((p) => p.includes(q));
  if (projs.length) lines.push(`\n${paint('Projects:', '36;1')}`, ...projs.map((p) => `  [DIR]  ${p} (~/Projects/${p})`));
  if (apks.length) lines.push(`\n${paint('APK Files:', '36;1')}`, ...apks.map((a) => `  [APK]  ${a.path} (${a.size})`));
  if (files.length) lines.push(`\n${paint('Files:', '36;1')}`, ...files.map((f) => `  [FILE] ${f.path} (${f.size})`));
  if (pkgs.length) lines.push(`\n${paint('Installable Packages:', '36;1')}`, ...pkgs.map((p) => `  [PKG]  ${p} (lmn install ${p})`));
  if (!projs.length && !apks.length && !files.length && !pkgs.length) lines.push('No matches found.');
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

function cmdHistory(args: string[]): { stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] } {
  const action = (args[0] ?? 'list').toLowerCase();
  const entries = loadHistory();
  if (action === 'undo') {
    const autoYes = args.includes('-y') || args.includes('--yes');
    let idx = -1;
    for (let i = entries.length - 1; i >= 0; i -= 1) {
      if (!entries[i].undone && entries[i].undo?.type) {
        idx = i;
        break;
      }
    }
    if (idx === -1) return { stdout: warn('No reversible actions found in history.'), stderr: '', exitCode: 0 };
    const item = entries[idx];
    if (!autoYes) {
      return {
        stdout: `${title('Undo Last Action')}\nAction: ${item.kind} — ${item.summary}`,
        stderr: '',
        exitCode: 0,
        meta: { promptType: 'history-undo-confirm', promptLabel: `Undo '${item.summary}'? [y/N]: `, options: ['Yes', 'No'] },
      };
    }
    const target = item.undo?.path;
    if (target && fs.existsSync(target)) fs.rmSync(target, { recursive: true, force: true });
    entries[idx].undone = true;
    fs.writeFileSync(HISTORY_FILE, JSON.stringify(entries, null, 2) + '\n', 'utf-8');
    return { stdout: ok(`Undone: ${item.summary}`), stderr: '', exitCode: 0 };
  }
  const lines = [title('Lmn Activity History')];
  if (entries.length === 0) {
    lines.push('No recorded actions yet. Create a project or run a backup.');
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  const recent = [...entries].reverse().slice(0, 20);
  recent.forEach((item, i) => {
    lines.push(`  ${String(i + 1).padStart(2, ' ')}. [${item.timestamp}] ${paint(item.kind, '36;1')} — ${item.summary}${item.undone ? paint(' [undone]', '33') : ''}`);
  });
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdPlugin(args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  return runPythonLmn(['plugin', ...args], 15_000);
}

function cmdSecurity(args: string[]): { stdout: string; stderr: string; exitCode: number } {
  const action = args[0] && args[0] !== 'scan' ? 'scan' : 'scan';
  const rawPath = args[0] === 'scan' ? args[1] ?? '.' : args[0] ?? '.';
  void action;
  const target = expandPath(rawPath);
  if (!isWithinAllowedRoots(target) || !fs.existsSync(target) || !fs.statSync(target).isDirectory()) {
    return { stdout: '', stderr: errLine(`Directory not found or restricted: ${rawPath}`), exitCode: 2 };
  }
  const findings: Array<{ severity: string; file: string; issue: string }> = [];
  if (!fs.existsSync(path.join(target, '.gitignore'))) {
    findings.push({ severity: 'LOW', file: '.', issue: 'Missing .gitignore file' });
  }
  const patterns: Array<[string, RegExp, string]> = [
    ['Google API Key', /\b(AIza[0-9A-Za-z\-_]{30,45})\b/, 'HIGH'],
    ['OpenAI / Token Key', /\b(sk-[A-Za-z0-9]{20,})\b/, 'HIGH'],
    ['GitHub PAT', /\b(gh[pousr]_[A-Za-z0-9]{24,})\b/, 'HIGH'],
    ['AWS Access Key', /\b(AKIA[0-9A-Z]{16})\b/, 'HIGH'],
  ];
  const walk = (dir: string) => {
    for (const item of fs.readdirSync(dir, { withFileTypes: true })) {
      if (['.git', 'node_modules', '.venv', 'dist', '__pycache__'].includes(item.name)) continue;
      const full = path.join(dir, item.name);
      if (item.isDirectory()) walk(full);
      else if (item.isFile()) {
        const rel = path.relative(target, full);
        if (['.env', '.env.local', 'id_rsa', 'keystore.jks'].includes(item.name)) {
          findings.push({ severity: 'MEDIUM', file: rel, issue: `Sensitive file '${item.name}' present in workspace` });
        }
        const st = fs.statSync(full);
        if (st.size > 256_000) continue;
        const text = fs.readFileSync(full, 'utf-8');
        text.split(/\r?\n/).forEach((line, idx) => {
          for (const [label, rx, sev] of patterns) {
            const m = line.match(rx);
            if (m) {
              const masked = `${m[1].slice(0, 5)}***${m[1].slice(-3)}`;
              findings.push({ severity: sev, file: `${rel}:${idx + 1}`, issue: `Possible ${label} (${masked})` });
            }
          }
        });
      }
    }
  };
  walk(target);
  const lines = [title(`Security Scan: ${formatDisplayPath(target)}`)];
  if (findings.length === 0) {
    lines.push(ok('No exposed secrets or obvious security issues detected.'));
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  for (const f of findings) {
    lines.push(`  [${paint(f.severity, f.severity === 'HIGH' ? '31;1' : '33;1')}] ${f.file} — ${f.issue}`);
  }
  const highs = findings.filter((f) => f.severity === 'HIGH').length;
  lines.push(warn(`\nFound ${findings.length} issue(s) (${highs} high severity).`));
  return { stdout: lines.join('\n'), stderr: '', exitCode: highs > 0 ? 1 : 0 };
}

function cmdBackupAuto(): { stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] } {
  fs.mkdirSync(BACKUPS_DIR, { recursive: true });
  const stamp = new Date().toISOString().replace(/[-:]/g, '').replace('T', '_').slice(0, 15);
  const filename = `lmn_auto_${stamp}.zip`;
  const dest = path.join(BACKUPS_DIR, filename);
  const entries: Array<{ name: string; data: Buffer }> = [];
  for (const [label, folder] of [['Projects', PROJECTS_DIR], ['config', CONFIG_DIR], ['data', DATA_DIR]] as const) {
    if (!fs.existsSync(folder)) continue;
    const walk = (dir: string) => {
      for (const item of fs.readdirSync(dir, { withFileTypes: true })) {
        if (item.isSymbolicLink() || ['.git', 'node_modules', '__pycache__'].includes(item.name)) continue;
        const full = path.join(dir, item.name);
        if (item.isDirectory()) walk(full);
        else if (item.isFile()) entries.push({ name: path.join(label, path.relative(folder, full)), data: fs.readFileSync(full) });
      }
    };
    walk(folder);
  }
  if (entries.length === 0) return { stdout: warn('Nothing to back up yet.'), stderr: '', exitCode: 0 };
  const zipBuf = buildZipBuffer(entries);
  fs.writeFileSync(dest, zipBuf);
  recordHistoryEvent('backup_auto', `${filename} (${entries.length} files)`, { type: 'remove_file', path: dest });
  return {
    stdout: `${ok(`Auto backup created: ${formatDisplayPath(dest)}`)}\nFiles: ${entries.length}  |  Size: ${humanBytes(zipBuf.length)}`,
    stderr: '',
    exitCode: 0,
    meta: { backupFile: filename },
  };
}

function cmdBackupRestore(args: string[]): { stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] } {
  fs.mkdirSync(BACKUPS_DIR, { recursive: true });
  const zips = fs.readdirSync(BACKUPS_DIR).filter((f) => f.endsWith('.zip')).sort().reverse();
  const target = args.find((a) => !a.startsWith('-')) ?? zips[0];
  if (!target) return { stdout: warn('No backup archives found in ~/LmnBackups.'), stderr: '', exitCode: 0 };
  const autoYes = args.includes('-y') || args.includes('--yes');
  if (!autoYes) {
    return {
      stdout: `${title('Lmn Backup Restore')}\nArchive: ${target}`,
      stderr: '',
      exitCode: 0,
      meta: {
        promptType: 'backup-restore-confirm',
        promptLabel: `Restore '${target}'? [y/N]: `,
        options: ['Yes', 'No'],
      },
    };
  }
  return { stdout: ok(`Selected backup archive '${target}' ready (run on Termux/Linux for full zip extraction).`), stderr: '', exitCode: 0 };
}

function cmdCleanSmart(args: string[]): { stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] } {
  const autoYes = args.includes('-y') || args.includes('--yes');
  const targets: Array<{ label: string; targetPath: string }> = [];
  if (fs.existsSync(CACHE_DIR)) targets.push({ label: 'Lmn cache', targetPath: CACHE_DIR });
  for (const [label, cpath] of [
    ['Gradle cache', path.join(LMN_HOME, '.gradle', 'caches')],
    ['npm cache', path.join(LMN_HOME, '.npm', '_cacache')],
    ['pip cache', path.join(LMN_HOME, '.cache', 'pip')],
  ] as const) {
    if (fs.existsSync(cpath)) targets.push({ label, targetPath: cpath });
  }
  if (fs.existsSync(PROJECTS_DIR)) {
    for (const proj of fs.readdirSync(PROJECTS_DIR, { withFileTypes: true })) {
      if (!proj.isDirectory()) continue;
      for (const art of ['__pycache__', '.pytest_cache', '.dart_tool', 'dist', 'build', '.gradle']) {
        const candidate = path.join(PROJECTS_DIR, proj.name, art);
        if (fs.existsSync(candidate)) targets.push({ label: `Build artifact (${art})`, targetPath: candidate });
      }
    }
  }
  if (fs.existsSync(BACKUPS_DIR)) {
    const oldZips = fs.readdirSync(BACKUPS_DIR).filter((f) => f.endsWith('.zip')).sort().reverse().slice(5);
    for (const z of oldZips) targets.push({ label: 'Old backup', targetPath: path.join(BACKUPS_DIR, z) });
  }
  if (targets.length === 0) return { stdout: ok('Workspace and caches are already clean.'), stderr: '', exitCode: 0 };
  if (!autoYes) {
    return {
      stdout: [title('Lmn Smart Clean'), ...targets.map((t) => `  - ${t.label}: ${formatDisplayPath(t.targetPath)}`)].join('\n'),
      stderr: '',
      exitCode: 0,
      meta: { promptType: 'clean-smart-confirm', promptLabel: 'Delete temporary/cache files? [y/N]: ', options: ['Yes', 'No'] },
    };
  }
  for (const t of targets) fs.rmSync(t.targetPath, { recursive: true, force: true });
  return { stdout: ok(`Smart clean removed ${targets.length} item(s).`), stderr: '', exitCode: 0 };
}

function resolveTargetProjectDir(raw?: string): string | null {
  let target = expandPath(raw || '.');
  if (!fs.existsSync(target) && raw && fs.existsSync(path.join(PROJECTS_DIR, raw))) {
    target = path.join(PROJECTS_DIR, raw);
  }
  if (!isWithinAllowedRoots(target) || !fs.existsSync(target) || !fs.statSync(target).isDirectory()) {
    return null;
  }
  return target;
}

interface AnalyzedProject {
  path: string;
  type: string;
  languages: string[];
  engine: string;
  configs: string[];
  detectedTools: Array<{ name: string; displayName: string; version: string }>;
  missingTools: Array<{ name: string; displayName: string }>;
  webScripts: Record<string, string>;
  issues: Array<{ kind: string; target: string; label: string; fix: string }>;
}

async function analyzeProjectDir(target: string): Promise<AnalyzedProject> {
  const commonFiles = [
    'pubspec.yaml',
    'settings.gradle.kts',
    'settings.gradle',
    'build.gradle.kts',
    'build.gradle',
    'AndroidManifest.xml',
    'package.json',
    'tsconfig.json',
    'vite.config.ts',
    'vite.config.js',
    'next.config.mjs',
    'next.config.ts',
    'next.config.js',
    'requirements.txt',
    'pyproject.toml',
    'setup.py',
    'go.mod',
    'Cargo.toml',
    '.gitignore',
    'README.md',
  ];
  const configs = commonFiles.filter((f) => fs.existsSync(path.join(target, f)));
  if (fs.existsSync(path.join(target, 'app', 'build.gradle.kts')) || fs.existsSync(path.join(target, 'app', 'build.gradle'))) {
    configs.push('app/build.gradle*');
  }

  let projType = 'Generic Directory';
  let languages: string[] = [];
  let engine = 'None';
  let requiredTools: string[] = [];
  let webScripts: Record<string, string> = {};

  if (fs.existsSync(path.join(target, 'pubspec.yaml'))) {
    projType = 'Flutter Application';
    languages = ['Dart'];
    engine = 'Flutter SDK';
    requiredTools = ['flutter', 'android-tools'];
  } else if (
    fs.existsSync(path.join(target, 'build.gradle.kts')) ||
    fs.existsSync(path.join(target, 'build.gradle')) ||
    fs.existsSync(path.join(target, 'settings.gradle.kts')) ||
    fs.existsSync(path.join(target, 'app', 'build.gradle.kts'))
  ) {
    projType = 'Android Application';
    languages = ['Kotlin', 'Java'];
    engine = 'Gradle / Android SDK';
    requiredTools = ['java', 'kotlin', 'gradle', 'android-tools'];
  } else if (fs.existsSync(path.join(target, 'package.json'))) {
    engine = 'npm / Node.js';
    requiredTools = ['node', 'npm'];
    try {
      const pkgData = JSON.parse(fs.readFileSync(path.join(target, 'package.json'), 'utf-8')) as {
        dependencies?: Record<string, string>;
        devDependencies?: Record<string, string>;
        scripts?: Record<string, string>;
      };
      const deps = { ...(pkgData.dependencies ?? {}), ...(pkgData.devDependencies ?? {}) };
      webScripts = pkgData.scripts ?? {};
      if ('next' in deps) {
        projType = 'Next.js Web Application';
        engine = 'Next.js';
      } else if ('vite' in deps || 'react' in deps) {
        projType = 'react' in deps ? 'React / Vite Web Application' : 'Vite Web Application';
        engine = 'Vite';
        requiredTools.push('vite');
      } else {
        projType = 'Node.js / Web Application';
      }
      languages = fs.existsSync(path.join(target, 'tsconfig.json')) || 'typescript' in deps ? ['TypeScript', 'JavaScript'] : ['JavaScript'];
    } catch {
      projType = 'Node.js / Web Application';
      languages = ['JavaScript'];
    }
  } else if (
    fs.existsSync(path.join(target, 'requirements.txt')) ||
    fs.existsSync(path.join(target, 'pyproject.toml')) ||
    fs.existsSync(path.join(target, 'setup.py')) ||
    fs.readdirSync(target).some((f) => f.endsWith('.py')) ||
    (fs.existsSync(path.join(target, 'src')) && fs.readdirSync(path.join(target, 'src')).some((f) => f.endsWith('.py')))
  ) {
    projType = 'Python Application';
    languages = ['Python'];
    engine = 'pip / Python 3';
    requiredTools = ['python'];
  } else if (fs.existsSync(path.join(target, 'go.mod'))) {
    projType = 'Go Application';
    languages = ['Go'];
    engine = 'Go Toolchain';
    requiredTools = ['go'];
  } else if (fs.existsSync(path.join(target, 'Cargo.toml'))) {
    projType = 'Rust Application';
    languages = ['Rust'];
    engine = 'Cargo';
    requiredTools = ['rust'];
  } else if (fs.existsSync(path.join(target, 'index.html'))) {
    projType = 'Static Website';
    languages = ['HTML', 'CSS', 'JavaScript'];
    engine = 'Static HTTP';
  }

  const registry = loadPackageSpecs();
  const detectedTools: Array<{ name: string; displayName: string; version: string }> = [];
  const missingTools: Array<{ name: string; displayName: string }> = [];
  for (const key of Array.from(new Set(requiredTools))) {
    const spec = resolvePkgSpec(key, registry);
    if (!spec) continue;
    const st = await inspectPackageStatus(spec);
    if (st.installed) detectedTools.push({ name: spec.name, displayName: spec.display_name, version: st.version || 'Installed' });
    else missingTools.push({ name: spec.name, displayName: spec.display_name });
  }

  const issues: Array<{ kind: string; target: string; label: string; fix: string }> = [];
  for (const m of missingTools) {
    issues.push({ kind: 'missing_tool', target: m.name, label: `Missing ${m.displayName}`, fix: `lmn install ${m.name}` });
  }
  if (fs.existsSync(path.join(target, 'package.json')) && !fs.existsSync(path.join(target, 'node_modules'))) {
    issues.push({ kind: 'missing_node_modules', target, label: 'Missing node_modules dependencies', fix: 'npm install' });
  }
  const lmnPath = path.join(target, 'lmn');
  if (fs.existsSync(lmnPath)) {
    try {
      fs.accessSync(lmnPath, fs.constants.X_OK);
    } catch {
      issues.push({ kind: 'chmod_lmn', target: lmnPath, label: './lmn script is not executable', fix: 'chmod +x ./lmn' });
    }
  }
  if (!fs.existsSync(path.join(target, '.gitignore'))) {
    issues.push({ kind: 'missing_gitignore', target: path.join(target, '.gitignore'), label: 'Missing .gitignore file', fix: 'Create tailored .gitignore' });
  }
  if (!fs.existsSync(path.join(target, 'README.md'))) {
    issues.push({ kind: 'missing_readme', target: path.join(target, 'README.md'), label: 'Missing README.md file', fix: 'Create starter README.md' });
  }
  if (!fs.existsSync(path.join(target, '.git'))) {
    issues.push({ kind: 'missing_git', target, label: 'Git repository not initialized', fix: 'git init' });
  }

  return { path: target, type: projType, languages, engine, configs, detectedTools, missingTools, webScripts, issues };
}

async function cmdAnalyze(args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const raw = args[0] ?? '.';
  const target = resolveTargetProjectDir(raw);
  if (!target) return { stdout: '', stderr: errLine(`Project directory not found or restricted: ${raw}`), exitCode: 2 };
  const info = await analyzeProjectDir(target);
  const lines = [
    title('Project Analysis'),
    `Path     : ${formatDisplayPath(target)}`,
    `Type     : ${info.type}`,
    `Language : ${info.languages.length ? info.languages.join(', ') : 'Unknown'}`,
    `Engine   : ${info.engine}`,
    `Config   : ${info.configs.length ? info.configs.join(', ') : 'None detected'}`,
  ];
  if (info.detectedTools.length) {
    lines.push(`\n${paint('Detected:', '32;1')}`);
    for (const t of info.detectedTools) lines.push(`  ${paint('✓', '32;1')} ${t.displayName.padEnd(16, ' ')} ${t.version}`);
  }
  if (info.missingTools.length) {
    lines.push(`\n${paint('Missing:', '31;1')}`);
    for (const m of info.missingTools) lines.push(`  ${paint('✗', '31')} ${m.displayName}`);
    lines.push(`\nSuggestion: Run: lmn install ${info.missingTools[0].name}`);
  } else {
    lines.push('', ok('All core project tools are available.'));
  }
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdDetect(args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number }> {
  const raw = args[0] ?? '.';
  const target = resolveTargetProjectDir(raw);
  if (!target) return { stdout: '', stderr: errLine(`Directory not found or restricted: ${raw}`), exitCode: 2 };
  const info = await analyzeProjectDir(target);
  const lines = [title('Environment Detection'), `Detected : ${info.type} (${path.basename(target)})`];
  if (info.languages.length) lines.push(`Stack    : ${info.languages.join(', ')}`);
  if (info.detectedTools.length) {
    lines.push(`Ready    : ${info.detectedTools.map((t) => `${t.displayName} ${t.version}`).join(', ')}`);
  }
  if (info.missingTools.length) {
    lines.push(`Missing  : ${info.missingTools.map((m) => m.displayName).join(', ')}`);
    for (const m of info.missingTools) lines.push(`Recommendation: lmn install ${m.name}`);
  } else {
    const nonTool = info.issues.filter((i) => i.kind !== 'missing_tool');
    if (nonTool.length) {
      lines.push(`Gaps     : ${nonTool.slice(0, 3).map((i) => i.label).join(', ')}`);
      lines.push('Recommendation: lmn fix');
    } else {
      lines.push(ok('Environment matches detected project cleanly.'));
    }
  }
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdFixSmart(
  args: string[],
  cols = 80,
): Promise<{ stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] }> {
  const autoYes = args.includes('-y') || args.includes('--yes');
  const autoFlag = args.includes('--auto');
  const positional = args.filter((a) => !a.startsWith('-'));

  let target = process.cwd();
  if (positional.length > 0 && !autoFlag) {
    const maybeDir = resolveTargetProjectDir(positional.join(' '));
    if (!maybeDir) {
      return cmdAi('fix', args);
    }
    target = maybeDir;
  } else if (positional.length > 0) {
    const maybeDir = resolveTargetProjectDir(positional[0]);
    if (maybeDir) target = maybeDir;
  }

  const info = await analyzeProjectDir(target);
  const lines = [title(`Lmn Auto-Fix: ${path.basename(target)}`)];
  if (info.issues.length === 0) {
    lines.push(ok('No repairable problems detected.'));
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  lines.push('Detected problems & proposed fixes:');
  info.issues.forEach((iss, i) => {
    lines.push(`  ${i + 1}. ${paint(iss.label, '33;1')} -> ${iss.fix}`);
  });
  if (!autoYes) {
    return {
      stdout: lines.join('\n'),
      stderr: '',
      exitCode: 0,
      meta: { promptType: 'fix-confirm', promptLabel: 'Apply these fixes? [y/N]: ', options: ['Yes', 'No'] },
    };
  }

  let fixed = 0;
  for (const iss of info.issues) {
    if (iss.kind === 'chmod_lmn') {
      fs.chmodSync(iss.target, fs.statSync(iss.target).mode | 0o111);
      lines.push(ok('Made ./lmn executable'));
      fixed += 1;
    } else if (iss.kind === 'missing_gitignore') {
      fs.writeFileSync(iss.target, '__pycache__/\n*.py[cod]\n.env\n.venv/\nnode_modules/\ndist/\nbuild/\n.gradle/\n*.apk\n', 'utf-8');
      lines.push(ok('Created .gitignore'));
      fixed += 1;
    } else if (iss.kind === 'missing_readme') {
      fs.writeFileSync(iss.target, `# ${path.basename(target)}\n\n- Type: ${info.type}\n- Language: ${info.languages.join(', ') || 'General'}\n`, 'utf-8');
      lines.push(ok('Created README.md'));
      fixed += 1;
    } else if (iss.kind === 'missing_git' && (await whichExecutable('git'))) {
      const res = await execFileAsync('git', ['init', '-q'], { cwd: target, timeout: 4000 }).catch(() => null);
      if (res) {
        lines.push(ok('Initialized Git repository'));
        fixed += 1;
      }
    } else if (iss.kind === 'missing_node_modules' && (await whichExecutable('npm'))) {
      const step = await runShellStep(`cd "${target}" && npm install`, 120_000);
      if (step.exitCode === 0) {
        lines.push(ok('Installed npm dependencies'));
        fixed += 1;
      }
    } else if (iss.kind === 'missing_tool') {
      const inst = await cmdInstall([iss.target, '-y'], cols);
      if (inst.exitCode === 0) {
        if (inst.stdout) lines.push(inst.stdout);
        fixed += 1;
      }
    }
  }
  if (fixed > 0) recordHistoryEvent('auto_fix', `${path.basename(target)}: applied ${fixed} fix(es)`);
  lines.push(`\nAuto-fix complete: ${fixed}/${info.issues.length} fix(es) applied.`);
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdDeploy(
  args: string[],
): Promise<{ stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] }> {
  const autoYes = args.includes('-y') || args.includes('--yes');
  const positional = args.filter((a) => !a.startsWith('-'));
  const target = resolveTargetProjectDir(positional[0] ?? '.');
  if (!target) return { stdout: '', stderr: errLine(`Project directory not found or restricted: ${positional[0] ?? '.'}`), exitCode: 2 };

  const info = await analyzeProjectDir(target);
  const ptype = info.type;
  let plan = 'Create clean release archive in dist/';
  let runCmdStr = '';
  if (ptype.includes('Flutter')) {
    plan = 'Build Flutter APK (flutter build apk)';
    runCmdStr = 'flutter build apk';
  } else if (ptype.includes('Android')) {
    plan = 'Build Android APK (./gradlew assembleDebug)';
    runCmdStr = fs.existsSync(path.join(target, 'gradlew')) ? './gradlew assembleDebug' : 'gradle assembleDebug';
  } else if (fs.existsSync(path.join(target, 'package.json')) && info.webScripts.build) {
    plan = 'Build Web production bundle (npm run build)';
    runCmdStr = 'npm run build';
  } else if (ptype.includes('Python')) {
    plan = 'Compile-check Python sources & create dist/ release ZIP';
  } else if (ptype.includes('Go')) {
    plan = `Build Go binary -> dist/${path.basename(target)}`;
    runCmdStr = `mkdir -p dist && go build -o dist/${path.basename(target)} ./...`;
  } else if (ptype.includes('Rust')) {
    plan = 'Build Rust release binary (cargo build --release)';
    runCmdStr = 'cargo build --release';
  }

  const lines = [title(`Lmn Deploy: ${path.basename(target)}`), `Detected type : ${ptype}`, `Project path  : ${formatDisplayPath(target)}`, `Action        : ${plan}`];
  if (!autoYes) {
    return {
      stdout: lines.join('\n'),
      stderr: '',
      exitCode: 0,
      meta: { promptType: 'deploy-confirm', promptLabel: 'Proceed with build/deploy? [Y/n]: ', options: ['Yes', 'No'] },
    };
  }

  if (runCmdStr) {
    const res = await runShellStep(`cd "${target}" && ${runCmdStr}`, 120_000);
    if (res.output) lines.push(...res.output.split(/\r?\n/).slice(-8));
    if (res.exitCode !== 0) return { stdout: lines.join('\n'), stderr: errLine(`Build failed (exit ${res.exitCode}).`), exitCode: res.exitCode };
    recordHistoryEvent('project_deploy', `${path.basename(target)} (${ptype})`);
    lines.push(ok('Build & deploy step completed successfully.'));
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }

  if (ptype.includes('Python')) {
    const pyCheck = await runShellStep(`cd "${target}" && python3 -m compileall -q .`, 20_000);
    if (pyCheck.exitCode !== 0) {
      return { stdout: lines.join('\n'), stderr: errLine(`Python syntax check failed: ${pyCheck.output}`), exitCode: 1 };
    }
    lines.push(ok('Python bytecode compile check passed.'));
  }

  const distDir = path.join(target, 'dist');
  fs.mkdirSync(distDir, { recursive: true });
  const archiveName = `${path.basename(target)}-release.zip`;
  const archivePath = path.join(distDir, archiveName);
  const zipEntries: Array<{ name: string; data: Buffer }> = [];
  const walkZip = (dir: string) => {
    for (const item of fs.readdirSync(dir, { withFileTypes: true })) {
      if (item.isSymbolicLink() || ['.git', 'node_modules', '__pycache__', '.venv', 'dist'].includes(item.name)) continue;
      const full = path.join(dir, item.name);
      if (item.isDirectory()) walkZip(full);
      else if (item.isFile()) zipEntries.push({ name: path.join(path.basename(target), path.relative(target, full)), data: fs.readFileSync(full) });
    }
  };
  walkZip(target);
  const buf = buildZipBuffer(zipEntries);
  fs.writeFileSync(archivePath, buf);
  recordHistoryEvent('project_deploy', `${path.basename(target)} -> ${archiveName}`);
  lines.push(ok(`Release package ready: ${formatDisplayPath(archivePath)} (${zipEntries.length} files, ${humanBytes(buf.length)})`));
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdUpgrade(args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] }> {
  const action = (args[0] ?? 'check').toLowerCase();
  if (action === 'all') return cmdAllUpdate(args.slice(1));
  if (action !== 'check') return { stdout: '', stderr: errLine('Usage: lmn upgrade check'), exitCode: 2 };

  const lines = [title('Lmn Upgrade Check'), 'Updates Found:'];
  let updatesFound = 0;
  let lmnRemote = '';
  try {
    const r = await fetch(`https://raw.githubusercontent.com/${UPDATE_REPO}/${UPDATE_BRANCH}/version.json`, {
      headers: { 'User-Agent': `lmn-tool/${VERSION}` },
    });
    if (r.ok) {
      const m = (await r.json()) as { version?: string };
      const remote = String(m.version ?? '').trim();
      if (remote && compareVersions(versionTuple(remote), versionTuple(VERSION)) > 0) {
        lmnRemote = remote;
        updatesFound += 1;
      }
    }
  } catch {
    // ignore
  }
  lines.push(
    lmnRemote
      ? `  ${paint('↑', '33;1')} ${'Lmn Tool'.padEnd(14, ' ')}: ${VERSION} -> ${lmnRemote}`
      : `  ${paint('✓', '32;1')} ${'Lmn Tool'.padEnd(14, ' ')}: No update (${VERSION})`,
  );

  const registry = loadPackageSpecs();
  const specs = Object.values(registry);
  const statuses = await Promise.all(specs.map((s) => inspectPackageStatus(s)));
  const installed = specs.map((s, idx) => ({ spec: s, st: statuses[idx] })).filter((x) => x.st.installed);
  const latestArr = await Promise.all(installed.map((x) => fetchLatestPkgVersion(x.spec)));

  for (let i = 0; i < installed.length; i += 1) {
    const { spec, st } = installed[i];
    const latest = latestArr[i];
    if (latest && isOutdatedVersion(st.version, latest)) {
      updatesFound += 1;
      lines.push(`  ${paint('↑', '33;1')} ${spec.display_name.padEnd(14, ' ')}: ${st.version} -> ${latest}`);
    } else {
      lines.push(`  ${paint('✓', '32;1')} ${spec.display_name.padEnd(14, ' ')}: ${st.version ? `No update (${st.version})` : 'No update'}`);
    }
  }

  lines.push(`\nChecked ${installed.length} installed tool(s); ${updatesFound} update(s) available.`);
  if (updatesFound > 0) lines.push("Run 'lmn all update' to install updates with confirmation.");
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

const PROFILES: Record<string, { title: string; description: string; tools: string[] }> = {
  mobile: { title: 'Mobile & Android Developer', description: 'Java, Kotlin, Gradle, Android Tools, Flutter & Git', tools: ['java', 'kotlin', 'gradle', 'android-tools', 'flutter', 'git'] },
  android: { title: 'Android Developer', description: 'Java, Kotlin, Gradle, Android Tools & Git', tools: ['java', 'kotlin', 'gradle', 'android-tools', 'git'] },
  web: { title: 'Web Frontend & Node.js Developer', description: 'Node.js, npm, Vite & Git', tools: ['node', 'npm', 'vite', 'git'] },
  python: { title: 'Python & CLI Developer', description: 'Python 3, Git & cURL', tools: ['python', 'git', 'curl'] },
  ai: { title: 'AI & Automation Developer', description: 'Python 3, Node.js, Git & cURL', tools: ['python', 'node', 'git', 'curl'] },
  systems: { title: 'Systems & Native Developer', description: 'Go, Rust, CMake, Make & Git', tools: ['go', 'rust', 'cmake', 'make', 'git'] },
};

async function cmdProfile(
  args: string[],
  cols = 80,
): Promise<{ stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] }> {
  const autoYes = args.includes('-y') || args.includes('--yes');
  const raw = (args.find((a) => !a.startsWith('-')) ?? 'list').toLowerCase();
  if (raw === 'list') {
    const lines = [title('Developer Profiles')];
    for (const [key, spec] of Object.entries(PROFILES)) {
      lines.push(`  ${paint(key.padEnd(10, ' '), '32;1')} ${spec.description}`);
    }
    lines.push('\nUsage: lmn profile <name> [-y]');
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  const prof = PROFILES[raw];
  if (!prof) return { stdout: '', stderr: errLine(`Unknown profile: '${raw}'. Available: ${Object.keys(PROFILES).join(', ')}`), exitCode: 2 };

  const registry = loadPackageSpecs();
  const lines = [title(`Profile: ${prof.title}`), 'Required:'];
  const missing: string[] = [];
  for (const key of prof.tools) {
    const spec = resolvePkgSpec(key, registry);
    if (!spec) continue;
    const st = await inspectPackageStatus(spec);
    if (st.installed) lines.push(`  ${paint('✓', '32;1')} ${spec.display_name.padEnd(16, ' ')} ${st.version || 'Installed'}`);
    else {
      lines.push(`  ${paint('✗', '31')} ${spec.display_name.padEnd(16, ' ')} (missing)`);
      missing.push(spec.name);
    }
  }
  if (missing.length === 0) {
    lines.push('', ok(`All tools for profile '${raw}' are installed.`));
    return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
  }
  lines.push(`\nMissing (${missing.length}): ${missing.join(', ')}`);
  if (!autoYes) {
    return {
      stdout: lines.join('\n'),
      stderr: '',
      exitCode: 0,
      meta: { promptType: 'profile-install-confirm', promptLabel: 'Install missing profile tools now? [y/N]: ', options: ['Yes', 'No'] },
    };
  }
  let okCount = 0;
  for (const pkgName of missing) {
    const r = await cmdInstall([pkgName, '-y'], cols);
    if (r.stdout) lines.push(r.stdout);
    if (r.exitCode === 0) okCount += 1;
  }
  recordHistoryEvent('profile_apply', `${raw} (+${okCount} tool(s))`);
  lines.push(ok(`Profile '${raw}' setup finished (${okCount}/${missing.length} installed).`));
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

async function cmdExport(args: string[]): Promise<{ stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] }> {
  fs.mkdirSync(BACKUPS_DIR, { recursive: true });
  const pad = (n: number) => String(n).padStart(2, '0');
  const now = new Date();
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}_${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  const rawOut = args.find((a) => !a.startsWith('-'));
  let dest = path.join(BACKUPS_DIR, `lmn_env_${stamp}.zip`);
  if (rawOut) {
    const resolved = expandPath(rawOut);
    if (!isWithinAllowedRoots(resolved)) return { stdout: '', stderr: errLine('Export target must be inside ~ or workspace.'), exitCode: 2 };
    dest = fs.existsSync(resolved) && fs.statSync(resolved).isDirectory() ? path.join(resolved, `lmn_env_${stamp}.zip`) : resolved;
  }
  fs.mkdirSync(path.dirname(dest), { recursive: true });

  const registry = loadPackageSpecs();
  const specs = Object.values(registry);
  const statuses = await Promise.all(specs.map((s) => inspectPackageStatus(s)));
  const installedTools: Record<string, string> = {};
  specs.forEach((s, idx) => {
    if (statuses[idx].installed) installedTools[s.name] = statuses[idx].version || 'installed';
  });

  const manifest = {
    lmn_version: VERSION,
    repo: `${UPDATE_REPO}@${UPDATE_BRANCH}`,
    exported_at: now.toISOString(),
    platform: isTermuxEnv() ? 'termux' : os.platform(),
    installed_tools: installedTools,
    config: loadConfig(),
  };

  const entries: Array<{ name: string; data: Buffer }> = [{ name: 'environment.json', data: Buffer.from(JSON.stringify(manifest, null, 2) + '\n', 'utf-8') }];
  if (fs.existsSync(CONFIG_FILE)) entries.push({ name: 'config/config.json', data: fs.readFileSync(CONFIG_FILE) });
  for (const [sub, folder, ext] of [
    ['workspaces', WORKSPACES_DIR, '.json'],
    ['templates', path.join(process.cwd(), 'templates'), '.json'],
    ['plugins', path.join(DATA_DIR, 'plugins'), '.py'],
  ] as const) {
    if (!fs.existsSync(folder)) continue;
    for (const f of fs.readdirSync(folder).sort()) {
      if (f.endsWith(ext)) entries.push({ name: `${sub}/${f}`, data: fs.readFileSync(path.join(folder, f)) });
    }
  }
  const zipBuf = buildZipBuffer(entries);
  fs.writeFileSync(dest, zipBuf);
  recordHistoryEvent('env_export', `${path.basename(dest)} (${Object.keys(installedTools).length} tools)`, { type: 'remove_file', path: dest });
  const lines = [
    title('Lmn Environment Export'),
    ok(`Exported environment snapshot: ${formatDisplayPath(dest)}`),
    `Tools recorded : ${Object.keys(installedTools).length}`,
    `Archive size   : ${humanBytes(zipBuf.length)} (${entries.length} entries)`,
  ];
  const backupFile = path.dirname(dest) === path.resolve(BACKUPS_DIR) ? path.basename(dest) : undefined;
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0, meta: backupFile ? { backupFile } : undefined };
}

function readZipEntries(buf: Buffer): Array<{ name: string; data: Buffer }> {
  const out: Array<{ name: string; data: Buffer }> = [];
  let offset = 0;
  while (offset + 30 <= buf.length && buf.readUInt32LE(offset) === 0x04034b50) {
    const flags = buf.readUInt16LE(offset + 6);
    const method = buf.readUInt16LE(offset + 8);
    let compSize = buf.readUInt32LE(offset + 18);
    const nameLen = buf.readUInt16LE(offset + 26);
    const extraLen = buf.readUInt16LE(offset + 28);
    const name = buf.subarray(offset + 30, offset + 30 + nameLen).toString('utf-8');
    const dataStart = offset + 30 + nameLen + extraLen;
    if ((flags & 0x08) !== 0 && compSize === 0) break;
    const rawSlice = buf.subarray(dataStart, dataStart + compSize);
    const data = method === 0 ? rawSlice : method === 8 ? zlib.inflateRawSync(rawSlice) : Buffer.alloc(0);
    if (!name.endsWith('/')) out.push({ name, data });
    offset = dataStart + compSize;
  }
  return out;
}

async function cmdImport(
  args: string[],
  cols = 80,
): Promise<{ stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] }> {
  const autoYes = args.includes('-y') || args.includes('--yes');
  const rawSrc = args.find((a) => !a.startsWith('-'));
  if (!rawSrc) return { stdout: '', stderr: errLine('Usage: lmn import <archive.zip>'), exitCode: 2 };
  let archive = expandPath(rawSrc);
  if (!fs.existsSync(archive) && fs.existsSync(path.join(BACKUPS_DIR, rawSrc))) archive = path.join(BACKUPS_DIR, rawSrc);
  if (!isWithinAllowedRoots(archive) || !fs.existsSync(archive) || !fs.statSync(archive).isFile()) {
    return { stdout: '', stderr: errLine(`Export archive not found: ${rawSrc}`), exitCode: 2 };
  }
  let entries: Array<{ name: string; data: Buffer }>;
  try {
    entries = readZipEntries(fs.readFileSync(archive));
  } catch (e: unknown) {
    return { stdout: '', stderr: errLine(`Invalid export archive: ${e instanceof Error ? e.message : String(e)}`), exitCode: 1 };
  }
  const envEntry = entries.find((e) => e.name === 'environment.json');
  const envData = envEntry ? (JSON.parse(envEntry.data.toString('utf-8')) as { lmn_version?: string; installed_tools?: Record<string, string> }) : {};
  const registry = loadPackageSpecs();
  const missingTools: string[] = [];
  for (const t of Object.keys(envData.installed_tools ?? {})) {
    const spec = resolvePkgSpec(t, registry);
    if (spec && !(await inspectPackageStatus(spec)).installed) missingTools.push(spec.name);
  }
  const lines = [
    title('Lmn Environment Import'),
    `Archive        : ${formatDisplayPath(archive)}`,
    `Snapshot Lmn   : ${envData.lmn_version ?? 'unknown'}`,
    `Entries        : ${entries.length}`,
    `Missing tools  : ${missingTools.length} (${missingTools.length ? missingTools.join(', ') : 'none'})`,
  ];
  if (!autoYes) {
    return {
      stdout: lines.join('\n'),
      stderr: '',
      exitCode: 0,
      meta: { promptType: 'import-confirm', promptLabel: 'Restore settings & install missing tools? [y/N]: ', options: ['Yes', 'No'] },
    };
  }
  let restored = 0;
  for (const item of entries) {
    const parts = item.name.split('/').filter(Boolean);
    if (parts.length < 2 || parts.includes('..')) continue;
    const [head, fileName] = [parts[0], parts[parts.length - 1]];
    let dest: string | null = null;
    if (head === 'config' && fileName === 'config.json') dest = CONFIG_FILE;
    else if (head === 'workspaces' || head === 'templates' || head === 'plugins') dest = path.join(DATA_DIR, head, fileName);
    if (!dest) continue;
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    fs.writeFileSync(dest, item.data);
    restored += 1;
  }
  lines.push(ok(`Imported ${restored} file(s) from ${path.basename(archive)}.`));
  for (const pkg of missingTools) {
    const inst = await cmdInstall([pkg, '-y'], cols);
    if (inst.stdout) lines.push(inst.stdout);
  }
  recordHistoryEvent('env_import', `${path.basename(archive)} (${restored} files)`);
  return { stdout: lines.join('\n'), stderr: '', exitCode: 0 };
}

export async function runLmnCommand(rawInput: string, columns = 80): Promise<CommandResult> {
  const started = Date.now();
  ensureSandboxSeeded();

  const trimmed = rawInput.trim();
  const tokens = tokenizeCommand(trimmed);
  if (tokens[0] === 'lmn') tokens.shift();

  const cmd = tokens[0]?.toLowerCase() ?? '';
  const args = tokens.slice(1);

  if (cmd === 'clear' || cmd === 'cls') {
    return { stdout: '', stderr: '', exitCode: 0, command: trimmed, durationMs: Date.now() - started, meta: { clearScreen: true } };
  }

  if (!cmd || cmd === 'help' || cmd === '-h' || cmd === '--help') {
    const res = showHelp(args[0], columns);
    return { ...res, command: trimmed || 'lmn help', durationMs: Date.now() - started };
  }

  let res: { stdout: string; stderr: string; exitCode: number; meta?: CommandResult['meta'] };

  // Group routing
  if (cmd === 'core') {
    const sub = args[0]?.toLowerCase();
    const rest = args.slice(1);
    if (!sub) res = showHelp('core', columns);
    else if (sub === 'help') res = showHelp(rest[0], columns);
    else if (sub === 'version') res = cmdVersion();
    else if (sub === 'status') res = await cmdStatus(rest);
    else if (sub === 'update') res = await cmdUpdate(rest);
    else if (sub === 'doctor') res = await cmdDoctor(columns);
    else if (sub === 'config') res = cmdConfig(rest);
    else if (sub === 'self-test') res = await cmdSelfTest();
    else res = showHelp('core', columns);
  } else if (cmd === 'project') {
    const sub = args[0]?.toLowerCase();
    const rest = args.slice(1);
    if (!sub) res = showHelp('project', columns);
    else if (sub === 'new') res = cmdNewStart(rest);
    else if (sub === 'doctor') res = await cmdProjectDoctor(rest);
    else if (sub === 'template') res = cmdTemplateList();
    else if (sub === 'open') res = cmdProjectOpen(rest);
    else if (sub === 'list') res = cmdProjects(rest);
    else if (sub === 'rename') res = cmdProjectRename(rest);
    else if (sub === 'delete') res = cmdProjectDelete(rest);
    else if (sub === 'search') res = cmdProjectSearch(rest);
    else res = showHelp('project', columns);
  } else if (cmd === 'all') {
    const allArgs = args[0]?.toLowerCase() === 'update' ? args.slice(1) : args;
    res = await cmdAllUpdate(allArgs);
  } else if (cmd === 'workspace') {
    res = await cmdWorkspace(args);
  } else if (cmd === 'profile') {
    res = await cmdProfile(args, columns);
  } else if (cmd === 'upgrade') {
    res = await cmdUpgrade(args);
  } else if (cmd === 'export') {
    res = await cmdExport(args);
  } else if (cmd === 'import') {
    res = await cmdImport(args, columns);
  } else if (cmd === 'analyze') {
    res = await cmdAnalyze(args);
  } else if (cmd === 'detect') {
    res = await cmdDetect(args);
  } else if (cmd === 'deploy') {
    res = await cmdDeploy(args);
  } else if (cmd === 'template') {
    res = cmdTemplateList();
  } else if (cmd === 'find') {
    res = cmdFind(args);
  } else if (cmd === 'history') {
    res = cmdHistory(args);
  } else if (cmd === 'plugin') {
    res = await cmdPlugin(args);
  } else if (cmd === 'mcp') {
    res = await cmdMcp(args);
  } else if (cmd === 'bridge') {
    if (args[0]?.toLowerCase() === 'help') res = showHelp('bridge', columns);
    else res = await runPythonLmn(['bridge', ...args], 15_000);
  } else if (cmd === 'sandbox') {
    res = await cmdSandbox(args);
  } else if (cmd === 'security') {
    res = cmdSecurity(args);
  } else if (cmd === 'github') {
    res = await cmdGithub(args[0]?.toLowerCase() ?? '', args.slice(1));
  } else if (cmd === 'android') {
    res = await cmdAndroid(args[0]?.toLowerCase() ?? '', args.slice(1));
  } else if (cmd === 'flutter') {
    if (args.length === 0) res = showHelp('flutter', columns);
    else res = await cmdFlutter(args[0]?.toLowerCase() ?? '', args.slice(1));
  } else if (cmd === 'web') {
    if (args.length === 0) res = showHelp('web', columns);
    else res = cmdWeb(args[0]?.toLowerCase() ?? '');
  } else if (cmd === 'development' || cmd === 'dev') {
    res = showHelp('development', columns);
  } else if (cmd === 'ai') {
    res = await cmdAi(args[0]?.toLowerCase() ?? '', args.slice(1));
  } else if (cmd === 'pkg' || cmd === 'package') {
    res = await cmdPackage(args[0]?.toLowerCase() ?? '', args.slice(1));
  } else if (cmd === 'system') {
    const sub = args[0]?.toLowerCase();
    const rest = args.slice(1);
    if (!sub) res = showHelp('system', columns);
    else if (sub === 'info') res = cmdInfo();
    else if (sub === 'cpu') res = cmdCpu();
    else if (sub === 'ram' || sub === 'memory') res = cmdMemory();
    else if (sub === 'storage') res = cmdStorage(rest);
    else if (sub === 'battery') res = await cmdBattery();
    else if (sub === 'network') res = await cmdNetwork();
    else res = showHelp('system', columns);
  } else {
    // Top-level commands & full v1.x compatibility
    switch (cmd) {
      case 'version':
        res = cmdVersion();
        break;
      case 'status':
        res = await cmdStatus(args);
        break;
      case 'update':
        res = await cmdUpdate(args);
        break;
      case 'doctor':
        res = await cmdDoctor(columns);
        break;
      case 'config':
        res = cmdConfig(args);
        break;
      case 'self-test':
        res = await cmdSelfTest();
        break;
      case 'new':
        res = cmdNewStart(args);
        break;
      case 'open':
        res = cmdProjectOpen(args);
        break;
      case 'rename':
        res = cmdProjectRename(args);
        break;
      case 'delete':
        res = cmdProjectDelete(args);
        break;
      case 'search':
        res = cmdProjectSearch(args);
        break;
      case 'projects':
        res = cmdProjects(args);
        break;
      case 'create':
        res = cmdCreateLegacy(args);
        break;
      case 'clone':
      case 'pull':
      case 'push':
      case 'sync':
      case 'release':
        res = await cmdGithub(cmd, args);
        break;
      case 'build':
      case 'apk':
      case 'sign':
      case 'gradle':
      case 'adb':
        res = await cmdAndroid(cmd, args);
        break;
      case 'fix':
        res = await cmdFixSmart(args, columns);
        break;
      case 'ask':
      case 'explain':
      case 'review':
      case 'commit':
        res = await cmdAi(cmd, args);
        break;
      case 'install':
        res = await cmdInstall(args, columns);
        break;
      case 'installed':
        res = await cmdInstalled(columns);
        break;
      case 'remove':
      case 'uninstall':
        res = await cmdRemove(args);
        break;
      case 'info':
        res = cmdInfo();
        break;
      case 'cpu':
        res = cmdCpu();
        break;
      case 'ram':
      case 'memory':
        res = cmdMemory();
        break;
      case 'storage':
        res = cmdStorage(args);
        break;
      case 'battery':
        res = await cmdBattery();
        break;
      case 'network':
        res = await cmdNetwork();
        break;
      case 'clean':
        res = cmdClean(args);
        break;
      case 'git':
        res = await cmdGit(args);
        break;
      case 'backup':
        res = cmdBackup(args);
        break;
      case 'notes':
        res = cmdNotes(args);
        break;
      case 'timer':
        res = cmdTimer(args);
        break;
      case 'random':
        res = cmdRandom(args);
        break;
      case 'size':
        res = cmdSize(args);
        break;
      case 'tree':
        res = cmdTree(args);
        break;
      case 'hash':
        res = cmdHash(args);
        break;
      case 'date':
        res = cmdDate(args);
        break;
      default:
        res = { stdout: '', stderr: errLine(`Unknown command: '${cmd}'. Run 'lmn help' to see grouped commands.`), exitCode: 2 };
    }
  }

  return { ...res, command: trimmed, durationMs: Date.now() - started };
}

export function getBackupFilePath(filename: string): string | null {
  const safeName = path.basename(filename);
  if (!safeName || safeName !== filename || !safeName.endsWith('.zip')) return null;
  const full = path.join(BACKUPS_DIR, safeName);
  return fs.existsSync(full) ? full : null;
}

export interface CommandCatalogItem {
  name: string;
  category: 'Core' | 'Project' | 'Install' | 'GitHub' | 'Development' | 'AI' | 'System' | 'Utilities';
  usage: string;
  summary: string;
  defaultCommand: string;
}

export const COMMAND_CATALOG: CommandCatalogItem[] = [
  { name: 'help', category: 'Core', usage: 'lmn help [section]', summary: 'Grouped command reference', defaultCommand: 'lmn help' },
  { name: 'version', category: 'Core', usage: 'lmn version', summary: `Show Lmn Tool v${VERSION}`, defaultCommand: 'lmn version' },
  { name: 'status', category: 'Core', usage: 'lmn status', summary: 'Environment summary dashboard', defaultCommand: 'lmn status' },
  { name: 'upgrade check', category: 'Core', usage: 'lmn upgrade check', summary: 'Check Lmn & tool updates safely', defaultCommand: 'lmn upgrade check' },
  { name: 'update', category: 'Core', usage: 'lmn update --check', summary: 'Check GitHub update manifest', defaultCommand: 'lmn update --check' },
  { name: 'all update', category: 'Core', usage: 'lmn all update', summary: 'Check Lmn + installed dev tools', defaultCommand: 'lmn all update' },
  { name: 'doctor', category: 'Core', usage: 'lmn doctor', summary: 'Check tools, storage & permissions', defaultCommand: 'lmn doctor' },
  { name: 'export', category: 'Core', usage: 'lmn export', summary: 'Export environment & tools to ZIP', defaultCommand: 'lmn export' },
  { name: 'history', category: 'Core', usage: 'lmn history', summary: 'View action history & undo', defaultCommand: 'lmn history' },
  { name: 'config', category: 'Core', usage: 'lmn config show', summary: 'View/set tool configuration', defaultCommand: 'lmn config show' },
  { name: 'self-test', category: 'Core', usage: 'lmn self-test', summary: 'Run built-in verification tests', defaultCommand: 'lmn self-test' },
  { name: 'sandbox python', category: 'Development', usage: 'lmn sandbox python -c CODE', summary: 'Run isolated Python sandbox', defaultCommand: 'lmn sandbox python -c "print(6 * 7)"' },
  { name: 'sandbox node', category: 'Development', usage: 'lmn sandbox node -c CODE', summary: 'Run isolated Node.js sandbox', defaultCommand: 'lmn sandbox node -c "console.log(6 * 7)"' },
  { name: 'mcp tools', category: 'AI', usage: 'lmn mcp tools', summary: 'List exposed MCP Server tools', defaultCommand: 'lmn mcp tools' },
  { name: 'mcp status', category: 'AI', usage: 'lmn mcp status', summary: 'Inspect MCP Server mode, TLS & status', defaultCommand: 'lmn mcp status' },
  { name: 'mcp token', category: 'AI', usage: 'lmn mcp token list', summary: 'Manage remote MCP Bearer tokens', defaultCommand: 'lmn mcp token list' },
  { name: 'mcp bundle', category: 'AI', usage: 'lmn mcp bundle [out.zip]', summary: 'Export ChatGPT Plugin & MCP ZIP', defaultCommand: 'lmn mcp bundle' },

  { name: 'new', category: 'Project', usage: 'lmn new [name...]', summary: 'Interactive smart project wizard', defaultCommand: 'lmn new MyApp' },
  { name: 'analyze', category: 'Project', usage: 'lmn analyze [path]', summary: 'Detect project stack & gaps', defaultCommand: 'lmn analyze .' },
  { name: 'detect', category: 'Project', usage: 'lmn detect [path]', summary: 'Detect stack & missing tools', defaultCommand: 'lmn detect .' },
  { name: 'fix', category: 'Project', usage: 'lmn fix [path]', summary: 'Smart auto-fix project issues', defaultCommand: 'lmn fix .' },
  { name: 'deploy', category: 'Project', usage: 'lmn deploy [path]', summary: 'Build or package release artifact', defaultCommand: 'lmn deploy .' },
  { name: 'template list', category: 'Project', usage: 'lmn template list', summary: 'List reusable project templates', defaultCommand: 'lmn template list' },
  { name: 'project doctor', category: 'Project', usage: 'lmn project doctor', summary: 'Check project SDKs, Git & files', defaultCommand: 'lmn project doctor .' },
  { name: 'workspace', category: 'Project', usage: 'lmn workspace list', summary: 'List & check dev workspaces', defaultCommand: 'lmn workspace list' },
  { name: 'profile', category: 'Project', usage: 'lmn profile list', summary: 'Inspect or apply dev profiles', defaultCommand: 'lmn profile list' },
  { name: 'list', category: 'Project', usage: 'lmn project list', summary: 'List projects in ~/Projects', defaultCommand: 'lmn project list' },
  { name: 'open', category: 'Project', usage: 'lmn project open <name>', summary: 'Inspect project directory', defaultCommand: 'lmn project open MyApp' },

  { name: 'install --help', category: 'Install', usage: 'lmn install --help', summary: 'List all 19 managed tools & SDKs', defaultCommand: 'lmn install --help' },
  { name: 'install info', category: 'Install', usage: 'lmn install info <pkg>', summary: 'Inspect size, requirements & status', defaultCommand: 'lmn install info flutter' },
  { name: 'installed', category: 'Install', usage: 'lmn installed', summary: 'Check installed dev environment', defaultCommand: 'lmn installed' },
  { name: 'install flutter', category: 'Install', usage: 'lmn install <pkg>', summary: 'Check, install, or update a tool', defaultCommand: 'lmn install flutter' },
  { name: 'remove', category: 'Install', usage: 'lmn remove <pkg>', summary: 'Remove a tool with confirmation', defaultCommand: 'lmn remove flutter' },

  { name: 'status', category: 'GitHub', usage: 'lmn github status', summary: 'Concise git status & remotes', defaultCommand: 'lmn github status' },
  { name: 'clone', category: 'GitHub', usage: 'lmn github clone <repo>', summary: 'Clone repo or owner/repo', defaultCommand: 'lmn github clone OPMOPII/Lmn-tool' },
  { name: 'sync', category: 'GitHub', usage: 'lmn github sync', summary: 'Fetch & pull --rebase', defaultCommand: 'lmn github sync' },

  { name: 'android apk', category: 'Development', usage: 'lmn android apk', summary: 'Scan built .apk files', defaultCommand: 'lmn android apk' },
  { name: 'android build', category: 'Development', usage: 'lmn android build', summary: 'Run Gradle assembleDebug', defaultCommand: 'lmn android build' },
  { name: 'bridge status', category: 'Development', usage: 'lmn bridge status', summary: 'Check connected Android ADB bridge', defaultCommand: 'lmn bridge status' },
  { name: 'flutter doctor', category: 'Development', usage: 'lmn flutter doctor', summary: 'Check Flutter SDK status', defaultCommand: 'lmn flutter doctor' },
  { name: 'web serve', category: 'Development', usage: 'lmn web serve', summary: 'Preview static/dist website', defaultCommand: 'lmn web serve' },
  { name: 'plugin list', category: 'Development', usage: 'lmn plugin list', summary: 'List installed Lmn plugins', defaultCommand: 'lmn plugin list' },
  { name: 'security scan', category: 'Development', usage: 'lmn security scan .', summary: 'Scan for leaked keys & risks', defaultCommand: 'lmn security scan .' },

  { name: 'ask', category: 'AI', usage: 'lmn ai ask <prompt>', summary: 'Ask Gemini engineering assistant', defaultCommand: 'lmn ai ask "Explain Termux PATH setup"' },
  { name: 'explain', category: 'AI', usage: 'lmn ai explain <file>', summary: 'Explain a file or snippet', defaultCommand: 'lmn ai explain version.json' },
  { name: 'review', category: 'AI', usage: 'lmn ai review <file>', summary: 'Code review for bugs & security', defaultCommand: 'lmn ai review lmn_tool/installer.py' },
  { name: 'fix', category: 'AI', usage: 'lmn ai fix <error>', summary: 'Diagnose and fix an issue', defaultCommand: 'lmn ai fix "permission denied ./lmn"' },
  { name: 'commit', category: 'AI', usage: 'lmn ai commit', summary: 'Generate commit msg from diff', defaultCommand: 'lmn ai commit' },

  { name: 'info', category: 'System', usage: 'lmn info', summary: 'Platform, runtime & Termux info', defaultCommand: 'lmn info' },
  { name: 'cpu', category: 'System', usage: 'lmn cpu', summary: 'CPU architecture & cores', defaultCommand: 'lmn cpu' },
  { name: 'ram', category: 'System', usage: 'lmn ram', summary: 'Memory usage', defaultCommand: 'lmn ram' },
  { name: 'storage', category: 'System', usage: 'lmn storage ~', summary: 'Disk usage', defaultCommand: 'lmn storage ~' },
  { name: 'battery', category: 'System', usage: 'lmn battery', summary: 'Battery level & status', defaultCommand: 'lmn battery' },
  { name: 'network', category: 'System', usage: 'lmn network', summary: 'IP & GitHub HTTPS status', defaultCommand: 'lmn network' },

  { name: 'find', category: 'Utilities', usage: 'lmn find <name>', summary: 'Find projects, APKs, files & tools', defaultCommand: 'lmn find flutter' },
  { name: 'tree', category: 'Utilities', usage: 'lmn tree .', summary: 'Directory tree', defaultCommand: 'lmn tree .' },
  { name: 'size', category: 'Utilities', usage: 'lmn size .', summary: 'File/folder size', defaultCommand: 'lmn size .' },
  { name: 'hash', category: 'Utilities', usage: 'lmn hash <file>', summary: 'Compute SHA-256 hash', defaultCommand: 'lmn hash version.json' },
  { name: 'notes', category: 'Utilities', usage: 'lmn notes list', summary: 'Manage quick notes', defaultCommand: 'lmn notes list' },
  { name: 'backup auto', category: 'Utilities', usage: 'lmn backup auto', summary: 'Auto backup ~/Projects & config', defaultCommand: 'lmn backup auto' },
  { name: 'clean smart', category: 'Utilities', usage: 'lmn clean smart', summary: 'Smart cache & artifact cleanup', defaultCommand: 'lmn clean smart' },
  { name: 'timer', category: 'Utilities', usage: 'lmn timer 10', summary: 'Live countdown timer', defaultCommand: 'lmn timer 10' },
  { name: 'random', category: 'Utilities', usage: 'lmn random 1 100', summary: 'Random integer', defaultCommand: 'lmn random 1 100' },
  { name: 'date', category: 'Utilities', usage: 'lmn date', summary: 'Local or UTC date/time', defaultCommand: 'lmn date' },
];
