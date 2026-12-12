import { createMediaViewer } from './viewer.js';
import { buildBookmarklet, consumeSourceFragment } from './bookmarklet.js';

const sourceEntry = consumeSourceFragment(window.location, window.history);

const form = document.querySelector('#extraction-form');
const input = document.querySelector('#post-url');
const button = document.querySelector('#analyze-button');
const singleModeButton = document.querySelector('#single-mode-button');
const batchModeButton = document.querySelector('#batch-mode-button');
const singleInputPanel = document.querySelector('#single-input-panel');
const batchInputPanel = document.querySelector('#batch-input-panel');
const batchInput = document.querySelector('#batch-post-urls');
const singleInputError = document.querySelector('#post-url-error');
const batchInputError = document.querySelector('#batch-post-urls-error');
const batchButton = document.querySelector('#analyze-batch-button');
const stopBatchButton = document.querySelector('#stop-batch-button');
const queueStatus = document.querySelector('#queue-status');
const queueProgress = document.querySelector('#queue-progress');
const queueItems = document.querySelector('#queue-items');
const status = document.querySelector('#status');
const results = document.querySelector('#results');
const resultGroups = document.querySelector('#result-groups');
const resultGroupNavigation = document.querySelector('#result-group-navigation');
const previousResultGroupButton = document.querySelector('#previous-result-group');
const nextResultGroupButton = document.querySelector('#next-result-group');
const resultGroupPosition = document.querySelector('#result-group-position');
const analysisWorkbench = document.querySelector('.analysis-workbench');
const analysisLoading = document.querySelector('#analysis-loading');
const quickActions = document.querySelector('#quick-actions');
const quickSummary = document.querySelector('#quick-actions-summary');
const quickClear = document.querySelector('#quick-clear');
const quickStop = document.querySelector('#quick-stop');
const quickDownload = document.querySelector('#quick-download');
const LOCAL_PREVIEW_URL = '/placeholder.svg';
const PREVIEW_RETRY_DELAY_MS = 1000;
const BATCH_DOWNLOAD_DELAY_MS = 500;
const MAX_BATCH_URLS = 5;
let submittedUrl = '';
let extractionGeneration = 0;
let previewGeneration = 0;
let previewQueue = [];
let activePreview = null;
const previewRetryTimers = new Set();
let activeBatchRun = null;
let activeExtraction = null;
let activeResultGroupIndex = 0;
const activeDownloadRuns = new Set();
const copyFeedbackStates = new WeakMap();
const groupsByRoot = new WeakMap();
let resultsInView = false;
let downloadDetailSequence = 0;
const viewer = createMediaViewer({
  /** 使用同一群組選取集合更新所有卡片與摘要。 */
  onSelection(group, index, checked) {
    if (checked) group.selectedIndices.add(index);
    else group.selectedIndices.delete(index);
    updateSelectionUi(group);
  },
  /** 沿用群組 recovery，不建立另一套擷取流程。 */
  onRecover: (group, recoveryButton) => reAnalyzeGroup(group, recoveryButton),
  /** 無有效觸發入口時回到分析欄位。 */
  focusFallback: () => input.focus(),
});

const ERROR_MESSAGES = {
  invalid_url: '請輸入 HTTPS Instagram 貼文、Reel、單則 Story、帳號當下 Story 清單或 X 狀態貼文 URL。',
  unsupported_url: '僅支援 Instagram 貼文、Reel、單則 Story、帳號當下 Story 清單與 X 狀態貼文 URL；帳號首頁、Stories tray 與 Highlights 不支援。',
  post_unavailable: '此貼文無法使用、已刪除，或目前帳號無法讀取。',
  story_auth_required: '此 Instagram Story 需要登入驗證，服務目前未設定 Instagram 工作階段。請聯絡服務管理者。',
  story_unavailable: '目前無可取得的 Instagram Story，可能沒有可見內容、已過期、刪除或無權限存取。',
  no_media: '此內容沒有可直接串流的媒體。',
  extraction_limit_exceeded: '此內容的媒體數量超過服務上限（最高 20 項，依管理者設定可能更低），不會截取部分結果。Story 請改貼單則連結。',
  request_too_large: '提交的請求太大，請只貼上一個內容 URL。',
  unsupported_media_type: '請使用未壓縮的 JSON 請求提交內容 URL。',
  local_rate_limited: '服務目前忙碌中，請稍候再試。',
  upstream_rate_limited: '平台暫時限制存取，請稍後再試。',
  platform_authentication_failed: '平台驗證工作階段無法使用，請由服務管理者檢查或更新登入 Cookie。',
  capacity_exceeded: '暫存結果容量已滿，請稍後重新分析。',
  extraction_failed: '目前無法分析此內容。',
  extraction_timeout: '平台回應時間過長，請稍後再試。',
  upstream_media_invalid: '其中一個媒體資源不是有效的可下載檔案。',
  token_expired: '下載參照已過期，請重新分析內容以建立新的參照。',
  token_not_found: '下載參照已不可用，請重新分析內容。',
};

/** 依首次出現順序解析至多五個非空白 URL，並保留整批驗證錯誤。 */
function parseBatchUrls(value) {
  const urls = [];
  const seen = new Set();
  for (const line of value.split('\n')) {
    const url = line.trim();
    if (url && !seen.has(url)) {
      seen.add(url);
      urls.push(url);
    }
  }
  if (urls.length === 0) {
    return { urls: [], error: '請至少輸入 1 個 URL。' };
  }
  if (urls.length > MAX_BATCH_URLS) {
    return { urls: [], error: '最多只能分析 5 個 URL。' };
  }
  return { urls, error: '' };
}

/** 同步欄位錯誤文字與可存取狀態，只在錯誤顯示時加入其描述。 */
function setFieldError(field, errorElement, message) {
  const descriptions = (field.getAttribute('aria-describedby') || '')
    .split(/\s+/).filter(
      /** 保留既有提示並移除這次待更新的錯誤關聯。 */
      id => id && id !== errorElement.id);
  if (message) descriptions.push(errorElement.id);
  field.setAttribute('aria-invalid', String(Boolean(message)));
  field.setAttribute('aria-describedby', descriptions.join(' '));
  errorElement.textContent = message;
  errorElement.hidden = !message;
}

/** 依目前 extraction 與 batch 狀態，統一鎖定或恢復可啟動分析的控制項。 */
function updateExtractionControls() {
  const locked = activeExtraction !== null || activeBatchRun !== null;
  button.disabled = locked;
  batchButton.disabled = locked;
  for (const recoveryButton of document.querySelectorAll('.group-recovery .re-analyze')) {
    recoveryButton.disabled = locked;
  }
}

/** 切換分析工作台的骨架與可存取忙碌狀態。 */
function setAnalysisLoading(loading) {
  analysisWorkbench.setAttribute('aria-busy', String(loading));
  analysisLoading.setAttribute('aria-live', activeBatchRun ? 'off' : 'polite');
  analysisLoading.hidden = !loading;
}

/** 確認 callback 仍屬於目前可更新介面的批次執行。 */
function isCurrentBatchRun(run) {
  return activeBatchRun === run && extractionGeneration === run.generation;
}

/** 將 queue item 的內部狀態轉成不僅依賴顏色的可讀文字。 */
function queueStateLabel(state) {
  return {
    pending: '等待中',
    running: '執行中',
    success: '成功',
    error: '失敗',
    stopped: '已停止',
  }[state] || '等待中';
}

/** 由項目狀態衍生進度及終態，僅由工作台外的狀態區公告批次生命週期。 */
function renderBatchQueue(run) {
  const counts = { pending: 0, running: 0, success: 0, error: 0, stopped: 0 };
  for (const item of run.items) counts[item.state] += 1;
  const total = run.items.length;
  const processed = counts.success + counts.error;
  const summary = `已處理 ${processed} / ${total}，成功 ${counts.success}、失敗 ${counts.error}、已停止 ${counts.stopped}。`;
  let state = 'loading';
  let message = '正在準備批次分析。';
  if (counts.running) {
    const runningIndex = run.items.findIndex(
      /** 只公告執行中項目的來源序號，不將來源 URL 加入狀態訊息。 */
      item => item.state === 'running');
    message = run.stopped
      ? `正在停止批次分析，等待第 ${runningIndex + 1} 項完成。`
      : `正在分析第 ${runningIndex + 1} 項。`;
  } else if (!counts.pending) {
    if (run.stopped) {
      state = 'info';
      message = '批次已停止。';
    } else if (counts.error === total) {
      state = 'error';
      message = '批次全部失敗，請查看各項錯誤後重試。';
    } else {
      state = counts.error ? 'info' : 'success';
      message = counts.error ? '批次已完成，部分項目失敗。' : '批次已完成。';
    }
    if (counts.success) message += '可下載成功項目的媒體。';
  }
  message += summary;
  if (status.textContent !== message || status.dataset.state !== state) {
    setStatus(message, state);
  }
  queueStatus.hidden = false;
  queueProgress.textContent = summary;
  /** 清單保留可閱讀的逐項結果，但不另作整份 live announcement。 */
  queueItems.replaceChildren(...run.items.map((item, index) => {
    const row = document.createElement('li');
    row.className = 'queue-item';
    row.dataset.state = item.state;
    const url = document.createElement('span');
    url.className = 'queue-item-url';
    url.textContent = `${index + 1}. ${item.url}`;
    const state = document.createElement('strong');
    state.className = 'queue-item-state';
    state.textContent = queueStateLabel(item.state);
    row.append(url, state);
    if (item.errorMessage) {
      const errorMessage = document.createElement('span');
      errorMessage.className = 'queue-item-error';
      errorMessage.textContent = item.errorMessage;
      row.append(errorMessage);
    }
    return row;
  }));
}

/** 將目前 run 所有尚未開始的 queue item 安全標記為已停止。 */
function stopPendingBatchItems(run) {
  for (const item of run.items) {
    if (item.state === 'pending') {
      item.state = 'stopped';
    }
  }
  renderBatchQueue(run);
}

/** 在全頁同時只允許一個未完成的 extraction request，並保證完成後釋放控制項。 */
async function requestExtraction(url) {
  if (activeExtraction) {
    return null;
  }
  const request = {};
  activeExtraction = request;
  updateExtractionControls();
  try {
    const response = await fetch('/api/extractions', {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ url }),
    });
    if (!response.ok) {
      throw await readApiError(response);
    }
    return await response.json();
  } finally {
    if (activeExtraction === request) {
      activeExtraction = null;
      updateExtractionControls();
    }
  }
}

/** 切換單筆或批次輸入面板，並保留另一面板既有文字。 */
function setAnalysisMode(mode) {
  const single = mode === 'single';
  singleModeButton.setAttribute('aria-pressed', String(single));
  batchModeButton.setAttribute('aria-pressed', String(!single));
  singleInputPanel.hidden = !single;
  batchInputPanel.hidden = single;
  input.disabled = !single;
  batchInput.disabled = single;
  (single ? input : batchInput).focus();
}

/** 依序執行已解析的批次 URL，並保留每筆獨立生命週期與結果。 */
async function analyzeBatch() {
  if (activeExtraction || activeBatchRun) {
    return;
  }
  const parsed = parseBatchUrls(batchInput.value);
  if (parsed.error) {
    setFieldError(batchInput, batchInputError, parsed.error);
    setStatus(parsed.error, 'error');
    batchInput.focus();
    return;
  }
  setFieldError(batchInput, batchInputError, '');
  const run = {
    generation: ++extractionGeneration,
    stopped: false,
    items: parsed.urls.map(url => ({ url, state: 'pending' })),
  };
  activeBatchRun = run;
  updateExtractionControls();
  stopBatchButton.hidden = false;
  stopBatchButton.disabled = false;
  renderBatchQueue(run);
  setAnalysisLoading(true);
  try {
    for (const item of run.items) {
      if (!isCurrentBatchRun(run)) {
        return;
      }
      if (run.stopped) {
        stopPendingBatchItems(run);
        break;
      }
      item.state = 'running';
      renderBatchQueue(run);
      try {
        const payload = await requestExtraction(item.url);
        if (!isCurrentBatchRun(run)) {
          return;
        }
        if (payload) {
          item.state = 'success';
          renderResults(payload);
        } else {
          item.state = 'error';
        }
      } catch (error) {
        if (!isCurrentBatchRun(run)) {
          return;
        }
        item.state = 'error';
        item.errorMessage = error?.code && Object.hasOwn(ERROR_MESSAGES, error.code)
          ? ERROR_MESSAGES[error.code]
          : '目前無法分析此內容。';
      }
      renderBatchQueue(run);
      if (run.stopped) {
        stopPendingBatchItems(run);
        break;
      }
    }
  } finally {
    setAnalysisLoading(false);
    if (activeBatchRun === run) {
      activeBatchRun = null;
      stopBatchButton.hidden = true;
      updateExtractionControls();
    }
  }
}

/** 停止目前批次中尚未開始的項目，並讓執行中的請求正常完成。 */
function stopBatch() {
  if (!activeBatchRun) {
    return;
  }
  activeBatchRun.stopped = true;
  stopBatchButton.disabled = true;
  stopPendingBatchItems(activeBatchRun);
}

/** Update the inline status region without exposing raw API details. */
function setStatus(message, state = 'info', canReanalyze = false) {
  status.replaceChildren();
  status.dataset.state = state;
  status.hidden = false;

  const messageNode = document.createElement('span');
  messageNode.textContent = message;
  status.append(messageNode);

  if (canReanalyze) {
    const lineBreak = document.createElement('br');
    const recoveryButton = document.createElement('button');
    recoveryButton.type = 'button';
    recoveryButton.className = 're-analyze';
    recoveryButton.textContent = '重新分析';
    recoveryButton.addEventListener('click', reAnalyze);
    status.append(lineBreak, recoveryButton);
  }
}

/** 清除全部結果群組與其預覽及下載工作，供單筆分析取代舊結果使用。 */
function clearResults() {
  viewer.close();
  for (const run of activeDownloadRuns) {
    stopDownloadRun(run);
  }
  cancelPreviewLoading();
  results.hidden = true;
  resultGroups.replaceChildren();
  activeResultGroupIndex = 0;
  updateResultGroupNavigation();
}

/** 依可見結果群組數量更新水平導覽按鈕與目前位置公告；目前組可能改變，順帶同步固定操作列。 */
function updateResultGroupNavigation() {
  const groups = [...resultGroups.querySelectorAll('.result-group')];
  const total = groups.length;
  resultGroupNavigation.hidden = total < 2;
  if (total < 2) {
    resultGroupPosition.textContent = total ? '第 1/1 組' : '';
  } else {
    activeResultGroupIndex = Math.min(Math.max(activeResultGroupIndex, 0), total - 1);
    resultGroupPosition.textContent = `第 ${activeResultGroupIndex + 1}/${total} 組`;
    previousResultGroupButton.disabled = activeResultGroupIndex === 0;
    nextResultGroupButton.disabled = activeResultGroupIndex === total - 1;
  }
  updateQuickActions();
}

/**
 * 依目前群組同步唯一的固定操作列；只鏡像群組既有選取與下載狀態，
 * 不另建下載工作，也刻意不設 live region，公告仍由群組內原有狀態區負責。
 * 列隱藏時若焦點在列內，交還給該組最近操作的卡片控制項，避免焦點掉回 body。
 */
function updateQuickActions() {
  const root = resultGroups.children[activeResultGroupIndex];
  const group = root ? groupsByRoot.get(root) : null;
  const run = group?.downloadRun;
  const selected = group ? group.selectedIndices.size : 0;
  if (!group || results.hidden || !resultsInView || (selected === 0 && !run)) {
    const hadFocus = quickActions.contains(document.activeElement);
    quickActions.hidden = true;
    if (hadFocus) {
      const target = group?.lastCardControl?.isConnected
        ? group.lastCardControl
        : group?.root.querySelector('.media-selection');
      target?.focus();
    }
    return;
  }
  const groupNumber = activeResultGroupIndex + 1;
  let progress = `已選 ${selected} / ${group.payload.media.length}`;
  if (run?.mode === 'folder') {
    progress = run.directory
      ? `已儲存 ${run.started} / ${run.total}，失敗 ${run.unavailable}`
      : '正在選擇資料夾';
  } else if (run) {
    progress = `已啟動 ${run.started} / ${run.total}`;
  }
  quickSummary.textContent = `第 ${groupNumber} 組 · ${progress}`;
  quickClear.setAttribute('aria-label', `取消選取，第 ${groupNumber} 組`);
  quickDownload.setAttribute('aria-label', `下載已選項目，第 ${groupNumber} 組`);
  quickStop.setAttribute('aria-label', `停止第 ${groupNumber} 組下載`);
  // 以 aria-disabled 取代 disabled，執行中仍保留鍵盤焦點；實際防重入由 downloadSelectedMedia 負責。
  quickDownload.setAttribute('aria-disabled', String(selected === 0 || Boolean(run)));
  quickStop.setAttribute('aria-disabled', String(group.stopDownloadButton.disabled));
  if (group.stopDownloadButton.hidden && document.activeElement === quickStop) quickDownload.focus();
  quickStop.hidden = group.stopDownloadButton.hidden;
  quickActions.hidden = false;
}

/** 取得固定操作列目前代表的群組；列隱藏或已無結果時回傳 null。 */
function quickActionsGroup() {
  const root = resultGroups.children[activeResultGroupIndex];
  return quickActions.hidden || !root ? null : groupsByRoot.get(root);
}

/** 點擊或鍵盤進入某組時將其設為目前組，並記住最近操作的卡片控制項供焦點還原。 */
function focusResultGroup(event) {
  const root = event.target.closest('.result-group');
  if (!root) return;
  const group = groupsByRoot.get(root);
  if (event.type === 'focusin' && event.target.closest('.media-card')) group.lastCardControl = event.target;
  const index = Array.prototype.indexOf.call(resultGroups.children, root);
  if (index !== activeResultGroupIndex) {
    activeResultGroupIndex = index;
    viewer.close(false);
    updateResultGroupNavigation();
  }
}

/** 捲動至相鄰群組，由軌道 CSS 依使用者動態偏好決定是否平滑。 */
function moveResultGroup(offset) {
  const groups = [...resultGroups.querySelectorAll('.result-group')];
  const nextIndex = activeResultGroupIndex + offset;
  if (nextIndex < 0 || nextIndex >= groups.length) {
    return;
  }
  activeResultGroupIndex = nextIndex;
  viewer.close();
  groups[activeResultGroupIndex].scrollIntoView({ block: 'nearest', inline: 'start' });
  updateResultGroupNavigation();
}

/** 依水平捲動後最接近軌道起點的群組更新位置摘要。 */
function syncResultGroupNavigation() {
  const groups = [...resultGroups.querySelectorAll('.result-group')];
  if (groups.length < 2) {
    return;
  }
  const trackLeft = resultGroups.getBoundingClientRect().left;
  const previousIndex = activeResultGroupIndex;
  activeResultGroupIndex = groups.reduce((nearestIndex, group, index) => (
    Math.abs(group.getBoundingClientRect().left - trackLeft)
      < Math.abs(groups[nearestIndex].getBoundingClientRect().left - trackLeft)
      ? index
      : nearestIndex
  ), 0);
  if (previousIndex !== activeResultGroupIndex) viewer.close();
  updateResultGroupNavigation();
}

/** Cancel all preview work belonging to the currently displayed result. */
function cancelPreviewLoading() {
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
function invalidateGroupPreviews(group) {
  group.generation += 1;
  previewQueue = previewQueue.filter(entry => entry.group !== group);
  if (activePreview?.group === group) {
    activePreview.image.removeAttribute('src');
    activePreview = null;
  }
}

/** 將有效媒體秒數格式化為 MM:SS 或 HH:MM:SS。 */
function formatDuration(duration) {
  if (!Number.isFinite(duration) || duration < 0) {
    return '';
  }
  const totalSeconds = Math.round(duration);
  const totalHours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const seconds = String(totalSeconds % 60).padStart(2, '0');
  if (totalHours > 0) {
    return `${String(totalHours).padStart(2, '0')}:${String(minutes).padStart(2, '0')}:${seconds}`;
  }
  return `${String(minutes).padStart(2, '0')}:${seconds}`;
}

/** Build safe metadata text for one media card. */
function formatMediaMeta(media) {
  const values = [];
  if (media.width && media.height) {
    values.push(`${media.width} x ${media.height}`);
  }
  const duration = formatDuration(media.duration);
  if (duration) {
    values.push(duration);
  }
  return values.length ? values.join(' / ') : '直接串流檔案';
}

/** 從正規化檔名取得安全且可顯示的副檔名格式。 */
function mediaFormat(filename) {
  const extension = filename.split('.').pop();
  return extension && /^[a-z0-9]+$/i.test(extension) ? extension.toUpperCase() : '';
}

/** 建立只包含有效 application-owned 資訊的結構化媒體 metadata；檔名由卡片單一節點呈現，不在此重複。 */
function createMediaMetadata(media, index, payload) {
  const list = document.createElement('dl');
  list.className = 'media-metadata';
  const addRow = (label, value) => {
    if (!value) return;
    const term = document.createElement('dt');
    const detail = document.createElement('dd');
    term.textContent = label;
    detail.textContent = value;
    list.append(term, detail);
  };
  addRow('項目', String(index + 1));
  addRow('類型', media.media_type === 'video' ? '影片' : '圖片');
  addRow('格式', mediaFormat(media.filename));
  if (Number.isFinite(media.width) && media.width > 0 && Number.isFinite(media.height) && media.height > 0) {
    addRow('尺寸', `${media.width} × ${media.height}`);
  }
  addRow('長度', formatDuration(media.duration));
  addRow('平台', payload.platform === 'instagram' ? 'Instagram' : payload.platform === 'x' ? 'X' : '');
  addRow('作者', payload.author);
  return list;
}

/** 複製正規化檔名，以獨立狀態回饋結果並重設同一卡片的清理期限。 */
async function copyFilename(filename, button) {
  const feedback = button.nextElementSibling;
  let message = '已複製檔名';
  try {
    await navigator.clipboard.writeText(filename);
  } catch (_error) {
    message = '無法複製檔名';
  }
  const previous = copyFeedbackStates.get(button);
  window.clearTimeout(previous?.timer);
  if (message === previous?.message) message += '\u00a0';
  feedback.textContent = message;
  /** 清除卡片回饋，保留固定名稱及鍵盤焦點。 */
  const timer = window.setTimeout(() => {
    feedback.textContent = '';
  }, 2000);
  copyFeedbackStates.set(button, { message, timer });
}

/** Create a local visual fallback for media without a raster preview. */
function createFallbackTile(media) {
  const fallback = document.createElement('div');
  fallback.className = 'fallback-tile';
  const text = document.createElement('div');
  const title = document.createElement('strong');
  title.textContent = media.media_type === 'video' ? '影片' : '媒體';
  const detail = document.createElement('span');
  detail.textContent = '找不到預覽。請下載原始檔案。';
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

/** 只替換失敗預覽，保留同卡片的選取控制、焦點與媒體資訊。 */
function replacePreviewWithFallback(entry) {
  if (!isCurrentPreviewEntry(entry)) {
    return;
  }
  entry.image.replaceWith(createFallbackTile({ media_type: entry.mediaType }));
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

/** Finish one preview attempt and advance the bounded queue. */
function completePreviewAttempt(entry, loaded) {
  if (!isCurrentPreviewEntry(entry)) {
    return;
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
function pumpPreviewQueue() {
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
 * 建立來源順序卡片，讓選取與操作依項目及群組編號命名。
 * 資訊放在預覽下方避免遮圖；縮圖點擊沿用檢視按鈕作為入口與焦點返回點，
 * 刻意不讓縮圖成為第二個 Tab 停靠點，鍵盤使用者仍走可見的「檢視」按鈕。
 */
function renderMediaCard(group, media, index, groupNumber) {
  const card = document.createElement('article');
  card.className = 'media-card';

  const visual = document.createElement('div');
  visual.className = 'media-visual';
  if (media.preview_url === LOCAL_PREVIEW_URL) {
    const image = document.createElement('img');
    image.src = LOCAL_PREVIEW_URL;
    image.alt = `${media.media_type === 'video' ? '影片' : '圖片'} ${index + 1} 預覽`;
    image.dataset.mediaType = media.media_type;
    visual.append(image);
  } else if (media.preview_url) {
    const image = document.createElement('img');
    image.alt = `${media.media_type === 'video' ? '影片' : '圖片'} ${index + 1} 預覽`;
    image.dataset.mediaType = media.media_type;
    visual.append(image);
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
  } else {
    visual.append(createFallbackTile(media));
  }

  const selectionLabel = document.createElement('label');
  selectionLabel.className = 'media-selection-label';
  const selection = document.createElement('input');
  selection.type = 'checkbox';
  selection.className = 'media-selection';
  selection.dataset.mediaIndex = String(index);
  selection.addEventListener('change', () => {
    if (selection.checked) {
      group.selectedIndices.add(index);
    } else {
      group.selectedIndices.delete(index);
    }
    updateSelectionUi(group);
  });
  const selectionGroup = document.createElement('span');
  selectionGroup.className = 'visually-hidden';
  selectionGroup.textContent = ` 第 ${groupNumber} 組`;
  selectionLabel.append(selection, document.createTextNode(`選取項目 ${String(index + 1).padStart(2, '0')}`), selectionGroup);
  visual.append(selectionLabel);

  const body = document.createElement('div');
  body.className = 'media-body';
  const fileRow = document.createElement('div');
  fileRow.className = 'media-file-row';
  const filename = document.createElement('p');
  filename.className = 'media-filename';
  filename.textContent = media.filename;
  const copyButton = document.createElement('button');
  copyButton.type = 'button';
  copyButton.className = 'copy-filename';
  copyButton.textContent = '複製檔名';
  copyButton.setAttribute('aria-label', `複製檔名，項目 ${String(index + 1).padStart(2, '0')}，第 ${groupNumber} 組`);
  copyButton.addEventListener('click', () => copyFilename(media.filename, copyButton));
  const copyFeedback = document.createElement('p');
  copyFeedback.className = 'copy-feedback';
  copyFeedback.setAttribute('role', 'status');
  const downloadButton = document.createElement('button');
  downloadButton.type = 'button';
  downloadButton.className = 'download-action';
  downloadButton.textContent = '下載';
  downloadButton.setAttribute('aria-label', `下載項目 ${String(index + 1).padStart(2, '0')}，第 ${groupNumber} 組`);
  downloadButton.addEventListener('click', () => downloadMedia(group, media, downloadButton));
  const viewButton = document.createElement('button');
  viewButton.type = 'button';
  viewButton.className = 'media-view';
  viewButton.textContent = '檢視';
  viewButton.setAttribute('aria-label', `檢視項目 ${String(index + 1).padStart(2, '0')}，第 ${groupNumber} 組`);
  viewButton.addEventListener('click', () => viewer.open(group, index, viewButton));
  /** 勾選標籤保留原生切換，其餘縮圖區域等同按下可見的檢視按鈕。 */
  visual.addEventListener('click', event => {
    if (!event.target.closest('.media-selection-label')) viewer.open(group, index, viewButton);
  });
  const actions = document.createElement('div');
  actions.className = 'media-actions';
  actions.append(viewButton, downloadButton);
  fileRow.append(filename, copyButton, copyFeedback);
  body.append(fileRow, createMediaMetadata(media, index, group.payload), actions);
  card.append(visual, body);
  return card;
}

/** 依群組編號命名本地操作區，保留原生控制與進度詳情關聯。 */
function createSelectionToolbar(group, groupNumber) {
  const toolbar = document.createElement('div');
  toolbar.className = 'selection-toolbar';
  toolbar.setAttribute('role', 'group');
  toolbar.setAttribute('aria-label', `媒體選取操作，第 ${groupNumber} 組`);
  const actions = [
    ['全選', () => true],
    ['取消全選', () => false],
    ['只選圖片', media => media.media_type === 'image'],
    ['只選影片', media => media.media_type === 'video'],
  ];
  for (const [label, action] of actions) {
    const actionButton = document.createElement('button');
    actionButton.type = 'button';
    actionButton.textContent = label;
    actionButton.addEventListener('click', () => {
      replaceSelection(group, action);
    });
    toolbar.append(actionButton);
  }
  const summary = document.createElement('p');
  summary.className = 'selection-summary';
  summary.setAttribute('role', 'status');
  summary.setAttribute('aria-live', 'polite');
  const downloadSelected = document.createElement('button');
  downloadSelected.type = 'button';
  downloadSelected.textContent = '下載選取項目';
  downloadSelected.addEventListener('click', () => downloadSelectedMedia(group));
  const downloadSummary = document.createElement('p');
  downloadSummary.className = 'download-summary';
  downloadSummary.setAttribute('role', 'status');
  downloadSummary.setAttribute('aria-live', 'polite');
  const downloadDetail = document.createElement('p');
  downloadDetail.className = 'download-detail';
  downloadDetail.id = `download-detail-${++downloadDetailSequence}`;
  const downloadProgress = document.createElement('progress');
  downloadProgress.className = 'download-progress';
  downloadProgress.max = 100;
  downloadProgress.hidden = true;
  downloadProgress.setAttribute('aria-label', '目前檔案傳輸進度');
  downloadProgress.setAttribute('aria-describedby', downloadDetail.id);
  const stopDownload = document.createElement('button');
  stopDownload.type = 'button';
  stopDownload.textContent = '停止下載';
  stopDownload.hidden = true;
  /** 只停止這個群組目前受控的資料夾下載。 */
  stopDownload.addEventListener('click', () => {
    if (group.downloadRun) {
      stopDownloadRun(group.downloadRun);
      stopDownload.disabled = true;
    }
  });
  toolbar.append(summary, downloadSelected, stopDownload, downloadSummary, downloadDetail, downloadProgress);
  group.selectionSummary = summary;
  group.downloadSelectedButton = downloadSelected;
  group.downloadSummary = downloadSummary;
  group.downloadDetail = downloadDetail;
  group.downloadProgress = downloadProgress;
  group.stopDownloadButton = stopDownload;
  return toolbar;
}

/** 在目標結果群組內公告安全的下載或處理狀態，不影響其他群組。 */
function setGroupStatus(group, message, state = 'info') {
  group.status.textContent = message;
  group.status.dataset.state = state;
}

/** 在目標結果群組內顯示經過對應的安全錯誤，不顯示原始 API 內容。 */
function setGroupError(group, message) {
  group.error.textContent = message;
  group.error.hidden = false;
}

/** 以群組本地的媒體索引集合更新選取控制項狀態，並讓固定操作列跟著反映同一份選取。 */
function updateSelectionUi(group) {
  viewer.sync(group);
  const selected = group.selectedIndices.size;
  group.selectionSummary.textContent = `${selected} / ${group.payload.media.length} 已選取`;
  group.downloadSelectedButton.disabled = selected === 0 || Boolean(group.downloadRun);
  for (const checkbox of group.root.querySelectorAll('.media-selection')) {
    checkbox.checked = group.selectedIndices.has(Number(checkbox.dataset.mediaIndex));
  }
  updateQuickActions();
}

/** 以媒體 predicate 取代單一結果群組的完整選取集合。 */
function replaceSelection(group, predicate) {
  group.selectedIndices = new Set(
    group.payload.media.flatMap((media, index) => (predicate(media) ? [index] : [])),
  );
  updateSelectionUi(group);
}

/** 在不接觸上游媒體 body 的前提下檢查同源下載 token。 */
async function preflightDownload(media, signal) {
  const preflight = await fetch(media.download_url, {
    method: 'HEAD',
    credentials: 'same-origin',
    cache: 'no-store',
    signal,
  });
  if (!preflight.ok) {
    throw await readApiError(preflight);
  }
}

/** 在預檢成功後啟動原生下載；受控批次失效時不再建立連結。 */
async function preflightAndStartDownload(media, run = null) {
  await preflightDownload(media, run?.controller?.signal);
  if (run) {
    assertDownloadActive(run);
  }
  const anchor = document.createElement('a');
  anchor.href = media.download_url;
  anchor.download = media.filename || 'media-file';
  anchor.rel = 'noreferrer';
  document.body.append(anchor);
  anchor.click();
  anchor.remove();
}

/** 在入口一次判斷資料夾選擇、寫入及串流必要能力，不依瀏覽器品牌推測。 */
function supportsFolderDownloads() {
  return window.isSecureContext
    && typeof window.showDirectoryPicker === 'function'
    && typeof window.FileSystemFileHandle?.prototype.createWritable === 'function'
    && typeof window.ReadableStream === 'function'
    && 'body' in Response.prototype
    && Object.getOwnPropertyDescriptor(Response.prototype, 'body')?.get !== undefined
    && typeof window.AbortController === 'function';
}

/** 防止已停止、被替換或脫離頁面的批次繼續產生檔案與更新結果。 */
function assertDownloadActive(run) {
  if (run.stopped || run.group.downloadRun !== run || !run.group.root.isConnected) {
    throw new DOMException('下載已停止', 'AbortError');
  }
}

/** 停止受控網路工作；已交給瀏覽器或已關閉的檔案不會被撤回。 */
function stopDownloadRun(run) {
  run.stopped = true;
  run.controller?.abort();
}

/** 低頻更新單檔傳輸資訊，逐 chunk bytes 不送入 live status 造成重複朗讀。 */
function renderDownloadProgress(run, received, length, force = false) {
  assertDownloadActive(run);
  const now = performance.now();
  if (!force && now - run.lastProgressUpdate < 200) {
    return;
  }
  run.lastProgressUpdate = now;
  const progress = run.group.downloadProgress;
  progress.hidden = false;
  const size = received < 1024 ? `${received} bytes` : `${(received / 1048576).toFixed(2)} MB`;
  let detail = `第 ${run.index + 1} / ${run.total} 個檔案，已接收 ${size}`;
  if (length > 0) {
    const percent = Math.min(100, Math.floor(received / length * 100));
    progress.value = percent;
    detail += ` / ${length} bytes（${percent}%）`;
  } else {
    progress.removeAttribute('value');
  }
  run.group.downloadDetail.textContent = detail;
}

/** 在選定資料夾尋找有界的非覆寫名稱，查詢失敗不當成檔案不存在。 */
async function createDownloadFile(run, filename) {
  const suffixAt = filename.lastIndexOf('.');
  const base = suffixAt > 0 ? filename.slice(0, suffixAt) : filename;
  const extension = suffixAt > 0 ? filename.slice(suffixAt) : '';
  for (let index = 0; index < 1000; index += 1) {
    assertDownloadActive(run);
    const name = index === 0 ? filename : `${base} (${index})${extension}`;
    if (run.names.has(name)) {
      continue;
    }
    let exists = true;
    try {
      await run.directory.getFileHandle(name);
    } catch (error) {
      if (error.name === 'NotFoundError') {
        exists = false;
      } else if (error.name !== 'TypeMismatchError') {
        throw error;
      }
    }
    assertDownloadActive(run);
    if (!exists) {
      run.names.add(name);
      return await run.directory.getFileHandle(name, { create: true });
    }
  }
  throw new Error('無可用檔名');
}

/** 將一個同源媒體逐段寫入檔案；失敗中止未提交內容並釋放串流。 */
async function downloadToFolder(run, media) {
  let reader = null;
  let writable = null;
  let closed = false;
  let ended = false;
  let diskOperation = false;
  try {
    await preflightDownload(media, run.controller.signal);
    assertDownloadActive(run);
    const response = await fetch(media.download_url, {
      credentials: 'same-origin', cache: 'no-store', signal: run.controller.signal,
    });
    if (!response.ok) {
      throw await readApiError(response);
    }
    reader = response.body.getReader();
    assertDownloadActive(run);
    const lengthHeader = response.headers.get('content-length');
    const length = lengthHeader !== null && /^[0-9]+$/.test(lengthHeader)
      && Number.isSafeInteger(Number(lengthHeader)) ? Number(lengthHeader) : null;
    renderDownloadProgress(run, 0, length, true);
    diskOperation = true;
    const file = await createDownloadFile(run, media.filename || 'media-file');
    assertDownloadActive(run);
    writable = await file.createWritable();
    assertDownloadActive(run);
    diskOperation = false;
    let received = 0;
    for (;;) {
      const { done, value } = await reader.read();
      assertDownloadActive(run);
      if (done) {
        ended = true;
        break;
      }
      received += value.byteLength;
      if (length !== null && received > length) {
        throw new Error('媒體長度不符');
      }
      renderDownloadProgress(run, received, length, received === value.byteLength);
      diskOperation = true;
      await writable.write(value);
      assertDownloadActive(run);
      diskOperation = false;
    }
    if (length !== null && received !== length) {
      throw new Error('媒體長度不符');
    }
    renderDownloadProgress(run, received, length, true);
    run.group.downloadDetail.textContent = '正在完成儲存...';
    diskOperation = true;
    await writable.close();
    closed = true;
    // close 成功即已提交；即使此時停止，仍回報本檔成功，由 caller 決定是否繼續。
  } catch (error) {
    run.fatal ||= diskOperation && !run.stopped;
    throw error;
  } finally {
    if (reader) {
      if (!ended) {
        try {
          await reader.cancel();
        } catch (_error) {
          // 已中斷的網路串流可能再次拒絕 cancel，不覆蓋原始失敗。
        }
      }
      reader.releaseLock();
    }
    if (writable && !closed) {
      try {
        await writable.abort();
      } catch (_error) {
        run.fatal = true;
      }
    }
  }
}

/** 依能力選擇資料夾或原生模式，固定快照、來源順序與群組狀態；計數放在 run 上供固定操作列讀取。 */
async function downloadSelectedMedia(group) {
  if (group.downloadRun) {
    return;
  }
  const selectedMedia = group.payload.media.filter((_media, index) => group.selectedIndices.has(index));
  if (selectedMedia.length === 0) {
    return;
  }
  const run = {
    group, stopped: false, fatal: false, names: new Set(), directory: null,
    index: 0, total: selectedMedia.length, lastProgressUpdate: 0, started: 0, unavailable: 0,
    mode: supportsFolderDownloads() ? 'folder' : 'native',
    controller: typeof AbortController === 'function' ? new AbortController() : null,
  };
  group.downloadRun = run;
  activeDownloadRuns.add(run);
  setGroupStatus(group, '');
  group.downloadSummary.dataset.state = 'info';
  updateSelectionUi(group);
  let needsRecovery = false;
  try {
    if (run.mode === 'folder') {
      group.downloadSummary.textContent = '正在選擇資料夾...';
      // 必須在點擊的使用者啟動期間呼叫 picker，不得先 await 預檢。
      run.directory = await window.showDirectoryPicker({ mode: 'readwrite' });
      assertDownloadActive(run);
      group.stopDownloadButton.hidden = false;
      group.stopDownloadButton.disabled = false;
      updateQuickActions();
    }
    for (const [index, media] of selectedMedia.entries()) {
      assertDownloadActive(run);
      run.index = index;
      if (run.directory) {
        group.downloadSummary.textContent = `資料夾模式：已儲存 ${run.started} / ${selectedMedia.length}，失敗 ${run.unavailable}。`;
      }
      try {
        if (run.directory) {
          await downloadToFolder(run, media);
        } else {
          await preflightAndStartDownload(media, run);
        }
        run.started += 1;
        assertDownloadActive(run);
        group.downloadSummary.textContent = run.directory
          ? `已儲存 ${run.started} / ${selectedMedia.length}，失敗 ${run.unavailable}。`
          : `${run.started} / ${selectedMedia.length} 個下載已啟動。`;
        updateQuickActions();
        if (!run.directory) {
          await new Promise(resolve => window.setTimeout(resolve, BATCH_DOWNLOAD_DELAY_MS));
        }
      } catch (error) {
        if (run.stopped) {
          break;
        }
        run.unavailable += 1;
        updateQuickActions();
        needsRecovery ||= error.code === 'token_expired' || error.code === 'token_not_found';
        if (run.fatal) {
          break;
        }
      }
    }
    assertDownloadActive(run);
    const summary = run.directory
      ? `已儲存 ${run.started} / ${selectedMedia.length}，失敗 ${run.unavailable}，未處理 ${selectedMedia.length - run.started - run.unavailable}。${run.unavailable ? '可能留下空白檔案。' : ''}`
      : `${run.started} 個下載已開始，${run.unavailable} 個無法啟動。${selectedMedia.length > 1 ? '瀏覽器可能需要允許多檔下載。' : ''}儲存位置及詢問依瀏覽器設定，實際進度請查看瀏覽器下載。`;
    group.downloadSummary.textContent = summary;
    group.downloadSummary.dataset.state = run.unavailable ? 'error' : 'success';
  } catch (error) {
    if (group.downloadRun === run && group.root.isConnected) {
      group.downloadSummary.textContent = error.name === 'AbortError'
        ? run.directory
          ? `已停止下載。已儲存 ${run.started}，失敗 ${run.unavailable}，未處理 ${selectedMedia.length - run.started - run.unavailable}。可能留下空白檔案。`
          : '已停止下載，未繼續啟動項目。'
        : '無法使用所選資料夾，請檢查瀏覽器權限後重試。';
    }
  } finally {
    activeDownloadRuns.delete(run);
    if (group.downloadRun === run) {
      group.downloadRun = null;
      if (group.root.isConnected) {
        if (needsRecovery) {
          offerGroupRecovery(group);
        }
        group.stopDownloadButton.hidden = true;
        group.downloadProgress.hidden = true;
        group.downloadDetail.textContent = '';
        updateSelectionUi(group);
      }
    }
  }
}

/** 依結果群組編號命名安全 token 復原操作，不更動復原流程。 */
function offerGroupRecovery(group) {
  group.recovery.replaceChildren();
  const message = document.createElement('p');
  message.textContent = '部分下載參照已不可用。';
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 're-analyze';
  button.textContent = '重新分析此項';
  const groupNumber = Array.from(resultGroups.children).indexOf(group.root) + 1;
  button.setAttribute('aria-label', `重新分析此項，第 ${groupNumber} 組`);
  button.addEventListener('click', () => reAnalyzeGroup(group, button));
  group.recovery.append(message, button);
}

/** 原地重新分析群組，成功重建時只復原仍屬該群組的鍵盤定位。 */
async function reAnalyzeGroup(group, recoveryButton) {
  if (activeExtraction || activeBatchRun) {
    return;
  }
  viewer.invalidate(group);
  const focusOrigin = document.activeElement;
  const recoveryGeneration = ++group.recoveryGeneration;
  recoveryButton.disabled = true;
  setGroupStatus(group, '正在重新分析此項...', 'loading');
  try {
    const payload = await requestExtraction(group.payload.post_url);
    if (!payload || group.recoveryGeneration !== recoveryGeneration) {
      return;
    }
    const restoreFocus = group.root.contains(document.activeElement)
      || (document.activeElement === document.body && group.root.contains(focusOrigin));
    replaceResultGroup(group, payload);
    if (restoreFocus) {
      const heading = group.root.querySelector('.results-heading h2');
      heading.tabIndex = -1;
      heading.focus();
    }
    setStatus('準備就緒，請選擇個別下載。', 'success');
  } catch (error) {
    if (group.recoveryGeneration === recoveryGeneration) {
      setGroupStatus(group, '重新分析失敗。', 'error');
      setGroupError(group, error.message || '目前無法分析此內容。');
      setStatus(error.message || '目前無法分析此內容。', 'error');
    }
  }
}

/** 原地替換指定結果群組的 payload、選取狀態與 preview generation。 */
function replaceResultGroup(group, payload) {
  renderResults(payload, false, group);
}

/** 建立或原地更新一個獨立結果群組，並選擇性保留單筆流程的既有 DOM ID。 */
function renderResults(payload, isSingleResult = false, existingGroup = null) {
  if (existingGroup) viewer.invalidate(existingGroup);
  const root = existingGroup?.root || document.createElement('section');
  const group = existingGroup || {
    selectedIndices: new Set(),
    root,
    generation: 0,
    recoveryGeneration: 0,
  };
  groupsByRoot.set(root, group);
  if (existingGroup) {
    if (group.downloadRun) {
      stopDownloadRun(group.downloadRun);
      group.downloadRun = null;
    }
    invalidateGroupPreviews(group);
  }
  group.payload = payload;
  group.selectedIndices = new Set();
  root.className = 'result-group';
  root.replaceChildren();
  const heading = document.createElement('div');
  heading.className = 'results-heading';
  const details = document.createElement('div');
  const kicker = document.createElement('div');
  kicker.className = 'section-kicker';
  kicker.textContent = '02 / 結果';
  const platformLabel = document.createElement('p');
  platformLabel.className = 'eyebrow';
  platformLabel.textContent = payload.platform === 'instagram' ? 'Instagram 內容' : 'X 狀態貼文';
  const title = document.createElement('h2');
  title.textContent = '找到的媒體';
  const postDescription = document.createElement('p');
  postDescription.className = 'post-description';
  postDescription.textContent = payload.description || payload.author || '來源內容';
  const sourceLink = document.createElement('a');
  sourceLink.className = 'source-link';
  sourceLink.target = '_blank';
  sourceLink.rel = 'noreferrer noopener';
  sourceLink.textContent = '開啟原始內容（新分頁）';
  const groupNumber = existingGroup
    ? Array.from(resultGroups.children).indexOf(root) + 1
    : resultGroups.children.length + 1;
  const headingGroup = document.createElement('span');
  headingGroup.className = 'visually-hidden';
  headingGroup.textContent = ` 第 ${groupNumber} 組`;
  title.append(headingGroup);
  sourceLink.setAttribute('aria-label', `${sourceLink.textContent}，第 ${groupNumber} 組`);
  sourceLink.href = payload.post_url;
  const resultsSummary = document.createElement('p');
  resultsSummary.className = 'results-summary';
  resultsSummary.textContent = `${payload.media.length} 個媒體項目已準備就緒`;
  const unavailableWarning = document.createElement('p');
  unavailableWarning.className = 'warning';
  unavailableWarning.setAttribute('role', 'status');
  const mediaGrid = document.createElement('div');
  mediaGrid.className = 'media-grid';
  if (isSingleResult) {
    platformLabel.id = 'platform-label';
    postDescription.id = 'post-description';
    sourceLink.id = 'source-link';
    resultsSummary.id = 'results-summary';
    unavailableWarning.id = 'unavailable-warning';
    mediaGrid.id = 'media-grid';
  }
  details.append(kicker, platformLabel, title, postDescription);
  heading.append(details, sourceLink);
  const toolbar = createSelectionToolbar(group, groupNumber);
  const recovery = document.createElement('div');
  recovery.className = 'group-recovery';
  const groupStatus = document.createElement('p');
  groupStatus.className = 'group-status';
  groupStatus.setAttribute('role', 'status');
  groupStatus.setAttribute('aria-live', 'polite');
  const groupError = document.createElement('p');
  groupError.className = 'group-error';
  groupError.setAttribute('role', 'status');
  groupError.setAttribute('aria-live', 'polite');
  groupError.hidden = true;
  group.recovery = recovery;
  group.status = groupStatus;
  group.error = groupError;
  mediaGrid.replaceChildren(...payload.media.map((media, index) => renderMediaCard(group, media, index, groupNumber)));
  root.append(heading, resultsSummary, toolbar, recovery, groupStatus, groupError, unavailableWarning, mediaGrid);

  if (payload.unavailable_media_count > 0) {
    unavailableWarning.textContent = `${payload.unavailable_media_count} 個媒體項目無法轉換為可直接下載的檔案。`;
  } else {
    unavailableWarning.hidden = true;
  }
  if (!existingGroup) {
    resultGroups.append(root);
  }
  results.hidden = false;
  updateResultGroupNavigation();
  updateSelectionUi(group);
  pumpPreviewQueue();
  return group;
}

/** 將穩定 API error code 轉為固定安全的瀏覽器錯誤訊息。 */
async function readApiError(response) {
  let payload = {};
  try {
    payload = await response.json();
  } catch (_error) {
    payload = {};
  }
  const code = response.headers.get('x-sns-error-code') || payload.code || 'request_failed';
  const error = new Error(
    Object.hasOwn(ERROR_MESSAGES, code) ? ERROR_MESSAGES[code] : '無法完成請求。',
  );
  error.code = code;
  return error;
}

/** 分析目前 URL；批次項目保留既有群組，單筆分析取代全部舊結果。 */
async function analyze(event, preserveResults = false) {
  event?.preventDefault();
  if (activeExtraction || (activeBatchRun && !preserveResults)) {
    return;
  }
  const requestGeneration = ++extractionGeneration;
  submittedUrl = input.value.trim();
  setFieldError(input, singleInputError, '');
  if (!preserveResults) {
    clearResults();
  }
  setStatus('正在分析內容...', 'loading');
  setAnalysisLoading(true);
  try {
    const payload = await requestExtraction(submittedUrl);
    if (!payload) {
      return;
    }
    if (requestGeneration !== extractionGeneration) {
      return;
    }
    renderResults(payload, !preserveResults);
    setStatus('準備就緒，請選擇個別下載。', 'success');
  } catch (error) {
    if (requestGeneration !== extractionGeneration) {
      return;
    }
    const canReanalyze = error.code === 'token_expired' || error.code === 'token_not_found';
    setStatus(error.message || '目前無法分析此內容。', 'error', canReanalyze);
    if ((error.code === 'invalid_url' || error.code === 'unsupported_url')
      && !input.disabled && input.value.trim() === submittedUrl) {
      setFieldError(input, singleInputError, ERROR_MESSAGES[error.code]);
      input.focus();
    }
  } finally {
    setAnalysisLoading(false);
  }
}

/** Download a token-bound file and recover expired references inline. */
async function downloadMedia(group, media, downloadButton) {
  downloadButton.disabled = true;
  setGroupStatus(group, '正在啟動下載...', 'loading');
  try {
    await preflightAndStartDownload(media);
    setGroupStatus(group, '已開始下載。', 'success');
    setStatus('已開始下載。', 'success');
  } catch (error) {
    const canReanalyze = error.code === 'token_expired' || error.code === 'token_not_found';
    if (canReanalyze) {
      setGroupStatus(group, '無法啟動下載。', 'error');
      setGroupError(group, error.message || '無法完成下載。');
      setStatus(error.message || '無法完成下載。', 'error');
      offerGroupRecovery(group);
    } else {
      setGroupStatus(group, '無法啟動下載。', 'error');
      setGroupError(group, error.message || '無法完成下載。');
      setStatus(error.message || '無法完成下載。', 'error');
    }
  } finally {
    downloadButton.disabled = false;
  }
}

/** Re-submit the last URL after a token recovery action. */
function reAnalyze() {
  input.value = submittedUrl;
  form.requestSubmit();
}

/** 原生 constraints 拒絕提交時補上固定提示，聚焦仍交給瀏覽器。 */
input.addEventListener('invalid', () => {
  setFieldError(input, singleInputError, input.validity.valueMissing
    ? '請輸入內容 URL。'
    : '請輸入完整的內容 URL，例如 https://x.com/creator/status/1。');
});
/** 只清除已修正的錯誤，不在首次輸入或每次按鍵時新增錯誤公告。 */
input.addEventListener('input', () => {
  if (input.validity.valid) setFieldError(input, singleInputError, '');
});
/** 批次輸入有效後清除欄位錯誤，仍需使用者明確啟動分析。 */
batchInput.addEventListener('input', () => {
  if (!batchInputError.hidden && !parseBatchUrls(batchInput.value).error) {
    setFieldError(batchInput, batchInputError, '');
  }
});
form.addEventListener('submit', analyze);
singleModeButton.addEventListener('click', () => setAnalysisMode('single'));
batchModeButton.addEventListener('click', () => setAnalysisMode('batch'));
batchButton.addEventListener('click', analyzeBatch);
stopBatchButton.addEventListener('click', stopBatch);
previousResultGroupButton.addEventListener('click', () => moveResultGroup(-1));
nextResultGroupButton.addEventListener('click', () => moveResultGroup(1));
// 支援時只在橫向捲動結束後校準目前組，避免平滑捲動中途的位置覆寫點擊／焦點已指定的組並誤關檢視器。
resultGroups.addEventListener('onscrollend' in window ? 'scrollend' : 'scroll', syncResultGroupNavigation);
resultGroups.addEventListener('focusin', focusResultGroup);
resultGroups.addEventListener('pointerdown', focusResultGroup);
quickClear.addEventListener('click', () => {
  const group = quickActionsGroup();
  if (group) replaceSelection(group, () => false);
});
quickDownload.addEventListener('click', () => {
  const group = quickActionsGroup();
  if (group) downloadSelectedMedia(group);
});
/** 停止沿用群組原有入口，確保停用狀態與摘要只有一個來源。 */
quickStop.addEventListener('click', () => {
  quickActionsGroup()?.stopDownloadButton.click();
  updateQuickActions();
});
/** 離開結果區時停用固定列，回到結果區再依目前組顯示。 */
new IntersectionObserver(([entry]) => {
  resultsInView = entry.isIntersecting;
  updateQuickActions();
}).observe(results);
/**
 * 依實際列高保留頁尾與捲動間距，讓末張卡片與焦點不被固定列遮住；
 * 列出現或變高時若剛好蓋住目前焦點，依 scroll-padding 把焦點捲到列上方。
 */
new ResizeObserver(() => {
  document.documentElement.style.setProperty('--quick-actions-height', `${quickActions.offsetHeight}px`);
  const focused = document.activeElement;
  if (!quickActions.hidden && results.contains(focused) && !quickActions.contains(focused)
    && focused.getBoundingClientRect().bottom > quickActions.getBoundingClientRect().top) {
    focused.scrollIntoView({ block: 'nearest' });
  }
}).observe(quickActions);

/** 頁面離開時取消受控下載，不保證背景或跨重載持續執行。 */
window.addEventListener('pagehide', () => {
  viewer.close(false);
  for (const run of activeDownloadRuns) {
    stopDownloadRun(run);
  }
});
const bookmarklet = buildBookmarklet(location.origin + location.pathname);
document.querySelector('#bookmarklet-link').href = bookmarklet;
document.querySelector('#bookmarklet-code').value = bookmarklet;
if (sourceEntry.kind === 'valid') {
  input.value = sourceEntry.source;
  setStatus('已帶入來源網址，請確認後按「分析」。');
} else if (sourceEntry.kind === 'invalid') {
  setStatus('無法帶入來源網址，請手動貼上支援的 Instagram 或 X 內容 URL。', 'error');
}
