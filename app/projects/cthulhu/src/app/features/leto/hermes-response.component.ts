import {CommonModule} from '@angular/common';
import {Clipboard} from '@angular/cdk/clipboard';
import {Component, Input, OnChanges, ViewEncapsulation, inject} from '@angular/core';
import {Marked, Renderer, Token, Tokens, TokensList} from 'marked';
import {applyEdits, format} from 'jsonc-parser';
import {JSON_SCHEMA, load} from 'js-yaml';
import hljs from 'highlight.js/lib/core';
import bash from 'highlight.js/lib/languages/bash';
import javascript from 'highlight.js/lib/languages/javascript';
import json from 'highlight.js/lib/languages/json';
import python from 'highlight.js/lib/languages/python';
import sql from 'highlight.js/lib/languages/sql';
import typescript from 'highlight.js/lib/languages/typescript';
import yaml from 'highlight.js/lib/languages/yaml';

for (const [name, syntax] of Object.entries({bash, javascript, json, python, sql, typescript, yaml})) {
  hljs.registerLanguage(name, syntax);
}

const markdown = new Marked({gfm: true, breaks: true});

function escapeText(value: string): string {
  return value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

interface MarkdownBlock {
  kind: 'markdown';
  html: string;
  snippets: string[];
}
interface CodeBlock {
  kind: 'code';
  language: string;
  source: string;
  html: string;
}
type Block = MarkdownBlock | CodeBlock;

function standaloneFormat(text: string, streaming: boolean): string | undefined {
  const value = text.trim();
  if (/^[{\[]/.test(value)) {
    try {
      const document = JSON.parse(value);
      if (document && typeof document === 'object') return 'json';
    } catch {
      if (streaming && /^(?:\{\s*"|\[\s*[\{"0-9])/.test(value)) return 'json';
    }
  }
  if (streaming || !/^(?:---[ \t]*\n)?[A-Za-z_][\w.-]*:\s/m.test(value)
      || (value.match(/^[A-Za-z_][\w.-]*:\s/gm)?.length || 0) < 2) return;
  if (/[\x60]{3}/.test(value)) return;
  try {
    const document = load(value, {schema: JSON_SCHEMA});
    if (document && typeof document === 'object' && !Array.isArray(document)) return 'yaml';
  } catch {}
  return;
}

function renderCode(source: string, language: string, streaming: boolean): CodeBlock {
  const normalized = language.trim().split(/\s+/)[0].toLowerCase();
  const label = /^[a-z0-9_+#.-]{1,24}$/.test(normalized) ? normalized : '代码';
  let formatted = source;
  if (!streaming && normalized === 'json') {
    try {
      JSON.parse(source);
      formatted = applyEdits(source, format(source, undefined, {insertSpaces: true, tabSize: 2}));
    } catch {}
  }
  const html = !streaming && hljs.getLanguage(normalized)
    ? hljs.highlight(formatted, {language: normalized, ignoreIllegals: true}).value
    : escapeText(formatted);
  return {kind: 'code', language: label, source, html};
}

function renderMarkdown(tokens: TokensList, streaming: boolean): MarkdownBlock {
  const snippets: string[] = [];
  const renderer = new Renderer();
  renderer.html = ({text}) => escapeText(text);
  renderer.image = ({text}) => escapeText(text);
  // Nested fences sit inside their Markdown list or quote.
  renderer.code = ({text, lang}) => {
    const block = renderCode(text, lang || '', streaming);
    const index = snippets.push(block.source) - 1;
    return '<details class="output-code"><summary>' + escapeText(block.language) +
      '</summary><a href="#hermes-snippet-' + index +
      '" class="copy-snippet">复制代码</a><pre><code>' + block.html + '</code></pre></details>';
  };
  return {kind: 'markdown', html: markdown.parser(tokens, {renderer}), snippets};
}


function renderResponse(text: string, streaming: boolean, forced: string): Block[] {
  const language = forced || standaloneFormat(text, streaming);
  if (language) return [renderCode(text, language, streaming)];
  const tokens = markdown.lexer(text);
  const substantial = tokens.filter(token => token.type !== 'space');
  if (substantial.length === 1 && substantial[0].type === 'code') {
    const fenced = substantial[0] as Tokens.Code;
    if (/^(?:md|markdown)$/i.test(fenced.lang?.trim() || '')) {
      return [renderMarkdown(markdown.lexer(fenced.text), streaming)];
    }
  }
  const blocks: Block[] = [];
  let pending: Token[] = [];
  function appendMarkdown(): void {
    if (pending.some(token => token.type !== 'space')) {
      const group: TokensList = Object.assign(pending, {links: tokens.links});
      blocks.push(renderMarkdown(group, streaming));
    }
    pending = [];
  }
  for (const token of tokens) {
    if (token.type === 'code') {
      appendMarkdown();
      const code = token as Tokens.Code;
      blocks.push(renderCode(code.text, code.lang || '', streaming));
    } else {
      pending.push(token);
    }
  }
  appendMarkdown();
  return blocks;
}

@Component({
  selector: 'app-hermes-response',
  standalone: true,
  imports: [CommonModule],
  templateUrl: './hermes-response.component.html',
  styleUrl: './hermes-response.component.scss',
  encapsulation: ViewEncapsulation.None,
})
export class HermesResponseComponent implements OnChanges {
  @Input({required: true}) text = '';
  @Input() format = '';
  @Input() streaming = false;
  private readonly clipboard = inject(Clipboard);
  blocks: Block[] = [];
  sourceMode = false;
  copied = '';
  copyError = false;

  ngOnChanges(): void {
    this.blocks = renderResponse(this.text, this.streaming, this.format);
  }

  blockId(index: number, block: Block): string { return index + ':' + block.kind; }

  copyNested(event: MouseEvent, block: MarkdownBlock, blockIndex: number): void {
    const target = event.target instanceof Element ? event.target : null;
    const anchor = target?.closest<HTMLAnchorElement>('.copy-snippet');
    const reference = /^#hermes-snippet-(\d+)$/.exec(anchor?.getAttribute('href') || '');
    if (!anchor || !reference) return;
    event.preventDefault();
    const body = block.snippets[Number(reference[1])];
    if (body != null) {
      this.copy(body, 'nested' + blockIndex + '-' + reference[1]);
      if (!this.copyError) anchor.textContent = '已复制';
    }
  }

  copy(source: string, key: string): void {
    this.copyError = !this.clipboard.copy(source);
    this.copied = this.copyError ? '' : key;
  }
}
