import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  Box,
  ChevronRight,
  Cpu,
  Download,
  FolderKanban,
  GitBranch,
  Menu,
  Pencil,
  Play,
  RotateCcw,
  ShieldCheck,
  Smartphone,
  Sparkles,
  Terminal as TerminalIcon,
  Trash2,
  Wrench,
  X,
} from 'lucide-react';
import { renderAnsiText } from './ansi';

type CategoryName =
  | 'Core'
  | 'Project'
  | 'Install'
  | 'GitHub'
  | 'Development'
  | 'AI'
  | 'System'
  | 'Utilities';

interface CommandCatalogItem {
  name: string;
  category: CategoryName;
  usage: string;
  summary: string;
  defaultCommand: string;
}

interface WizardState {
  step: string;
  name?: string;
  projectType?: string;
  language?: string;
  packageName?: string;
  withReadme?: boolean;
  withGit?: boolean;
  withSrc?: boolean;
  runnable?: boolean;
}

interface CommandMeta {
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
}

interface TerminalEntry {
  id: number;
  command: string;
  stdout: string;
  stderr: string;
  exitCode: number;
  durationMs: number;
  meta?: CommandMeta;
  timerRemaining?: number;
  timerDone?: boolean;
  timerCancelled?: boolean;
}

const CATEGORIES: CategoryName[] = [
  'Core',
  'Project',
  'Install',
  'GitHub',
  'Development',
  'AI',
  'System',
  'Utilities',
];

function categoryIcon(category: CategoryName) {
  switch (category) {
    case 'Core':
      return ShieldCheck;
    case 'Project':
      return FolderKanban;
    case 'Install':
      return Box;
    case 'GitHub':
      return GitBranch;
    case 'Development':
      return Smartphone;
    case 'AI':
      return Sparkles;
    case 'System':
      return Cpu;
    case 'Utilities':
      return Wrench;
  }
}

function formatTimer(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${String(mins).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

export function App() {
  const [entries, setEntries] = useState<TerminalEntry[]>([]);
  const [commands, setCommands] = useState<CommandCatalogItem[]>([]);
  const [version, setVersion] = useState('2.4.0');
  const [input, setInput] = useState('');
  const [history, setHistory] = useState<string[]>([]);
  const [historyIndex, setHistoryIndex] = useState<number>(-1);
  const [running, setRunning] = useState(false);
  const [downloadingZip, setDownloadingZip] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [pendingPrompt, setPendingPrompt] = useState<{
    type: NonNullable<CommandMeta['promptType']>;
    label: string;
    baseCommand: string;
    options?: string[];
    defaultValue?: string;
    pkgName?: string;
    wizard?: WizardState;
  } | null>(null);

  const nextIdRef = useRef(1);
  const inputRef = useRef<HTMLInputElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const timerIntervalRef = useRef<number | null>(null);
  const activeTimerIdRef = useRef<number | null>(null);

  const scrollToBottom = useCallback(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, []);

  useEffect(() => {
    scrollToBottom();
  }, [entries, pendingPrompt, scrollToBottom]);

  useEffect(() => {
    return () => {
      if (timerIntervalRef.current !== null) {
        window.clearInterval(timerIntervalRef.current);
      }
    };
  }, []);

  const stopActiveTimer = useCallback((cancelled = false) => {
    if (timerIntervalRef.current !== null) {
      window.clearInterval(timerIntervalRef.current);
      timerIntervalRef.current = null;
    }
    const timerId = activeTimerIdRef.current;
    if (timerId !== null) {
      setEntries((prev) =>
        prev.map((item) =>
          item.id === timerId
            ? { ...item, timerDone: !cancelled, timerCancelled: cancelled }
            : item,
        ),
      );
      activeTimerIdRef.current = null;
    }
  }, []);

  const startLiveTimer = useCallback(
    (entryId: number, totalSeconds: number) => {
      stopActiveTimer(true);
      activeTimerIdRef.current = entryId;
      let remaining = totalSeconds;

      timerIntervalRef.current = window.setInterval(() => {
        remaining -= 1;
        if (remaining <= 0) {
          if (timerIntervalRef.current !== null) {
            window.clearInterval(timerIntervalRef.current);
            timerIntervalRef.current = null;
          }
          activeTimerIdRef.current = null;
          setEntries((prev) =>
            prev.map((item) =>
              item.id === entryId ? { ...item, timerRemaining: 0, timerDone: true } : item,
            ),
          );
          return;
        }
        setEntries((prev) =>
          prev.map((item) =>
            item.id === entryId ? { ...item, timerRemaining: remaining } : item,
          ),
        );
      }, 1000);
    },
    [stopActiveTimer],
  );

  const triggerBlobDownload = useCallback((bytes: Uint8Array, filename: string, mime = 'application/zip') => {
    const copy = new Uint8Array(bytes.byteLength);
    copy.set(bytes);
    const blob = new Blob([copy], { type: mime });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    link.rel = 'noopener';
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }, []);

  const downloadChatGptBundle = useCallback(async () => {
    if (downloadingZip) return;
    setDownloadingZip(true);
    try {
      const res = await fetch('/api/mcp/bundle-data', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ url: window.location.origin }),
      });
      const contentType = res.headers.get('content-type') || '';
      if (!res.ok || !contentType.includes('application/json')) {
        throw new Error(`Unexpected response (${res.status} ${contentType || 'unknown'})`);
      }
      const data = (await res.json()) as { filename?: string; base64?: string; error?: string };
      if (!data.base64) {
        throw new Error(data.error || 'Missing ZIP payload from server');
      }
      const binary = window.atob(data.base64);
      const bytes = new Uint8Array(binary.length);
      for (let i = 0; i < binary.length; i += 1) {
        bytes[i] = binary.charCodeAt(i);
      }
      if (bytes.length < 4 || bytes[0] !== 0x50 || bytes[1] !== 0x4b) {
        throw new Error('Server did not return a valid ZIP archive');
      }
      triggerBlobDownload(bytes, data.filename || 'lmn-chatgpt-mcp-plugin.zip', 'application/zip');
    } catch (err: unknown) {
      const msg = err instanceof Error ? err.message : 'ZIP download failed';
      setEntries((prev) => [
        ...prev,
        {
          id: nextIdRef.current++,
          command: 'lmn mcp bundle',
          stdout: '',
          stderr: `\x1b[31;1m[ERR] \x1b[0mFailed to download ChatGPT ZIP: ${msg}`,
          exitCode: 1,
          durationMs: 0,
        },
      ]);
    } finally {
      setDownloadingZip(false);
    }
  }, [downloadingZip, triggerBlobDownload]);

  const downloadBackupZip = useCallback(
    async (backupFile: string) => {
      try {
        const res = await fetch(`/api/backups/${encodeURIComponent(backupFile)}`, {
          credentials: 'same-origin',
        });
        const buf = new Uint8Array(await res.arrayBuffer());
        if (!res.ok || buf.length < 4 || buf[0] !== 0x50 || buf[1] !== 0x4b) {
          throw new Error(`Unexpected backup response (${res.status})`);
        }
        triggerBlobDownload(buf, backupFile, 'application/zip');
      } catch (err: unknown) {
        const msg = err instanceof Error ? err.message : 'Backup download failed';
        setEntries((prev) => [
          ...prev,
          {
            id: nextIdRef.current++,
            command: `download ${backupFile}`,
            stdout: '',
            stderr: `\x1b[31;1m[ERR] \x1b[0mFailed to download backup ZIP: ${msg}`,
            exitCode: 1,
            durationMs: 0,
          },
        ]);
      }
    },
    [triggerBlobDownload],
  );

  const applyCommandResponse = useCallback(
    (
      fallbackCommand: string,
      data: {
        stdout: string;
        stderr: string;
        exitCode: number;
        command: string;
        durationMs: number;
        meta?: CommandMeta;
      },
    ) => {
      if (data.meta?.clearScreen) {
        stopActiveTimer(true);
        setEntries([]);
        setPendingPrompt(null);
        return;
      }

      const entryId = nextIdRef.current++;
      const newEntry: TerminalEntry = {
        id: entryId,
        command: data.command || fallbackCommand,
        stdout: data.stdout || '',
        stderr: data.stderr || '',
        exitCode: data.exitCode ?? 0,
        durationMs: data.durationMs ?? 0,
        meta: data.meta,
        timerRemaining: data.meta?.timerSeconds,
      };

      setEntries((prev) => [...prev, newEntry]);

      if (data.meta?.timerSeconds && data.meta.timerSeconds > 0) {
        startLiveTimer(entryId, data.meta.timerSeconds);
      }

      if (data.meta?.promptType && data.meta.promptLabel) {
        setPendingPrompt({
          type: data.meta.promptType,
          label: data.meta.promptLabel,
          baseCommand: fallbackCommand,
          options: data.meta.options,
          defaultValue: data.meta.defaultValue,
          pkgName: data.meta.pkgName,
          wizard: data.meta.wizard,
        });
      } else {
        setPendingPrompt(null);
      }
    },
    [startLiveTimer, stopActiveTimer],
  );

  const executeCommand = useCallback(
    async (rawCmd: string, recordHistory = true) => {
      const trimmed = rawCmd.trim();
      if (!trimmed) return;

      if (recordHistory) {
        setHistory((prev) => [trimmed, ...prev.filter((item) => item !== trimmed)].slice(0, 50));
      }
      setHistoryIndex(-1);
      setRunning(true);

      try {
        const availWidth =
          typeof window !== 'undefined'
            ? window.innerWidth - (window.innerWidth >= 1024 ? 336 : 32)
            : 720;
        const columns = Math.max(38, Math.min(96, Math.floor(availWidth / 8)));
        const response = await fetch('/api/run', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ command: trimmed, columns }),
        });
        const data = await response.json();
        applyCommandResponse(trimmed, data);
      } catch (err: unknown) {
        const msg = err instanceof Error ? err.message : 'Request failed';
        setEntries((prev) => [
          ...prev,
          {
            id: nextIdRef.current++,
            command: trimmed,
            stdout: '',
            stderr: `\x1b[31;1m[ERR] \x1b[0mFailed to execute command: ${msg}`,
            exitCode: 1,
            durationMs: 0,
          },
        ]);
      } finally {
        setRunning(false);
        window.setTimeout(() => inputRef.current?.focus(), 0);
      }
    },
    [applyCommandResponse],
  );

  const submitWizardAnswer = useCallback(
    async (wizard: WizardState, answer: string, label: string) => {
      setRunning(true);
      try {
        const response = await fetch('/api/wizard', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ wizard, answer }),
        });
        const data = await response.json();
        applyCommandResponse(`${label}${answer || '(default)'}`, data);
      } catch (err: unknown) {
        const msg = err instanceof Error ? err.message : 'Wizard failed';
        setPendingPrompt(null);
        setEntries((prev) => [
          ...prev,
          {
            id: nextIdRef.current++,
            command: label,
            stdout: '',
            stderr: `\x1b[31;1m[ERR] \x1b[0m${msg}`,
            exitCode: 1,
            durationMs: 0,
          },
        ]);
      } finally {
        setRunning(false);
        window.setTimeout(() => inputRef.current?.focus(), 0);
      }
    },
    [applyCommandResponse],
  );

  useEffect(() => {
    fetch('/api/commands')
      .then((res) => res.json())
      .then((data: { version?: string; commands?: CommandCatalogItem[] }) => {
        if (data.version) setVersion(data.version);
        if (Array.isArray(data.commands)) setCommands(data.commands);
      })
      .catch(() => {
        // Ignore initial fetch errors
      });

    void executeCommand('lmn help', false);
  }, [executeCommand]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (running) return;

    const currentInput = input;
    setInput('');

    if (pendingPrompt) {
      const answer = currentInput.trim();
      const prompt = pendingPrompt;

      if (prompt.type === 'wizard' && prompt.wizard) {
        await submitWizardAnswer(prompt.wizard, answer, prompt.label);
        return;
      }

      setPendingPrompt(null);

      if (prompt.type === 'clean-confirm' || prompt.type === 'clean-smart-confirm') {
        if (answer.toLowerCase() === 'y' || answer.toLowerCase() === 'yes') {
          await executeCommand(
            prompt.type === 'clean-smart-confirm' ? 'lmn clean smart -y' : 'lmn clean -y',
            false,
          );
        } else {
          setEntries((prev) => [
            ...prev,
            {
              id: nextIdRef.current++,
              command: `${prompt.label}${answer || 'n'}`,
              stdout: 'Cancelled; nothing was deleted.',
              stderr: '',
              exitCode: 0,
              durationMs: 0,
            },
          ]);
        }
        return;
      }

      if (
        prompt.type === 'all-update-confirm' ||
        prompt.type === 'history-undo-confirm' ||
        prompt.type === 'backup-restore-confirm' ||
        prompt.type === 'fix-confirm' ||
        prompt.type === 'deploy-confirm' ||
        prompt.type === 'profile-install-confirm' ||
        prompt.type === 'import-confirm'
      ) {
        const lower = answer.toLowerCase();
        if (lower === 'y' || lower === 'yes' || lower === '1') {
          const targetCmd =
            prompt.type === 'all-update-confirm'
              ? 'lmn all update -y'
              : prompt.type === 'history-undo-confirm'
                ? 'lmn history undo -y'
                : `${prompt.baseCommand} -y`;
          await executeCommand(targetCmd, false);
        } else {
          setEntries((prev) => [
            ...prev,
            {
              id: nextIdRef.current++,
              command: `${prompt.label}${answer || 'n'}`,
              stdout: 'Cancelled.',
              stderr: '',
              exitCode: 0,
              durationMs: 0,
            },
          ]);
        }
        return;
      }

      if (prompt.type === 'notes-clear-confirm') {
        if (answer.toLowerCase() === 'y' || answer.toLowerCase() === 'yes') {
          await executeCommand('lmn notes clear -y', false);
        } else {
          setEntries((prev) => [
            ...prev,
            {
              id: nextIdRef.current++,
              command: `${prompt.label}${answer || 'n'}`,
              stdout: 'Cancelled.',
              stderr: '',
              exitCode: 0,
              durationMs: 0,
            },
          ]);
        }
        return;
      }

      if (prompt.type === 'create-name') {
        if (!answer) {
          setEntries((prev) => [
            ...prev,
            { id: nextIdRef.current++, command: prompt.label, stdout: 'Cancelled.', stderr: '', exitCode: 130, durationMs: 0 },
          ]);
        } else {
          await executeCommand(`lmn create "${answer.replaceAll('"', '\\"')}"`, true);
        }
        return;
      }

      if (prompt.type === 'install-action' && prompt.pkgName) {
        const lower = answer.toLowerCase();
        if (lower === 'i' || lower === 'info' || lower === 'information' || lower === '3') {
          await executeCommand(`lmn install ${prompt.pkgName} --info`, false);
        } else if (lower === 'y' || lower === 'yes' || lower === '1') {
          await executeCommand(`lmn install ${prompt.pkgName} -y`, false);
        } else {
          setEntries((prev) => [
            ...prev,
            {
              id: nextIdRef.current++,
              command: `${prompt.label}${answer || 'n'}`,
              stdout: 'Cancelled.',
              stderr: '',
              exitCode: 0,
              durationMs: 0,
            },
          ]);
        }
        return;
      }

      if (prompt.type === 'remove-confirm' && prompt.pkgName) {
        const lower = answer.toLowerCase();
        if (lower === 'y' || lower === 'yes' || lower === '1') {
          await executeCommand(`lmn remove ${prompt.pkgName} -y`, false);
        } else {
          setEntries((prev) => [
            ...prev,
            {
              id: nextIdRef.current++,
              command: `${prompt.label}${answer || 'n'}`,
              stdout: 'Removal cancelled.',
              stderr: '',
              exitCode: 0,
              durationMs: 0,
            },
          ]);
        }
        return;
      }

      if (prompt.type === 'notes-add') {
        if (!answer) {
          setEntries((prev) => [
            ...prev,
            { id: nextIdRef.current++, command: prompt.label, stdout: '\x1b[33;1m[!]  \x1b[0mEmpty note was not saved.', stderr: '', exitCode: 0, durationMs: 0 },
          ]);
        } else {
          await executeCommand(`lmn notes add "${answer.replaceAll('"', '\\"')}"`, true);
        }
        return;
      }
    }

    await executeCommand(currentInput);
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.ctrlKey && e.key.toLowerCase() === 'l') {
      e.preventDefault();
      stopActiveTimer(true);
      setEntries([]);
      setPendingPrompt(null);
      return;
    }

    if (e.ctrlKey && e.key.toLowerCase() === 'c') {
      if (activeTimerIdRef.current !== null) {
        e.preventDefault();
        stopActiveTimer(true);
        return;
      }
      if (pendingPrompt) {
        e.preventDefault();
        setPendingPrompt(null);
        setEntries((prev) => [
          ...prev,
          { id: nextIdRef.current++, command: '^C', stdout: 'Cancelled.', stderr: '', exitCode: 130, durationMs: 0 },
        ]);
        return;
      }
    }

    if (pendingPrompt) return;

    if (e.key === 'ArrowUp') {
      if (history.length === 0) return;
      e.preventDefault();
      const nextIdx = Math.min(history.length - 1, historyIndex + 1);
      setHistoryIndex(nextIdx);
      setInput(history[nextIdx]);
    } else if (e.key === 'ArrowDown') {
      if (historyIndex <= 0) {
        e.preventDefault();
        setHistoryIndex(-1);
        setInput('');
        return;
      }
      e.preventDefault();
      const nextIdx = historyIndex - 1;
      setHistoryIndex(nextIdx);
      setInput(history[nextIdx]);
    } else if (e.key === 'Tab') {
      e.preventDefault();
      const trimmed = input.trim();
      const prefix = trimmed.startsWith('lmn ') ? trimmed.slice(4) : trimmed;
      if (!prefix || prefix.includes(' ')) return;
      const match = commands.find((c) => c.name.startsWith(prefix.toLowerCase()));
      if (match) {
        setInput(`${match.defaultCommand.split(' ').slice(0, 2).join(' ')} `);
      }
    }
  };

  const handleTerminalAreaClick = () => {
    const selection = window.getSelection();
    if (selection && selection.toString().length > 0) return;
    inputRef.current?.focus();
  };

  return (
    <div className="flex h-screen w-screen overflow-hidden bg-zinc-950 text-zinc-100">
      {sidebarOpen && (
        <div
          className="fixed inset-0 z-20 bg-black/60 lg:hidden"
          onClick={() => setSidebarOpen(false)}
        />
      )}

      {/* Command Palette Sidebar */}
      <aside
        className={`fixed inset-y-0 left-0 z-30 flex w-72 flex-col border-r border-zinc-800 bg-zinc-900/95 transition-transform duration-200 lg:static lg:translate-x-0 ${
          sidebarOpen ? 'translate-x-0' : '-translate-x-full'
        }`}
      >
        <div className="flex items-center justify-between border-b border-zinc-800 px-4 py-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-md bg-fuchsia-500/15 text-fuchsia-400 ring-1 ring-fuchsia-500/30">
              <TerminalIcon className="h-4 w-4" />
            </div>
            <div>
              <div className="text-sm font-semibold tracking-tight text-zinc-100">Lmn Tool</div>
              <div className="text-[11px] text-zinc-400">v{version} • Termux &amp; Linux</div>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setSidebarOpen(false)}
            className="rounded p-1 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200 lg:hidden"
            aria-label="Close sidebar"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-3 py-3">
          {CATEGORIES.map((category) => {
            const items = commands.filter((c) => c.category === category);
            if (items.length === 0) return null;
            const Icon = categoryIcon(category);
            return (
              <div key={category} className="mb-4">
                <div className="mb-1.5 flex items-center justify-between px-1.5">
                  <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
                    <Icon className="h-3.5 w-3.5 text-cyan-400" />
                    {category}
                  </div>
                  <button
                    type="button"
                    onClick={() => {
                      setSidebarOpen(false);
                      void executeCommand(`lmn help ${category.toLowerCase()}`, false);
                    }}
                    className="text-[10px] text-zinc-500 hover:text-cyan-300"
                    title={`Show ${category} help`}
                  >
                    help
                  </button>
                </div>
                <div className="space-y-1">
                  {items.map((item) => (
                    <div
                      key={`${category}-${item.name}`}
                      className="group flex items-center justify-between rounded-md border border-transparent bg-zinc-900/60 px-2 py-1.5 transition hover:border-zinc-700/80 hover:bg-zinc-800/80"
                    >
                      <button
                        type="button"
                        onClick={() => {
                          setSidebarOpen(false);
                          void executeCommand(item.defaultCommand);
                        }}
                        className="flex min-w-0 flex-1 flex-col text-left"
                        title={`Run: ${item.defaultCommand}`}
                      >
                        <div className="flex items-center gap-1.5">
                          <span className="font-mono text-xs font-semibold text-cyan-300">
                            {item.name}
                          </span>
                          <Play className="h-2.5 w-2.5 text-emerald-400 opacity-0 transition group-hover:opacity-100" />
                        </div>
                        <span className="truncate text-[11px] text-zinc-400">{item.summary}</span>
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setInput(item.defaultCommand);
                          setSidebarOpen(false);
                          window.setTimeout(() => inputRef.current?.focus(), 0);
                        }}
                        className="ml-1.5 rounded p-1 text-zinc-500 opacity-0 transition hover:bg-zinc-700 hover:text-zinc-200 group-hover:opacity-100"
                        title={`Edit "${item.defaultCommand}" in prompt`}
                        aria-label={`Edit ${item.name} command`}
                      >
                        <Pencil className="h-3 w-3" />
                      </button>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>

        <div className="border-t border-zinc-800 px-4 py-2.5 text-[11px] text-zinc-500">
          <div>Tab: autocomplete • ↑/↓: history</div>
          <div>Ctrl+L: clear • Ctrl+C: cancel</div>
        </div>
      </aside>

      {/* Main Terminal */}
      <main className="flex min-w-0 flex-1 flex-col bg-zinc-950">
        <header className="flex items-center justify-between gap-2 border-b border-zinc-800 bg-zinc-900/70 px-3 py-2 sm:px-4 sm:py-2.5">
          <div className="flex min-w-0 items-center gap-2">
            <button
              type="button"
              onClick={() => setSidebarOpen(true)}
              className="shrink-0 rounded-md border border-zinc-800 bg-zinc-900 p-1.5 text-zinc-300 hover:bg-zinc-800 lg:hidden"
              aria-label="Open command menu"
            >
              <Menu className="h-4 w-4" />
            </button>
            <div className="hidden items-center gap-1.5 sm:flex">
              <span className="h-2.5 w-2.5 rounded-full bg-rose-500/80" />
              <span className="h-2.5 w-2.5 rounded-full bg-amber-400/80" />
              <span className="h-2.5 w-2.5 rounded-full bg-emerald-500/80" />
            </div>
            <span className="truncate font-mono text-xs text-zinc-300 sm:ml-2">
              lmn v{version}
              <span className="hidden md:inline"> — Termux &amp; Linux Developer Toolbox</span>
            </span>
          </div>

          <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
            <button
              type="button"
              disabled={downloadingZip}
              onClick={() => void downloadChatGptBundle()}
              title="Download ChatGPT Plugins Creator & MCP ZIP bundle"
              className="inline-flex items-center gap-1 rounded-md border border-fuchsia-500/35 bg-fuchsia-500/15 px-2 py-1 text-[11px] font-medium text-fuchsia-300 transition hover:bg-fuchsia-500/25 disabled:opacity-50 sm:px-2.5 sm:text-xs"
            >
              <Download className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">{downloadingZip ? 'Preparing...' : 'ChatGPT ZIP'}</span>
              <span className="sm:hidden">{downloadingZip ? '...' : 'ZIP'}</span>
            </button>
            <button
              type="button"
              onClick={() => void executeCommand('lmn new')}
              className="inline-flex items-center gap-1 rounded-md border border-cyan-500/30 bg-cyan-500/10 px-2 py-1 text-[11px] font-medium text-cyan-300 transition hover:bg-cyan-500/20 sm:px-2.5 sm:text-xs"
            >
              + New<span className="hidden sm:inline"> Project</span>
            </button>
            <button
              type="button"
              onClick={() => void executeCommand('lmn help', false)}
              className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 sm:gap-1.5 sm:px-2.5 sm:text-xs"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Help</span>
            </button>
            <button
              type="button"
              onClick={() => {
                stopActiveTimer(true);
                setEntries([]);
                setPendingPrompt(null);
                inputRef.current?.focus();
              }}
              className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-300 transition hover:border-zinc-700 hover:bg-zinc-800 sm:gap-1.5 sm:px-2.5 sm:text-xs"
            >
              <Trash2 className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Clear</span>
            </button>
          </div>
        </header>

        <div
          onClick={handleTerminalAreaClick}
          className="flex-1 cursor-text overflow-y-auto px-3 py-3 font-mono text-xs leading-relaxed sm:px-6 sm:py-4 sm:text-[13px]"
        >
          {entries.length === 0 && (
            <div className="mb-4 text-xs text-zinc-500">
              Terminal cleared. Type <span className="text-cyan-400">lmn help</span> or pick a
              command from the sidebar.
            </div>
          )}

          <div className="space-y-4">
            {entries.map((entry) => (
              <div key={entry.id} className="space-y-1">
                <div className="flex items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-1.5 text-zinc-300">
                    <span className="font-bold text-emerald-400">$</span>
                    <span className="font-semibold text-zinc-100">{entry.command}</span>
                  </div>
                  <div className="flex items-center gap-2 text-[11px] text-zinc-500">
                    {entry.exitCode !== 0 && (
                      <span className="text-rose-400">exit {entry.exitCode}</span>
                    )}
                    <span>{entry.durationMs}ms</span>
                  </div>
                </div>

                {entry.stdout && (
                  <pre className="whitespace-pre-wrap break-words font-mono text-[13px] leading-relaxed text-zinc-200">
                    {renderAnsiText(entry.stdout)}
                  </pre>
                )}

                {entry.stderr && (
                  <pre className="whitespace-pre-wrap break-words font-mono text-[13px] leading-relaxed text-rose-300">
                    {renderAnsiText(entry.stderr)}
                  </pre>
                )}

                {entry.meta?.timerSeconds !== undefined && (
                  <div className="flex items-center gap-3 py-1">
                    {entry.timerCancelled ? (
                      <span className="text-amber-400">Timer cancelled.</span>
                    ) : entry.timerDone ? (
                      <span className="font-semibold text-emerald-400">Timer finished!</span>
                    ) : (
                      <>
                        <span className="text-cyan-300">
                          Time left: {formatTimer(entry.timerRemaining ?? entry.meta.timerSeconds)}
                        </span>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            stopActiveTimer(true);
                          }}
                          className="rounded border border-zinc-700 bg-zinc-900 px-2 py-0.5 text-[11px] text-zinc-300 hover:bg-zinc-800"
                        >
                          Cancel
                        </button>
                      </>
                    )}
                  </div>
                )}

                {entry.meta?.backupFile && (
                  <div className="pt-1">
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        void downloadBackupZip(entry.meta!.backupFile!);
                      }}
                      className="inline-flex items-center gap-1.5 rounded border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-xs font-medium text-emerald-300 transition hover:bg-emerald-500/20"
                    >
                      <Download className="h-3.5 w-3.5" />
                      Download {entry.meta.backupFile}
                    </button>
                  </div>
                )}

                {entry.meta?.downloadUrl && (
                  <div className="pt-1">
                    <button
                      type="button"
                      disabled={downloadingZip}
                      onClick={(e) => {
                        e.stopPropagation();
                        void downloadChatGptBundle();
                      }}
                      className="inline-flex items-center gap-1.5 rounded border border-fuchsia-500/35 bg-fuchsia-500/15 px-2.5 py-1 text-xs font-medium text-fuchsia-300 transition hover:bg-fuchsia-500/25 disabled:opacity-50"
                    >
                      <Download className="h-3.5 w-3.5" />
                      {downloadingZip ? 'Preparing ZIP...' : `Download ${entry.meta.downloadName || 'lmn-chatgpt-mcp-plugin.zip'}`}
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>

          {/* Clickable Interactive Option Chips */}
          {pendingPrompt?.options && pendingPrompt.options.length > 0 && (
            <div className="mt-3 flex flex-wrap gap-2">
              {pendingPrompt.options.map((opt, idx) => (
                <button
                  key={opt}
                  type="button"
                  disabled={running}
                  onClick={(e) => {
                    e.stopPropagation();
                    if (pendingPrompt.type === 'wizard' && pendingPrompt.wizard) {
                      void submitWizardAnswer(pendingPrompt.wizard, opt, pendingPrompt.label);
                    } else if (pendingPrompt.type === 'install-action' && pendingPrompt.pkgName) {
                      const pkg = pendingPrompt.pkgName;
                      setPendingPrompt(null);
                      const lower = opt.toLowerCase();
                      if (lower === 'yes') {
                        void executeCommand(`lmn install ${pkg} -y`, false);
                      } else if (lower === 'information') {
                        void executeCommand(`lmn install ${pkg} --info`, false);
                      } else {
                        setEntries((prev) => [
                          ...prev,
                          { id: nextIdRef.current++, command: opt, stdout: 'Cancelled.', stderr: '', exitCode: 0, durationMs: 0 },
                        ]);
                      }
                    } else if (pendingPrompt.type === 'remove-confirm' && pendingPrompt.pkgName) {
                      const pkg = pendingPrompt.pkgName;
                      setPendingPrompt(null);
                      if (opt.toLowerCase() === 'yes') {
                        void executeCommand(`lmn remove ${pkg} -y`, false);
                      } else {
                        setEntries((prev) => [
                          ...prev,
                          { id: nextIdRef.current++, command: opt, stdout: 'Removal cancelled.', stderr: '', exitCode: 0, durationMs: 0 },
                        ]);
                      }
                    } else if (
                      pendingPrompt.type === 'all-update-confirm' ||
                      pendingPrompt.type === 'clean-smart-confirm' ||
                      pendingPrompt.type === 'history-undo-confirm' ||
                      pendingPrompt.type === 'backup-restore-confirm' ||
                      pendingPrompt.type === 'fix-confirm' ||
                      pendingPrompt.type === 'deploy-confirm' ||
                      pendingPrompt.type === 'profile-install-confirm' ||
                      pendingPrompt.type === 'import-confirm'
                    ) {
                      const base = pendingPrompt.baseCommand;
                      const ptype = pendingPrompt.type;
                      setPendingPrompt(null);
                      if (opt.toLowerCase() === 'yes') {
                        const cmdToRun =
                          ptype === 'all-update-confirm'
                            ? 'lmn all update -y'
                            : ptype === 'clean-smart-confirm'
                              ? 'lmn clean smart -y'
                              : ptype === 'history-undo-confirm'
                                ? 'lmn history undo -y'
                                : `${base} -y`;
                        void executeCommand(cmdToRun, false);
                      } else {
                        setEntries((prev) => [
                          ...prev,
                          { id: nextIdRef.current++, command: opt, stdout: 'Cancelled.', stderr: '', exitCode: 0, durationMs: 0 },
                        ]);
                      }
                    }
                  }}
                  className="rounded-md border border-cyan-500/30 bg-cyan-500/10 px-3 py-1.5 text-xs font-medium text-cyan-200 transition hover:border-cyan-400/60 hover:bg-cyan-500/20 disabled:opacity-40"
                >
                  {idx + 1}. {opt}
                </button>
              ))}
            </div>
          )}

          <div ref={bottomRef} />
        </div>

        <form
          onSubmit={handleSubmit}
          className="flex items-center gap-2 border-t border-zinc-800 bg-zinc-900/60 px-4 py-3 font-mono text-sm sm:px-6"
        >
          <span className="flex shrink-0 items-center gap-1 text-emerald-400">
            <ChevronRight className="h-4 w-4" />
          </span>
          {pendingPrompt && (
            <span className="shrink-0 text-amber-300">{pendingPrompt.label}</span>
          )}
          <input
            ref={inputRef}
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={handleKeyDown}
            disabled={running}
            autoFocus
            spellCheck={false}
            autoComplete="off"
            placeholder={
              pendingPrompt
                ? pendingPrompt.defaultValue
                  ? `Press Enter for "${pendingPrompt.defaultValue}" or type custom...`
                  : 'Select an option above or type your answer...'
                : 'Type a command (e.g. lmn help android, lmn new my app, lmn ai ask ...)'
            }
            className="min-w-0 flex-1 bg-transparent text-zinc-100 placeholder-zinc-600 focus:outline-none disabled:opacity-50"
          />
          <button
            type="submit"
            disabled={running || (!input.trim() && !pendingPrompt)}
            className="rounded-md bg-cyan-500/15 px-3 py-1 text-xs font-semibold text-cyan-300 ring-1 ring-cyan-500/30 transition hover:bg-cyan-500/25 disabled:cursor-not-allowed disabled:opacity-40"
          >
            {running ? 'Running...' : 'Run'}
          </button>
        </form>
      </main>
    </div>
  );
}

export default App;
