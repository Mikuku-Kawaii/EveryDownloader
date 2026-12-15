import { readFileSync, readdirSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { expect, it } from 'vitest';

// 读取原始样式，避免测试环境的 CSS 模块替身丢失变量定义。
const root = join(process.cwd(), 'src');
const sources = readdirSync(root, { recursive: true, withFileTypes: true })
  .filter((entry) => entry.isFile() && /\.(?:tsx?|css)$/.test(entry.name))
  .map((entry) => join(entry.parentPath, entry.name))
  .filter((path) => !['test', '__tests__'].includes(relative(root, path).split(sep)[0]))
  .map((path) => ({ path: relative(root, path), text: readFileSync(path, 'utf8') }));

it('业务文案不含旧品牌和已弃用的音频层级标签', () => {
  expect(sources.some(({ path }) => path === 'App.tsx')).toBe(true);
  const retired = /\u6587\u6790|\u0057enxi|\u4e0b\u5c5e\s*·\s*ASMR/i;
  expect(sources.filter(({ text }) => retired.test(text)).map(({ path }) => path)).toEqual([]);
});

it('全站样式和组件引用的 CSS 变量均已定义', () => {
  const text = sources.map(({ text }) => text).join('\n');
  const tokens = new Set(Array.from(text.matchAll(/(--[\w-]+)\s*:/g), (m) => m[1]));
  const used = new Set(Array.from(text.matchAll(/var\((--[\w-]+)/g), (m) => m[1]));
  expect(used.has('--accent')).toBe(true);
  expect(Array.from(used).filter((variable) => !tokens.has(variable))).toEqual([]);
});
