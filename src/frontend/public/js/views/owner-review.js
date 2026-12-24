function validateScope(mid, release, data) {
  if ((data.merchant_id && data.merchant_id !== mid) || (release && data.release_id !== release))
    throw Object.assign(new Error('stale_version'), {status:409});
}

export async function readReview(api, mid, prior, signal) {
  // Only observations are immutable for a release. Recipients, tasks and permissions are live.
  const previous = prior?.mid === mid && prior.metrics?.release_id ? prior.metrics : null;
  const [recs, fresh] = await Promise.all([
    api.recommendations(mid, signal),
    previous ? null : api.channels(mid, signal),
  ]);
  signal.throwIfAborted();
  validateScope(mid, null, recs);
  const metrics = fresh ?? (previous.release_id === recs.release_id ? previous : await api.channels(mid, signal));
  validateScope(mid, null, metrics);
  validateScope(mid, metrics.release_id, recs);
  return {mid, metrics, recs};
}
