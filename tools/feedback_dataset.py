"""Stage browser feedback as LabelMe drafts, then merge explicitly reviewed labels."""
import argparse
import base64
from collections import Counter
import hashlib
import io
import json
import math
from pathlib import Path
import shutil

from PIL import Image
import yaml

CLASSES = ('recyclable', 'hazardous', 'kitchen', 'other')
VISUAL = ('漏检', '识别正确', '分类错误', '背景误报', '自动记录')


def write(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf8')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def draft(row):
    boxes = row.get('candidates', [])
    idx = row.get('index')
    kind = row['kind']
    if kind in ('分类错误', '背景误报', '识别正确'):
        if type(idx) is not int or not 0 <= idx < len(boxes):
            raise ValueError('缺少有效目标序号')
    shapes = []
    for i, box in enumerate(boxes):
        if i == idx and kind == '背景误报':
            continue
        label = row['correct'] if i == idx and kind == '分类错误' else box['class_id']
        x, y, w, h = box['bbox_px']
        if label not in CLASSES or not (0 <= x < x+w <= 640 and 0 <= y < y+h <= 480):
            raise ValueError('类别或候选框无效')
        shapes.append(dict(label=label, points=[[x,y],[x+w,y+h]],
                           shape_type='rectangle', flags={}, group_id=None))
    return shapes


def stage(files, out):
    out.mkdir(parents=True)
    for folder in ('drafts','approved','negatives'):
        (out/folder).mkdir()
    groups = {}
    errors = []
    counts = Counter()
    for file in files:
        for n, row in enumerate(json.loads(file.read_text(encoding='utf-8-sig')), 1):
            try:
                raw = base64.b64decode(row['jpeg'], validate=True)
                with Image.open(io.BytesIO(raw)) as im:
                    if im.format != 'JPEG' or im.size != (640,480):
                        raise ValueError('需要 640x480 JPEG')
                    im.load()
                key = digest(raw)
                shapes = draft(row) if row['kind'] in VISUAL else None
                info = {k:v for k,v in row.items() if k != 'jpeg'}
                events = groups.setdefault(key, [])
                if info in events:
                    continue
                events.append(info)
                counts[row['kind']] += 1
                if shapes is None:
                    continue
                jpg = out/'drafts'/(key+'.jpg')
                # Keep all conflicting reports in the manifest for manual reconciliation.
                if not jpg.exists():
                    jpg.write_bytes(raw)
                    write(jpg.with_suffix('.json'), dict(version='5.0.1', flags={}, shapes=shapes,
                          imagePath=jpg.name, imageData=None, imageWidth=640, imageHeight=480))
            except (ValueError, KeyError, TypeError, OSError) as exc:
                errors.append([file.name,n,str(exc)])
    report = dict(counts=counts, images=len(groups), errors=errors, events=groups)
    write(out/'report.json', report)
    print(dict(counts), 'images',len(groups),'invalid',len(errors))


def labels(ann, negative):
    if negative and ann['shapes']:
        raise ValueError('负样本仍有框')
    if not negative and not ann['shapes']:
        raise ValueError('正样本必须补框')
    lines = []
    for shape in ann['shapes']:
        if shape['shape_type'] != 'rectangle':
            raise ValueError('仅支持矩形框')
        (x,y),(a,b) = shape['points']
        if not all(math.isfinite(t) for t in (x,y,a,b)) or not (
                0 <= min(x,a) < max(x,a) <= 640 and 0 <= min(y,b) < max(y,b) <= 480):
            raise ValueError('无效矩形')
        values = [(x+a)/1280,(y+b)/960,abs(x-a)/640,abs(y-b)/480]
        lines.append(str(CLASSES.index(shape['label']))+' '+' '.join(f'{v:.8f}' for v in values))
    return ''.join(line+'\n' for line in dict.fromkeys(lines))


def merge(review, base, out):
    cfg = yaml.safe_load((base/'data.yaml').read_text(encoding='utf8'))
    if tuple(cfg['names']) != CLASSES:
        raise ValueError('基础数据类别顺序不符')
    existing = {digest(p.read_bytes()) for p in (base/'images').glob('*/*') if p.is_file()}
    additions = {}
    for folder in ('approved','negatives'):
        for p in (review/folder).glob('*.json'):
            key = p.stem
            jpg = review/'drafts'/(key+'.jpg')
            ann = json.loads(p.read_text(encoding='utf-8-sig'))
            if digest(jpg.read_bytes()) != key or ann['imagePath'] != jpg.name or key in additions:
                raise ValueError(f'图像或审核冲突 {p}')
            if key in existing:
                print('跳过已有图像', key)
                continue
            additions[key] = jpg, labels(ann, folder=='negatives')
    if not additions:
        raise ValueError('没有新增已复核图像')
    out.mkdir(parents=True)
    for folder in ('images','labels'):
        for split in ('train','val','test'):
            shutil.copytree(base/folder/split,out/folder/split)
    for key,(jpg,txt) in additions.items():
        stem = 'feedback_'+key
        shutil.copyfile(jpg,out/'images/train'/(stem+'.jpg'))
        (out/'labels/train'/(stem+'.txt')).write_text(txt,encoding='ascii')
    cfg.update(path=out.resolve().as_posix(),train='images/train',val='images/val',test='images/test')
    (out/'data.yaml').write_text(yaml.safe_dump(cfg,allow_unicode=True),encoding='utf8')
    print('新增训练图',len(additions),out/'data.yaml')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action',required=True)
    s = sub.add_parser('stage')
    s.add_argument('out',type=Path)
    s.add_argument('files',type=Path,nargs='+')
    m = sub.add_parser('merge')
    for name in ('review','base','out'):
        m.add_argument(name,type=Path)
    args = parser.parse_args()
    if args.action == 'stage':
        stage(args.files,args.out)
    else:
        merge(args.review,args.base,args.out)
