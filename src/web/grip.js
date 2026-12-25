export function bindGrip(dialog, stop, choices, send, refresh, report) {
  let active, submitted, status;
  const disable = value => choices.forEach(b => b.disabled = value);
  function requestStop() {
    submitted = active;
    status = '已请求停止，请等待板端更新并确认机械臂静止。';
    dialog.querySelector('#gripDestination').textContent = status;
    disable(true);
    stop.click();
  }
  dialog.querySelector('#gripStop').addEventListener('click', requestStop);
  dialog.addEventListener('cancel', event => {
    event.preventDefault();
    requestStop();
  });
  choices.forEach(button => button.addEventListener('click', async () => {
    const token = active;
    if (!dialog.open || !token || submitted === token) return;
    submitted = token;
    status = '已发出请求，等待板端更新。请勿伸手，仍可停止动作。';
    dialog.querySelector('#gripDestination').textContent = status;
    disable(true);
    try {
      await send('grip_' + button.dataset.grip + '_' + token);
    } catch (error) {
      // A lost response can still mean the board received the choice.
      if (active === token) {
        status = error.status === 409
          ? '本次确认已过期或已处理，请核对机械臂状态。'
          : '无法确认提交结果，请核对机械臂状态，必要时停止动作。' + error.message;
        dialog.querySelector('#gripDestination').textContent = status;
        report(status);
      }
    } finally {
      await refresh();
    }
  }));
  return pending => {
    active = pending?.grip_id;
    if (!active) {
      if (dialog.open) dialog.close();
      return;
    }
    disable(active === submitted);
    dialog.querySelector('#gripDestination').textContent = active === submitted
      ? status
      : '目标料桶为「' + pending.label + '」。空夹后若仍有重试次数，将自动重新定位抓取。';
    if (!dialog.open) dialog.showModal();
  };
}
