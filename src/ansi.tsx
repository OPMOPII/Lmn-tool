import React from 'react';

const ANSI_PATTERN = /\x1b\[([0-9;]*)m/g;

function codeToClassName(code: string): string {
  switch (code) {
    case '31':
      return 'text-rose-400';
    case '31;1':
      return 'text-rose-400 font-bold';
    case '32':
      return 'text-emerald-400';
    case '32;1':
      return 'text-emerald-400 font-bold';
    case '33':
      return 'text-amber-400';
    case '33;1':
      return 'text-amber-400 font-bold';
    case '35':
      return 'text-fuchsia-400';
    case '35;1':
      return 'text-fuchsia-400 font-bold';
    case '36':
      return 'text-cyan-400';
    case '36;1':
      return 'text-cyan-300 font-bold';
    default:
      return '';
  }
}

export function renderAnsiText(text: string): React.ReactNode {
  if (!text) return null;

  const nodes: React.ReactNode[] = [];
  let lastIndex = 0;
  let currentClass = '';
  let key = 0;

  ANSI_PATTERN.lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = ANSI_PATTERN.exec(text)) !== null) {
    if (match.index > lastIndex) {
      const segment = text.slice(lastIndex, match.index);
      nodes.push(
        currentClass ? (
          <span key={key++} className={currentClass}>
            {segment}
          </span>
        ) : (
          <React.Fragment key={key++}>{segment}</React.Fragment>
        ),
      );
    }
    const code = match[1];
    currentClass = code === '0' || code === '' ? '' : codeToClassName(code);
    lastIndex = ANSI_PATTERN.lastIndex;
  }

  if (lastIndex < text.length) {
    const tail = text.slice(lastIndex);
    nodes.push(
      currentClass ? (
        <span key={key++} className={currentClass}>
          {tail}
        </span>
      ) : (
        <React.Fragment key={key++}>{tail}</React.Fragment>
      ),
    );
  }

  return nodes;
}
