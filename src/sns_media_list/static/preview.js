// 預覽排程：全頁同時只載入一張預覽，失敗依本機限流的最短延遲重試一次，用盡才換成回退圖塊。
// 世代計數讓清空、替換或群組更新後的舊工作與晚到回呼失效；排程與重試計時器全頁唯一，
// 只操作卡片內的預覽節點，不匯入入口模組。

const PREVIEW_RETRY_DELAY_MS = 1000;
let previewGeneration = 0;
let previewQueue = [];
let activePreview = null;
const previewRetryTimers = new Set();

/** Cancel all preview work belonging to the currently displayed result. */
export function cancelPreviewLoading() {
  previewGeneration += 1;
  previewQueue = [];
  if (activePreview) {
    activePreview.image.removeAttribute('src');
    activePreview = null;
  }
  for (const timer of previewRetryTimers) {
    window.clearTimeout(timer);
  }
  previewRetryTimers.clear();
}

/** 使單一群組的 preview 工作失效，不取消其他可見群組的佇列。 */
export function invalidateGroupPreviews(group) {
  group.generation += 1;
  previewQueue = previewQueue.filter(entry => entry.group !== group);
  if (activePreview?.group === group) {
    activePreview.image.removeAttribute('src');
    activePreview = null;
  }
}

/** 依證據建立本機回退圖塊：沒有預覽來源時標示沒有縮圖，用盡重試才標示預覽載入失敗。 */
export function createFallbackTile(media, failed = false) {
  const fallback = document.createElement('div');
  fallback.className = 'fallback-tile';
  const text = document.createElement('div');
  const title = document.createElement('strong');
  title.textContent = media.media_type === 'video' ? '影片' : '媒體';
  const detail = document.createElement('span');
  detail.textContent = failed
    ? '預覽載入失敗，仍可檢視或下載原始檔案。'
    : '沒有縮圖，仍可檢視或下載原始檔案。';
  text.append(title, detail);
  fallback.append(text);
  return fallback;
}

/** Check whether a queued preview still belongs to the visible extraction result. */
function isCurrentPreviewEntry(entry) {
  return (
    entry.generation === previewGeneration &&
    entry.groupGeneration === entry.group.generation &&
    entry.image.isConnected &&
    entry.group.root.isConnected &&
    entry.group.root.contains(entry.image) &&
    entry.visual.contains(entry.image)
  );
}

/** 只替換失敗預覽並標示預覽失敗，保留同卡片的選取控制、焦點與媒體資訊。 */
function replacePreviewWithFallback(entry) {
  if (!isCurrentPreviewEntry(entry)) {
    return;
  }
  entry.visual.dataset.previewState = 'failed';
  entry.image.replaceWith(createFallbackTile({ media_type: entry.mediaType }, true));
}

/** Queue one retry after the minimum delay advertised by local rate limits. */
function schedulePreviewRetry(entry) {
  const timer = window.setTimeout(() => {
    previewRetryTimers.delete(timer);
    if (!isCurrentPreviewEntry(entry)) {
      return;
    }
    previewQueue.push(entry);
    pumpPreviewQueue();
  }, PREVIEW_RETRY_DELAY_MS);
  previewRetryTimers.add(timer);
}

/** 完成一次預覽嘗試並推進有界佇列；成功即解除骨架，失敗在重試延遲期間維持排隊狀態。 */
function completePreviewAttempt(entry, loaded) {
  if (!isCurrentPreviewEntry(entry)) {
    return;
  }
  if (loaded) {
    entry.visual.dataset.previewState = 'loaded';
  }
  if (activePreview !== entry) {
    if (!loaded) {
      replacePreviewWithFallback(entry);
    }
    return;
  }
  activePreview = null;
  if (loaded) {
    pumpPreviewQueue();
    return;
  }
  if (entry.attempts < 2) {
    schedulePreviewRetry(entry);
  } else {
    replacePreviewWithFallback(entry);
  }
  pumpPreviewQueue();
}

/** Start the next valid opaque preview while keeping one request active. */
export function pumpPreviewQueue() {
  if (activePreview || previewQueue.length === 0) {
    return;
  }
  const entry = previewQueue.shift();
  if (!isCurrentPreviewEntry(entry)) {
    pumpPreviewQueue();
    return;
  }
  activePreview = entry;
  entry.attempts += 1;
  entry.image.src = entry.url;
}

/**
 * 把卡片預覽排入全頁佇列；記下目前預覽與群組世代，載入完成或失敗都交回排程判斷。
 * 只排隊不立即載入，由呼叫端在群組畫面就緒後呼叫 pumpPreviewQueue。
 */
export function queuePreview(group, image, visual, media) {
  const entry = {
    generation: previewGeneration,
    groupGeneration: group.generation,
    group,
    image,
    mediaType: media.media_type,
    url: media.preview_url,
    visual,
    attempts: 0,
  };
  image.addEventListener('load', () => completePreviewAttempt(entry, true));
  image.addEventListener('error', () => completePreviewAttempt(entry, false));
  previewQueue.push(entry);
}
