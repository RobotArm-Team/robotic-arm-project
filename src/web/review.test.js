import test from 'node:test';
import assert from 'node:assert/strict';
import {reviewFrame} from './review.js';
import {whiteDisplay} from './pose-review.js';

const frame = {fresh:true, model:'v4', frame_id:'8', stack:{steady:true},
  outline:[1], detections:[], review:{jpeg:'anBn', candidates:[]}};

test('feedback accepts stable misses and excludes stale or moving frames', () => {
  assert.equal(reviewFrame(frame).frame, '8');
  for (const change of [{fresh:false}, {moving:true}, {stack:{}}, {error:'offline'}, {review:{}}]) {
    assert.equal(reviewFrame({...frame, ...change}), null);
  }
});

test('switching weights invalidates the previous display even with a reused frame ID', () => {
  const previous = whiteDisplay(null, frame, 10, true);
  assert.equal(whiteDisplay(previous, {model:'v5', fresh:false}, 20, true), null);
  assert.equal(whiteDisplay(previous, {...frame,model:'v5'}, 20, true).received, 20);
});
