export function previewText(w) {
  const p = w.preview;
  return p.votes >= 3 ? '多帧候选 · 待确认' : w.review?.issue || '仅预览';
}
