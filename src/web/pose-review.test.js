import test from 'node:test';
import assert from 'node:assert/strict';
import { updatePoseReview } from './pose-review.js';

function frame(id, error=20) {
  return {frame_id:id, fresh:true, unified_sort:true, outline:[[1,2]],
    pose:{ok:error<=29, error_px:error, limit_px:29}};
}

test('persistent offset stays blocked until three new valid frames', () => {
  let review;
  for (let i=0; i<5; i++) review=updatePoseReview(review,frame(i,30),i*500);
  assert.equal(review.bad,5);
  assert.ok(review.pending);
  review=updatePoseReview(review,frame(5,24),2500);
  review=updatePoseReview(review,frame(5,24),3000);
  review=updatePoseReview(review,frame(6,28.38),3500);
  assert.ok(review.pending);
  review=updatePoseReview(review,frame(7,29),4000);
  assert.equal(review.pending,false);
  assert.ok(updatePoseReview(review,frame(8,29.01),4500).pending);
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

import { whiteDisplay } from './pose-review.js';

test('temporary inference gap keeps boxes for display only, without extending frame age', () => {
  const raw = {...frame(17),age_ms:1100,detections:[{},{}]};
  const first = whiteDisplay(null,raw,0,true);
  const repeat = whiteDisplay(first,{...raw,age_ms:1500},400,true);
  const gap = {fresh:false,moving:false};
  const held = whiteDisplay(repeat,gap,900,true);
  assert.equal(held.frame.detections.length,2);
  assert.equal(held.held,true);
  assert.equal(gap.fresh,false);
  assert.equal(whiteDisplay(held,gap,1500,true),null);
  assert.equal(whiteDisplay(held,{...frame(18),detections:[]},1000,true).frame.detections.length,0);
});

test('motion, scene changes, errors and disconnection clear overlays immediately', () => {
  const first = whiteDisplay(null,frame(1),0,true);
  for (const next of [{moving:true},{stack:{steady:false}},{error:'camera'},null]) {
    assert.equal(whiteDisplay(first,next,100,true),null);
  }
  assert.equal(whiteDisplay(first,{fresh:false},100,false),null);
});

import { poseHistory } from './pose-review.js';

test('show historical alignment failures separately from current pose', () => {
  const error = '微调后白框偏移 27.04 像素，停止取件，请检查标定';
  assert.match(poseHistory(error, false), /^上次停止原因/);
  assert.match(poseHistory(error, true), /当前观察位已通过复核/);
  assert.equal(poseHistory('夹爪反馈异常', true), '夹爪反馈异常');
  assert.equal(poseHistory(null, false), null);
});
