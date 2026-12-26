const normalize = (text: string) => text.normalize('NFKC').toLowerCase();

/** 空格分隔的关键词可分别命中不同字段，兼容全半角及大小写。 */
export function filterText(query: string) {
  const words = normalize(query).trim().split(/\s+/).filter(Boolean);
  return (...fields: unknown[]) => {
    if (!words.length) return true;
    const haystack = normalize(fields.join(' '));
    return words.every((word) => haystack.includes(word));
  };
}
