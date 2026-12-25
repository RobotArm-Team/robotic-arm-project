import test from 'node:test';
import assert from 'node:assert/strict';
import { resumeProblem } from './sort-resume.js';

function paused() {
  return {autoSort:{pending:false}, robot:{busy:false,last_sort:{confirm_id:'old',resume:'white_auto'}},
    camera:{running:true,camera:'READY',white:{enabled:true,reachable:false,xy_mm:[1.1,325.5]}}};
}

test('resume requests new coordinates despite unreachable or stale preview', () => {
  const v = paused();
  for (const action of ['white_auto','white_once','white_stack']) {
    v.robot.last_sort.resume=action;
    for (const fresh of [true,false]) {
      v.camera.white.fresh=fresh;
      assert.equal(resumeProblem(v,'old',true),null);
    }
  }
});

test('reject expired, occupied, disconnected or duplicate requests', () => {
  assert.ok(resumeProblem(paused(),'expired',true));
  assert.ok(resumeProblem(paused(),'old',false));
  for (const change of [v=>v.robot.busy=true,v=>v.camera.running=false,
       v=>v.autoSort.pending=true,v=>v.camera.white.enabled=false]) {
    const v=paused();
    change(v);
    assert.ok(resumeProblem(v,'old',true));
  }
});
