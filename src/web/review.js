const el = id => globalThis.document?.getElementById(id);
const key = 'white-review-v1';
let current, frozen, lastAuto = 0;
const read = () => JSON.parse(localStorage.getItem(key) || '[]');
const note = text => { el('reviewNote').textContent = text; };

export function previewText(w) {
  const p = w.preview;
  return p.votes >= 3 ? '多帧候选 · 待确认' : w.review?.issue || '仅预览';
}

function summarize(rows) {
  el('reviewCount').textContent = rows.length + ' 条';
  const counts = new Map();
  const corners = [0,0,0,0];
  for (const r of rows) {
    const box = r.candidates?.[r.index];
    const name = r.kind === '分类错误' && box
      ? box.class_id + ' → ' + r.correct
      : r.kind === '自动记录' ? r.kind + ' · ' + r.issue : r.kind;
    counts.set(name, (counts.get(name) || 0) + 1);
    if (box && ['分类错误','背景误报'].includes(r.kind)) {
      const [x,y,w,h] = box.bbox_px;
      corners[Number(x+w/2 >= 320) + 2*Number(y+h/2 >= 240)]++;
    }
  }
  el('reviewStats').textContent = rows.length
    ? Array.from(counts, ([k,v]) => k + ' ' + v).join(' ｜ ') +
      '。错分和误报按画面象限统计（左上、右上、左下、右下） ' + corners.join(' / ')
    : '暂无记录';
}

function save(record) {
  try {
    const rows = read();
    if (rows.length >= 40) {
      note('记录已满，请导出并清空');
      return false;
    }
    rows.push(record);
    localStorage.setItem(key, JSON.stringify(rows));
    summarize(rows);
    note('已保存到当前浏览器');
    return true;
  } catch {
    note('本机存储不可用或空间不足，请先导出');
    return false;
  }
}

export function reviewFrame(w) {
  return w?.fresh && !w.moving && !w.error && w.stack?.steady &&
    Array.isArray(w.review?.candidates) && w.review.jpeg ? {
    time: new Date().toISOString(), model:w.model, frame:w.frame_id,
    ...w.review, preview:w.preview, confirmed:w.detections, status:'待复核'
  } : null;
}

export function updateReview(w) {
  if (!el('reviewPanel')) return;
  current = reviewFrame(w);
  el('freezeReview').disabled = !current;
  if (w?.review_error) note('复查失败 ' + w.review_error);
  if (el('autoReview').checked && current?.issue && Date.now()-lastAuto > 10000) {
    lastAuto = Date.now();
    save({...current, kind:'自动记录'});
  }
}

if (el('reviewPanel')) {
  try { summarize(read()); }
  catch { note('无法读取本机记录'); }
  el('freezeReview').onclick = () => {
    if (!current) return;
    frozen = current;
    el('reviewEdit').hidden = false;
    el('reviewImage').src = 'data:image/jpeg;base64,' + frozen.jpeg;
    const options = frozen.candidates.map((b,i) =>
      new Option(b.class_id + ' [左,上,宽,高] ' + b.bbox_px.join(','), i));
    el('reviewBox').replaceChildren(new Option('整帧 / 漏检',''), ...options);
    if (options.length === 1) el('reviewBox').selectedIndex = 1;
    el('reviewClass').value = '';
    el('reviewKind').value = options.length ? '分类错误' : '漏检';
    note('已冻结帧 ' + frozen.frame);
  };
  el('saveReview').onclick = () => {
    if (!frozen) return;
    const kind = el('reviewKind').value;
    const box = el('reviewBox').value;
    const label = el('reviewClass').value;
    if (['分类错误','识别正确','背景误报'].includes(kind) && !box) return note('请选择对应目标');
    if (['分类错误','漏检'].includes(kind) && !label) return note('请选择正确类别');
    if (kind === '分类错误' && frozen.candidates[box].class_id === label) return note('所选类别与预测相同');
    if (save({...frozen, kind, index:kind==='漏检'||!box ? null : Number(box),
      correct:['分类错误','漏检'].includes(kind) ? label : null})) {
      frozen = null;
      el('reviewEdit').hidden = true;
    }
  };
  el('exportReview').onclick = () => {
    const rows = read();
    if (!rows.length) return note('暂无记录');
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([JSON.stringify(rows)],{type:'application/json'}));
    a.download = 'white-review-' + Date.now() + '.json';
    a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    note('请确认下载成功后再清空');
  };
  const clear = document.createElement('button');
  clear.type = 'button';
  clear.className = 'btn';
  clear.textContent = '清空记录';
  clear.onclick = () => {
    if (!confirm('已核对导出文件？清空后无法恢复。')) return;
    localStorage.removeItem(key);
    summarize([]);
    note('已清空');
  };
  el('reviewPanel').append(clear);
}
