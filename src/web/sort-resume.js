// The board acquires new frames and checks the pose and path before descending.
// A paused task's preview may already be obsolete when the operator resumes.
export function resumeProblem(vision, id, autoRefresh) {
  const {robot, camera} = vision;
  const last = robot?.last_sort;
  if (!id || id !== last?.confirm_id || !['white_once','white_auto','white_stack'].includes(last.resume)) {
    return '本次确认已失效，请重新查看分拣状态。';
  }
  if (vision.autoSort.pending || vision.gestureSort || robot.busy || robot.voice_control?.enabled) {
    return '机械臂正在执行动作或已被其他控制占用，请先停止。';
  }
  if (!camera?.running || camera.camera !== 'READY' || !camera.white?.enabled) {
    return '分拣摄像头或机械臂尚未就绪，请检查连接和标定。';
  }
  if (!autoRefresh && last.resume !== 'white_once') {
    return '连续分拣需要自动刷新。请结束本次分拣并打开自动刷新后重新启动。';
  }
  return null;
}
