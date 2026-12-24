import base64
import io
import json
import shutil

import pytest
from PIL import Image

from tools.feedback_dataset import stage, merge, CLASSES


def test_feedback(tmp_path):
    def record(kind, color):
        buf = io.BytesIO()
        Image.new('RGB',(640,480),color).save(buf,'JPEG')
        return dict(kind=kind,jpeg=base64.b64encode(buf.getvalue()).decode(),
                    index=0, correct='hazardous', candidates=[
                        dict(class_id='other',bbox_px=[0,0,320,240])])
    rows = [record(k,i*40) for i,k in enumerate(['分类错误','背景误报','抓取失败','投放错误'])]
    rows.append(dict(record('漏检',200),candidates=[]))
    src = tmp_path/'export.json'
    src.write_text(json.dumps(rows+rows+[{'jpeg':'!'}]),encoding='utf8')
    review = tmp_path/'review'
    stage([src],review)
    report = json.loads((review/'report.json').read_text(encoding='utf8'))
    assert len(report['errors']) == 1 and sum(report['counts'].values()) == 5
    assert len(list((review/'drafts').glob('*.jpg'))) == 3
    base = tmp_path/'base'
    for folder in ('images','labels'):
        for split in ('train','val','test'):
            (base/folder/split).mkdir(parents=True)
    (base/'data.yaml').write_text(json.dumps(dict(names=CLASSES)))
    with pytest.raises(ValueError):
        merge(review,base,tmp_path/'unreviewed')
    for p in (review/'drafts').glob('*.json'):
        kind = report['events'][p.stem][0]['kind']
        if kind=='漏检':
            shutil.copy(p,review/'approved')
            with pytest.raises(ValueError):
                merge(review,base,tmp_path/'missing')
            (review/'approved'/p.name).unlink()
        else:
            shutil.copy(p,review/('approved' if kind=='分类错误' else 'negatives'))
    out = tmp_path/'v5'
    merge(review,base,out)
    assert sorted(p.read_text() for p in (out/'labels/train').glob('*.txt')) == [
        '', '1 0.25000000 0.25000000 0.50000000 0.50000000\n']
    assert not list((out/'images/test').iterdir())
