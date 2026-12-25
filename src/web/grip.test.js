import test from 'node:test';
import assert from 'node:assert/strict';
import { bindGrip } from './grip.js';

function setup(fail=false) {
  const sent = [], errors = [];
  const button = grip => ({
    dataset:{grip}, addEventListener(type, fn) { this[type] = fn; }
  });
  const held = button('held'), empty = button('empty'), stop = button();
  const dialog = Object.assign(button(), {
    querySelector: id => id === '#gripStop' ? stop : {},
    showModal() { this.open = true; }, close() { this.open = false; }
  });
  const render = bindGrip(dialog, {click:()=>sent.push('stop')}, [held,empty],
    async action => { sent.push(action); if (fail) throw Object.assign(Error('offline'), {status:fail}); },
    async () => {}, msg => errors.push(msg));
  render({grip_id:'a'});
  return {sent,errors,held,empty,stop,dialog,render};
}

test('one decision per prompt across refresh, disconnect and next pick', async () => {
  const {sent,held,empty,render,dialog} = setup();
  await Promise.all([held.click(), empty.click()]);
  render(null);
  assert.equal(dialog.open,false);
  await held.click();
  render({grip_id:'a'});
  assert.ok(empty.disabled);
  await empty.click();
  render({grip_id:'b'});
  assert.equal(empty.disabled,false);
  await empty.click();
  assert.deepEqual(sent,['grip_held_a','grip_empty_b']);
});

test('expired prompt explains the conflict and stays locked', async () => {
  const {held,empty,errors} = setup(409);
  await held.click();
  assert.match(errors[0], /过期或已处理/);
  assert.ok(empty.disabled);
});

test('lost response keeps choices locked and stop available', async () => {
  const {sent,errors,held,empty,stop} = setup(true);
  await held.click();
  await empty.click();
  stop.click();
  assert.equal(errors.length,1);
  assert.deepEqual(sent,['grip_held_a','stop']);
});

test('Escape and stop suppress a subsequent decision', async () => {
  for (const escape of [true,false]) {
    const {dialog,sent,held,stop} = setup();
    if (escape) dialog.cancel({preventDefault() {}});
    else stop.click();
    await held.click();
    assert.deepEqual(sent,['stop']);
  }
});
