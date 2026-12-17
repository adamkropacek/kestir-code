// KESTIR adaptations of Cloudroom retry-transient + context-window-usage,
// and Happier transientConnectivityErrors. See THIRD_PARTY_NOTICES.txt.
// Writes without stable request IDs are never repeated.
(() => {
  function transient(error) {
    if (error?.retryable === false || error?.name === 'AbortError' ||
        error?.code === 'transcription_timeout') return false;
    if (Number.isInteger(error?.status)) return [408, 429, 502, 503, 504].includes(error.status);
    const message = String(error?.message || '').trim().toLowerCase();
    return error instanceof TypeError || message === 'failed to fetch' ||
      message === 'socket connect timeout' || message.includes('connect_error');
  }
  window.kestirRetry = async (run, path, body) => {
    const repeatable = !body || path === 'drafts' || (path === 'messages' && !!body.request_id) ||
      (path === 'stop' && !!body.request_id);
    for(let attempt=1; ; attempt++) {
      try { return await run(); }
      catch (error) {
        if (!repeatable || attempt >= 3 || !transient(error)) throw error;
        await new Promise(resolve=>setTimeout(resolve,(error.status===429 ? 1000 : 240)*attempt));
      }
    }
  };
  window.kestirContext = (usedTokens,modelContextWindow) => {
    if (!Number.isFinite(usedTokens) || !Number.isFinite(modelContextWindow) ||
        modelContextWindow<=0 || usedTokens<0) return null;
    return Math.round(Math.min(Math.max(usedTokens/modelContextWindow,0),1)*100);
  };
})();
