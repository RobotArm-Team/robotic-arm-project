import test from 'node:test';
import assert from 'node:assert/strict';
import { updatePoseReview } from './pose-review.js';

function frame(id, error=20) {
  return {frame_id:id, fresh:true, unified_sort:true, outline:[[1,2]],
    pose:{ok:error<=27, error_px:error, limit_px:27}};
}

test('persistent offset stays blocked until three new valid frames', () => {
  let review;
  for (let i=0; i<5; i++) review=updatePoseReview(review,frame(i,28),i*500);
  assert.equal(review.bad,5);
  assert.ok(review.pending);
  review=updatePoseReview(review,frame(5,24),2500);
  review=updatePoseReview(review,frame(5,24),3000);
  review=updatePoseReview(review,frame(6,26.02),3500);
  assert.ok(review.pending);
  review=updatePoseReview(review,frame(7,27),4000);
  assert.equal(review.pending,false);
  assert.ok(updatePoseReview(review,frame(8,27.1),4500).pending);
});

test('stale, missing and interrupted observations reset progress', () => {
  const two=updatePoseReview(updatePoseReview(null,frame(1),0),frame(2),500);
  for (const change of [{fresh:false},{moving:true},{pose:null},{outline:[]},{error:'camera'}]) {
    const review=updatePoseReview(two,{...frame(3),...change},1000);
    assert.ok(review.pending);
    assert.equal(review.good,0);
  }
  assert.equal(updatePoseReview(two,frame(3),2500).good,1);
});
