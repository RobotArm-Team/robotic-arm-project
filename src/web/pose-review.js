// Count distinct board observations, never repeated UI renders or cached frames.
export function updatePoseReview(previous, white, now) {
  if (!white?.unified_sort && !white?.pose) return null;
  const pose = white.pose;
  if (!white.fresh || white.moving || white.error || !white.outline?.length ||
      white.frame_id == null || !Number.isFinite(pose?.error_px) || !Number.isFinite(pose.limit_px)) {
    return { pending:true, good:0, bad:0 };
  }
  const valid = pose.ok === true && pose.error_px <= pose.limit_px;
  const recent = previous && now - previous.time < 1600;
  if (recent && previous.id === white.frame_id && previous.valid === valid) return previous;
  const good = valid ? Math.min(3, (recent ? previous.good : 0) + 1) : 0;
  const bad = valid ? 0 : Math.min(5, (recent ? previous.bad : 0) + 1);
  return {id:white.frame_id, time:now, valid, good, bad, pending:good < 3};
}
// Only the overlay and readouts may bridge a short gap between inferences.
export function whiteDisplay(previous, white, now, online) {
  if (!online || !white || white.moving || white.error || white.stack?.steady === false) return null;
  if (white.fresh) {
    if (!white.outline?.length) return null;
    if (previous?.frame.frame_id === white.frame_id && previous.frame.model === white.model) {
      return {...previous, frame:white, held:false};
    }
    return {frame:white, received:now, held:false};
  }
  if (!previous || previous.frame.model !== white.model || now-previous.received > 1400 ||
      now-previous.received+(previous.frame.age_ms || 0) > 2700) return null;
  return {...previous, held:true};
}

export function poseHistory(error, recovered) {
  if (!error || !/白框|观察位|纠偏/.test(error)) return error;
  return recovered
    ? '上次因定位问题停止。当前观察位已通过复核，请确认现场后再启动分拣。'
    : '上次停止原因 · ' + error;
}
