import { createMediaViewer } from './viewer.js';
import { buildBookmarklet, consumeSourceFragment } from './bookmarklet.js';
import { createAnalysisQueue } from './analysis-queue.js';
import { createDownloads } from './downloads.js';
import {
  cancelPreviewLoading, createFallbackTile, invalidateGroupPreviews, pumpPreviewQueue, queuePreview,
} from './preview.js';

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
const queueHeading = document.querySelector('#queue-heading');
const retryFailedButton = document.querySelector('#retry-failed-button');
const status = document.querySelector('#status');
const results = document.querySelector('#results');
const resultGroups = document.querySelector('#result-groups');
const resultGroupNavigation = document.querySelector('#result-group-navigation');
const previousResultGroupButton = document.querySelector('#previous-result-group');
const nextResultGroupButton = document.querySelector('#next-result-group');
const resultGroupPosition = document.querySelector('#result-group-position');
const analysisWorkbench = document.querySelector('.analysis-workbench');
const analysisLoading = document.querySelector('#analysis-loading');
const singlePasteButton = document.querySelector('#paste-single');
const batchPasteButton = document.querySelector('#paste-batch');
const tidyButton = document.querySelector('#tidy-batch');
const singleTypeHint = document.querySelector('#url-type-hint');
const batchSummary = document.querySelector('#batch-summary');
const multilinePrompt = document.querySelector('#multiline-prompt');
const multilineMessage = document.querySelector('#multiline-message');
const multilineError = document.querySelector('#multiline-error');
const multilineConfirm = document.querySelector('#multiline-confirm');
const multilineCancel = document.querySelector('#multiline-cancel');
const clearWorkspaceButton = document.querySelector('#clear-workspace');
const themeSelect = document.querySelector('#theme-select');
const densitySelect = document.querySelector('#density-select');
const quickActions = document.querySelector('#quick-actions');
const quickSummary = document.querySelector('#quick-actions-summary');
const quickClear = document.querySelector('#quick-clear');
const quickStop = document.querySelector('#quick-stop');
const quickDownload = document.querySelector('#quick-download');
const LOCAL_PREVIEW_URL = '/placeholder.svg';
const MAX_BATCH_URLS = 5;
let submittedUrl = '';
let activeExtraction = null;
let activeResultGroupIndex = 0;
const copyFeedbackStates = new WeakMap();
const groupsByRoot = new WeakMap();
let resultsInView = false;
let pendingMultiline = [];
let downloadDetailSequence = 0;
// 分析回應的本機預估截止時間；以 payload 物件為鍵，不寫入伺服器資料本身。
const payloadDeadlines = new WeakMap();
// 全頁唯一的期限更新排程；沒有任何需要更新的群組時清除。
let expiryTimer = null;
const analysisQueue = createAnalysisQueue({
  elements: { status, queueStatus, queueProgress, queueItems, retryFailedButton, stopBatchButton, resultGroups },
  isExtracting: () => activeExtraction !== null,
  requestExtraction, renderResults, showResultGroup, setStatus, setAnalysisLoading, updateExtractionControls,
  extractionMessage,
});
const {
  preflightAndStartDownload, downloadSelectedMedia, stopDownloadRun, unprocessedIndices, renderReselectButton,
  stopAll: stopAllDownloads, hasActive: hasActiveDownloads,
} = createDownloads({
  readApiError, setGroupStatus, updateSelectionUi, updateQuickActions, markItemExpired, offerGroupRecovery,
});
const viewer = createMediaViewer({
  /** 使用同一群組選取集合更新所有卡片與摘要。 */
  onSelection(group, index, checked) {
    if (checked) group.selectedIndices.add(index);
    else group.selectedIndices.delete(index);
    updateSelectionUi(group);
  },
  /** 沿用群組 recovery，不建立另一套擷取流程。 */
  onRecover: (group, recoveryButton) => reAnalyzeGroup(group, recoveryButton),
  /** 檢視器單檔下載與卡片共用預檢與原生交接；signal 中止後不再建立下載。 */
  onDownload: (group, index, signal) => preflightAndStartDownload(
    group.payload.media[index], signal, () => signal.throwIfAborted()),
  /** 檢視或下載明確回報參照過期時，只標示該項並提供群組復原。 */
  onExpired: (group, index) => markItemExpired(group, index),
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

// 分析流程（單筆、批次與重新分析）共用的固定指引；以錯誤碼選字，不顯示回應原文或瀏覽器例外。
// 限流區分本機與來源平台，認證只請管理者核對而不要求使用者提供 Cookie。
const EXTRACTION_FALLBACK_MESSAGE = '目前無法分析此內容。請確認網址可正常開啟，稍後再重試。';
const EXTRACTION_MESSAGES = {
  ...ERROR_MESSAGES,
  // 時間窗額度與併發上限回傳同一公開碼，文字涵蓋兩者，不從等待秒數推測實際原因。
  local_rate_limited: '本服務的分析請求額度或同時處理數已達上限，請稍候再試。',
  upstream_rate_limited: '來源平台暫時限制存取，請過幾分鐘再重試；連續重試可能延長限制。',
  platform_authentication_failed: '平台驗證工作階段無法使用，請服務管理者核對平台登入設定；本頁不需要也不接受 Cookie。',
  capacity_exceeded: '暫存結果容量已滿，請等先前分析的連結到期釋放後再重新分析。',
  extraction_failed: EXTRACTION_FALLBACK_MESSAGE,
};

/** 依公開錯誤碼取分析指引；沒有錯誤碼（如連線失敗）或未知碼時一律採保守的通用建議。 */
function extractionMessage(error) {
  return Object.hasOwn(EXTRACTION_MESSAGES, error?.code) ? EXTRACTION_MESSAGES[error.code] : EXTRACTION_FALLBACK_MESSAGE;
}

/**
 * 依首次出現順序解析非空白 URL（去頭尾空白後完全相等才算重複），並保留整批驗證錯誤。
 * 另回傳不受上限截斷的唯一清單與重複、空白行計數，供提示與整理共用同一份解析。
 */
function parseBatchUrls(value) {
  const lines = value.split('\n');
  // 結尾換行產生的最後一個空字串不算使用者輸入的空白行。
  if (lines.at(-1) === '') lines.pop();
  const unique = [];
  const seen = new Set();
  let blanks = 0;
  let duplicates = 0;
  for (const line of lines) {
    const url = line.trim();
    if (!url) {
      blanks += 1;
    } else if (seen.has(url)) {
      duplicates += 1;
    } else {
      seen.add(url);
      unique.push(url);
    }
  }
  let error = '';
  if (unique.length === 0) error = '請至少輸入 1 個 URL。';
  else if (unique.length > MAX_BATCH_URLS) error = '最多只能分析 5 個 URL。';
  return { urls: error ? [] : unique, unique, blanks, duplicates, error };
}

/** 依 HTTPS 主機與路徑辨識常見支援類型；只作提示，不取代伺服器驗證或作為授權依據。 */
function urlKind(value) {
  const url = URL.parse(value);
  if (!url || url.protocol !== 'https:') return '';
  const host = url.hostname.toLowerCase().replace(/^(www|m|mobile)\./, '');
  const [first, second, third] = url.pathname.split('/').filter(Boolean);
  if (host === 'instagram.com') {
    if (first === 'p' && second) return 'Instagram 貼文';
    if (first === 'reel' && second) return 'Instagram Reel';
    if (first === 'stories' && second && /^\d+$/.test(third || '')) return '單則 Story';
    if (first === 'stories' && second && !third) return 'Story 清單';
  }
  if ((host === 'x.com' || host === 'twitter.com') && first && second === 'status'
    && /^\d+$/.test(third || '')) {
    return 'X 狀態貼文';
  }
  return '';
}

/** 依目前草稿更新單筆類型、批次數量摘要與整理按鈕；只描述內容，不公告也不阻擋提交。 */
function updateInputHints() {
  const single = input.value.trim();
  const kind = urlKind(single);
  singleTypeHint.textContent = !single ? ''
    : kind ? `類型：${kind}` : '無法辨識類型，仍可送出，由服務驗證。';
  const parsed = parseBatchUrls(batchInput.value);
  const notes = [];
  if (parsed.duplicates) notes.push(`${parsed.duplicates} 個重複`);
  if (parsed.blanks) notes.push(`${parsed.blanks} 行空白`);
  const kinds = new Map();
  for (const url of parsed.unique) {
    const label = urlKind(url) || '無法辨識';
    kinds.set(label, (kinds.get(label) || 0) + 1);
  }
  let summary = parsed.unique.length || notes.length ? `${parsed.unique.length} 個網址` : '';
  if (notes.length) summary += `（${notes.join('、')}）`;
  if (kinds.size) summary += ` · ${[...kinds].map(([label, count]) => `${label} ${count}`).join('、')}`;
  if (parsed.unique.length > MAX_BATCH_URLS) summary += '。超過 5 個不重複網址，請刪減後再分析。';
  batchSummary.textContent = summary;
  tidyButton.disabled = !(parsed.duplicates || parsed.blanks);
}

/** 將多行文字拆成去頭尾空白的非空行，保留原順序，不在此去重或截斷。 */
function pastedLines(text) {
  return text.split(/\r?\n|\r/).map(line => line.trim()).filter(Boolean);
}

/** 把網址行附加到既有批次草稿尾端，不改動草稿原有內容。 */
function appendToBatchDraft(lines) {
  const draft = batchInput.value.trimEnd();
  return draft ? `${draft}\n${lines.join('\n')}` : lines.join('\n');
}

/** 多行內容進入單筆欄時暫存並詢問，取消前不改動任何草稿。 */
function offerMultilineTransfer(lines) {
  pendingMultiline = lines;
  multilineMessage.textContent = `偵測到 ${lines.length} 個網址。要切換到批次分析，並附加到批次草稿嗎？`;
  multilineError.hidden = true;
  multilineError.textContent = '';
  multilinePrompt.hidden = false;
}

/** 關閉多行轉入提示並捨棄暫存內容，兩份草稿維持原樣。 */
function closeMultilinePrompt() {
  pendingMultiline = [];
  multilinePrompt.hidden = true;
  multilineMessage.textContent = '';
}

/**
 * 只在使用者按下貼上按鈕時讀取剪貼簿；拒絕或不支援時保留草稿並請使用者手動貼上。
 * 超過欄位容量時提示修正，不讓文字被截斷。
 */
async function pasteFromClipboard(target) {
  let text = '';
  try {
    text = await navigator.clipboard.readText();
  } catch (_error) {
    setStatus('無法讀取剪貼簿，請在欄位中手動貼上（Ctrl／Cmd + V）。');
    return;
  }
  const lines = pastedLines(text);
  if (lines.length === 0) {
    setStatus('剪貼簿沒有可貼上的文字。');
    return;
  }
  if (target === input && lines.length > 1) {
    offerMultilineTransfer(lines);
    return;
  }
  const value = target === input ? lines[0] : appendToBatchDraft(lines);
  if (value.length > target.maxLength) {
    setFieldError(target, target === input ? singleInputError : batchInputError,
      `內容超過${target === input ? '' : '批次'}欄位上限（${target.maxLength} 字元），請刪減後再貼上。`);
    target.focus();
    return;
  }
  target.value = value;
  target.dispatchEvent(new Event('input'));
  target.focus();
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

/** 依目前 extraction 與 batch 狀態，統一鎖定或恢復可啟動分析的控制項；提前重新分析另受本組下載鎖定。 */
function updateExtractionControls() {
  const locked = activeExtraction !== null || analysisQueue.active !== null;
  button.disabled = locked;
  batchButton.disabled = locked;
  retryFailedButton.disabled = locked;
  for (const recoveryButton of document.querySelectorAll(
    '.group-recovery .re-analyze, #queue-items [data-action="retry"]')) {
    // 提前重新分析另受本組下載鎖定；其餘入口只看分析狀態。
    const group = recoveryButton.dataset.proactive && groupsByRoot.get(recoveryButton.closest('.result-group'));
    recoveryButton.disabled = locked || Boolean(group?.downloadRun);
  }
}

/** 切換分析工作台的骨架與可存取忙碌狀態。 */
function setAnalysisLoading(loading) {
  analysisWorkbench.setAttribute('aria-busy', String(loading));
  analysisLoading.setAttribute('aria-live', analysisQueue.active ? 'off' : 'polite');
  analysisLoading.hidden = !loading;
}

/** 從佇列成功列定位到對應群組：設為目前組並聚焦標題，不重新分析；平滑捲動遵守減少動態偏好。 */
function showResultGroup(group) {
  activeResultGroupIndex = Array.prototype.indexOf.call(resultGroups.children, group.root);
  viewer.close(false);
  const heading = group.root.querySelector('.results-heading h2');
  heading.tabIndex = -1;
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  group.root.scrollIntoView({ block: 'start', inline: 'start', behavior: reduce ? 'auto' : 'smooth' });
  heading.focus({ preventScroll: true });
  updateResultGroupNavigation();
}

/** 群組插入後依 DOM 順序原地更新各群組名稱中的組號，不重建內容以保留選取與傳輸。 */
function renumberResultGroups() {
  Array.prototype.forEach.call(resultGroups.children, (root, index) => {
    const label = `第 ${index + 1} 組`;
    for (const element of root.querySelectorAll('[aria-label]')) {
      element.setAttribute('aria-label', element.getAttribute('aria-label').replace(/第 \d+ 組/, label));
    }
    for (const element of root.querySelectorAll('.visually-hidden')) {
      element.textContent = element.textContent.replace(/第 \d+ 組/, label);
    }
  });
}

/**
 * 依各組本機截止時間重算期限提示並安排單一共用排程。每次都由截止時間重新計算，
 * 不逐秒遞減以免累積誤差；只在群組由先前狀態跨入最後一分鐘或歸零時，於群組狀態區公告一次，
 * 首次顯示不公告。只更新文字，不發請求、不停用下載，也不自動重新分析。
 */
function refreshExpiryNotes() {
  window.clearTimeout(expiryTimer);
  expiryTimer = null;
  const now = Date.now();
  let nextDelay = Infinity;
  for (const root of resultGroups.children) {
    const group = groupsByRoot.get(root);
    if (group?.expiresAt == null) continue;
    const remaining = group.expiresAt - now;
    const state = remaining <= 0 ? 'expired' : remaining <= 60000 ? 'soon' : 'normal';
    group.expiryNote.hidden = false;
    group.expiryNote.dataset.state = state;
    group.expiryNote.textContent = state === 'expired'
      ? '連結可能已失效；若下載失敗，請重新分析此組。'
      : state === 'soon'
        ? '連結預估 1 分鐘內到期，可重新分析此組取得新連結。'
        // 半分鐘取整時邊界取較小值，讓切換點恰好落在排程觸發的時刻。
        : `連結預估約剩 ${Math.max(1, Math.ceil((remaining - 30000) / 60000))} 分鐘。`;
    if (group.expiryState !== null && group.expiryState !== state && state !== 'normal') {
      setGroupStatus(group, state === 'soon' ? '此組連結預估 1 分鐘內到期。' : '此組連結可能已失效。');
    }
    group.expiryState = state;
    // 進入提醒或歸零時提供提前重新分析；已有過期回報的入口則沿用，不覆蓋。
    if (state !== 'normal' && group.recovery.childElementCount === 0) offerGroupRecovery(group, true);
    // 分鐘數四捨五入的切換點與 60 秒門檻都落在 60 秒加 30 秒倍數上，歸零前則直接等到截止。
    if (state === 'normal') nextDelay = Math.min(nextDelay, (remaining - 60000) % 30000 || 30000);
    else if (state === 'soon') nextDelay = Math.min(nextDelay, remaining);
  }
  if (nextDelay !== Infinity) expiryTimer = window.setTimeout(refreshExpiryNotes, nextDelay);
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
    // 收到標頭當下記下本機截止時間；只接受無前導零的 0–3600 十進位整數，其餘一律不顯示估計。
    const receivedAt = Date.now();
    const ttl = response.headers.get('x-sns-media-ttl-seconds');
    const payload = await response.json();
    if (ttl !== null && /^(0|[1-9][0-9]{0,3})$/.test(ttl) && Number(ttl) <= 3600) {
      payloadDeadlines.set(payload, receivedAt + Number(ttl) * 1000);
    }
    return payload;
  } finally {
    if (activeExtraction === request) {
      activeExtraction = null;
      updateExtractionControls();
    }
  }
}

/** 切換單筆或批次輸入面板，並保留另一面板既有文字；未確認的多行轉入提示隨切換捨棄。 */
function setAnalysisMode(mode) {
  const single = mode === 'single';
  closeMultilinePrompt();
  singleModeButton.setAttribute('aria-pressed', String(single));
  batchModeButton.setAttribute('aria-pressed', String(!single));
  singleInputPanel.hidden = !single;
  batchInputPanel.hidden = single;
  input.disabled = !single;
  batchInput.disabled = single;
  (single ? input : batchInput).focus();
}

/** 解析批次欄位並建立新佇列；整批驗證失敗時只標示欄位，不送出任何請求。 */
async function analyzeBatch() {
  if (activeExtraction || analysisQueue.active) {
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
  await analysisQueue.start(parsed.urls);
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

/** 清除全部結果群組與其預覽及下載工作，供單筆分析取代舊結果使用；舊批次的定位與重試入口同時失效。 */
function clearResults() {
  viewer.close();
  // 舊批次的群組即將移除，前往結果與重試入口一併失效。
  analysisQueue.forget();
  stopAllDownloads();
  cancelPreviewLoading();
  results.hidden = true;
  resultGroups.replaceChildren();
  // 最後一組移除後停止期限排程。
  refreshExpiryNotes();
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
 * 依目前群組同步唯一的固定操作列；只鏡像群組既有選取、下載與更新中狀態，
 * 不另建下載工作，也刻意不設 live region，公告仍由群組內原有狀態區負責。
 * 列隱藏時若焦點在列內，交還給該組最近操作的卡片控制項，避免焦點掉回 body；
 * 列出現時若蓋住目前焦點，依 scroll-padding 把焦點捲到列上方。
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
  quickDownload.setAttribute('aria-disabled', String(selected === 0 || Boolean(run) || Boolean(group.refreshing)));
  quickStop.setAttribute('aria-disabled', String(group.stopDownloadButton.disabled));
  if (group.stopDownloadButton.hidden && document.activeElement === quickStop) quickDownload.focus();
  quickStop.hidden = group.stopDownloadButton.hidden;
  const appearing = quickActions.hidden;
  quickActions.hidden = false;
  // 只在列出現當下同步校正一次：之後列高變化不再把使用者已捲走的頁面拉回焦點。
  if (appearing) {
    document.documentElement.style.setProperty('--quick-actions-height', `${quickActions.offsetHeight}px`);
    const focused = document.activeElement;
    if (results.contains(focused) && !quickActions.contains(focused)
      && focused.getBoundingClientRect().bottom > quickActions.getBoundingClientRect().top) {
      focused.scrollIntoView({ block: 'nearest' });
    }
  }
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
  // 預覽狀態只依既有資料與佇列結果判斷，不為此另送請求。
  if (media.preview_url === LOCAL_PREVIEW_URL) {
    const image = document.createElement('img');
    image.src = LOCAL_PREVIEW_URL;
    image.alt = `${media.media_type === 'video' ? '影片' : '圖片'} ${index + 1} 預覽`;
    image.dataset.mediaType = media.media_type;
    const note = document.createElement('span');
    note.className = 'preview-note';
    note.textContent = '沒有縮圖';
    visual.dataset.previewState = 'none';
    visual.append(image, note);
  } else if (media.preview_url) {
    visual.dataset.previewState = 'queued';
    const image = document.createElement('img');
    image.alt = `${media.media_type === 'video' ? '影片' : '圖片'} ${index + 1} 預覽`;
    image.dataset.mediaType = media.media_type;
    visual.append(image);
    queuePreview(group, image, visual, media);
  } else {
    visual.dataset.previewState = 'none';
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
  // 逐項結果以一般文字呈現，不設 live region，避免批次中逐項重複朗讀。
  const downloadState = document.createElement('p');
  downloadState.className = 'download-state';
  downloadState.hidden = true;
  body.append(fileRow, createMediaMetadata(media, index, group.payload), downloadState, actions);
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
  const failureBox = document.createElement('div');
  failureBox.className = 'download-failures';
  failureBox.hidden = true;
  const failureTitle = document.createElement('p');
  failureTitle.textContent = '上次選取下載未完成的項目：';
  const failureList = document.createElement('ul');
  const retryFailures = document.createElement('button');
  retryFailures.type = 'button';
  retryFailures.setAttribute('aria-label', `重試失敗項目，第 ${groupNumber} 組`);
  /** 以失敗快照開始新批次，不改動使用者目前的勾選。 */
  retryFailures.addEventListener('click', () => {
    downloadSelectedMedia(group, group.downloadFailures.filter(item => !item.expired).map(item => item.index));
  });
  failureBox.append(failureTitle, failureList, retryFailures);
  const reselect = document.createElement('button');
  reselect.type = 'button';
  reselect.className = 'reselect-unprocessed';
  reselect.hidden = true;
  reselect.setAttribute('aria-label', `選取未處理項目，第 ${groupNumber} 組`);
  /**
   * 只以已中斷及未開始的項目取代本組選取；刻意不啟動下載、不沿用前批資料夾授權，
   * 確定失敗或過期項目另由重試或重新分析處理。訊息只寫入群組狀態區一次。
   */
  reselect.addEventListener('click', () => {
    const indices = unprocessedIndices(group);
    group.selectedIndices = new Set(indices);
    updateSelectionUi(group);
    setGroupStatus(group, `已選取 ${indices.length} 個未處理項目；按「下載選取項目」並重新選擇資料夾才會開始。`);
  });
  toolbar.append(
    summary, downloadSelected, stopDownload, downloadSummary, downloadDetail, downloadProgress, failureBox, reselect,
  );
  group.downloadFailures = [];
  group.failureBox = failureBox;
  group.failureList = failureList;
  group.retryFailuresButton = retryFailures;
  group.reselectButton = reselect;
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

/** 以群組本地的媒體索引集合更新選取控制項狀態，並讓固定操作列跟著反映同一份選取；下載開始與結束時一併更新提前重新分析的鎖定。 */
function updateSelectionUi(group) {
  viewer.sync(group);
  const selected = group.selectedIndices.size;
  group.selectionSummary.textContent = `${selected} / ${group.payload.media.length} 已選取`;
  const blocked = Boolean(group.downloadRun) || Boolean(group.refreshing);
  group.downloadSelectedButton.disabled = selected === 0 || blocked;
  group.retryFailuresButton.disabled = blocked;
  group.reselectButton.disabled = Boolean(group.downloadRun);
  const proactive = group.recovery?.querySelector('.re-analyze[data-proactive]');
  if (proactive) proactive.disabled = blocked || activeExtraction !== null || analysisQueue.active !== null;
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

/**
 * 只在下載或檢視明確回報參照過期時標示該項，不推論其他項目；同時提供群組復原入口。
 * 另記入本版結果的失效索引並刷新重選入口，讓數量與實際重選一致；預估到期或預覽失敗不算證據。
 */
function markItemExpired(group, index) {
  const card = group.root.querySelectorAll('.media-card')[index];
  if (!card) return;
  card.dataset.reference = 'expired';
  group.expiredIndices.add(index);
  // 入口只在批次結算後出現；尚未顯示時不提前打開，結算時會以同一清單計算。
  if (!group.reselectButton.hidden) renderReselectButton(group);
  let note = card.querySelector('.media-state');
  if (!note) {
    note = document.createElement('p');
    note.className = 'media-state';
    card.querySelector('.media-body').prepend(note);
  }
  note.textContent = '下載參照已過期，請重新分析此組。';
  offerGroupRecovery(group);
}

/**
 * 依結果群組編號提供重新分析入口。過期回報沿用原訊息且不需確認；
 * proactive 為期限提示提供的提前入口，訊息由期限提示負責，本組下載中停用，
 * 有選取時先說明成功會清除選取並要求確認，取消則不送請求。
 */
function offerGroupRecovery(group, proactive = false) {
  group.recovery.replaceChildren();
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 're-analyze';
  button.textContent = '重新分析此項';
  const groupNumber = Array.from(resultGroups.children).indexOf(group.root) + 1;
  button.setAttribute('aria-label', `重新分析此項，第 ${groupNumber} 組`);
  if (proactive) button.dataset.proactive = 'true';
  button.disabled = activeExtraction !== null || analysisQueue.active !== null
    || (proactive && Boolean(group.downloadRun));
  button.addEventListener('click', () => {
    if (proactive) {
      if (group.downloadRun) return;
      const selected = group.selectedIndices.size;
      if (selected > 0 && !window.confirm(
        `重新分析成功後會換成新連結，並清除此組目前的 ${selected} 個選取項目；取消或失敗則保留目前結果。確定要重新分析嗎？`)) {
        return;
      }
    }
    reAnalyzeGroup(group, button);
  });
  if (proactive) {
    group.recovery.append(button);
    return;
  }
  const message = document.createElement('p');
  message.textContent = '部分下載參照已不可用。';
  group.recovery.append(message, button);
}

/**
 * 原地重新分析群組，成功重建時只復原仍屬該群組的鍵盤定位。
 * 送出請求前標記本組更新中，期間阻止本組選取下載與失敗重試，避免成功替換時中止稍後啟動的下載；
 * 失敗或未送出時以同一 recoveryGeneration 解除，成功則由重新渲染重設，清空後的舊清理不影響新組。
 */
async function reAnalyzeGroup(group, recoveryButton) {
  if (activeExtraction || analysisQueue.active) {
    return;
  }
  viewer.invalidate(group);
  const focusOrigin = document.activeElement;
  const recoveryGeneration = ++group.recoveryGeneration;
  recoveryButton.disabled = true;
  group.refreshing = true;
  updateSelectionUi(group);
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
      setGroupError(group, extractionMessage(error));
      setStatus(extractionMessage(error), 'error');
    }
  } finally {
    if (group.refreshing && group.recoveryGeneration === recoveryGeneration && group.root.isConnected) {
      group.refreshing = false;
      updateSelectionUi(group);
    }
  }
}

/** 原地替換指定結果群組的 payload、選取狀態與 preview generation。 */
function replaceResultGroup(group, payload) {
  renderResults(payload, false, group);
}

/**
 * 建立或原地更新一個獨立結果群組，並選擇性保留單筆流程的既有 DOM ID。
 * 指定 beforeRoot 時插在該群組之前並更新後續組號，目前組維持同一群組且不跳動畫面。
 */
function renderResults(payload, isSingleResult = false, existingGroup = null, beforeRoot = null) {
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
  // 逐項選取下載結果只屬於這一版結果；原地替換即整份捨棄，更新中狀態也隨新結果解除。
  group.downloadStates = new Map();
  group.refreshing = false;
  group.expiredIndices = new Set();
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
    : beforeRoot
      ? Array.from(resultGroups.children).indexOf(beforeRoot) + 1
      : resultGroups.children.length + 1;
  const headingGroup = document.createElement('span');
  headingGroup.className = 'visually-hidden';
  headingGroup.textContent = ` 第 ${groupNumber} 組`;
  title.append(headingGroup);
  sourceLink.setAttribute('aria-label', `${sourceLink.textContent}，第 ${groupNumber} 組`);
  sourceLink.href = payload.post_url;
  const resultsSummary = document.createElement('p');
  resultsSummary.className = 'results-summary';
  const imageCount = payload.media.filter(media => media.media_type === 'image').length;
  resultsSummary.textContent = `${payload.media.length} 個媒體項目已準備就緒：圖片 ${imageCount}、影片 ${payload.media.length - imageCount}`;
  // 期限提示是一般文字，不設 live region；門檻公告交給群組狀態區。缺少有效標頭時保持隱藏。
  const expiryNote = document.createElement('p');
  expiryNote.className = 'expiry-note';
  expiryNote.hidden = true;
  group.expiryNote = expiryNote;
  group.expiresAt = payloadDeadlines.get(payload) ?? null;
  group.expiryState = null;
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
  root.append(heading, resultsSummary, expiryNote, toolbar, recovery, groupStatus, groupError, unavailableWarning, mediaGrid);

  if (payload.unavailable_media_count > 0) {
    unavailableWarning.textContent = `${payload.unavailable_media_count} 個媒體項目無法轉換為可直接下載的檔案。`;
  } else {
    unavailableWarning.hidden = true;
  }
  if (!existingGroup) {
    const current = resultGroups.children[activeResultGroupIndex];
    resultGroups.insertBefore(root, beforeRoot);
    if (beforeRoot) {
      renumberResultGroups();
      activeResultGroupIndex = Array.from(resultGroups.children).indexOf(current);
      resultGroups.scrollBy({
        left: current.getBoundingClientRect().left - resultGroups.getBoundingClientRect().left,
        behavior: 'instant',
      });
    }
  }
  results.hidden = false;
  updateResultGroupNavigation();
  updateSelectionUi(group);
  refreshExpiryNotes();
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
  if (activeExtraction || (analysisQueue.active && !preserveResults)) {
    return;
  }
  const requestGeneration = analysisQueue.nextGeneration();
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
    if (!analysisQueue.isCurrentGeneration(requestGeneration)) {
      return;
    }
    renderResults(payload, !preserveResults);
    setStatus('準備就緒，請選擇個別下載。', 'success');
  } catch (error) {
    if (!analysisQueue.isCurrentGeneration(requestGeneration)) {
      return;
    }
    const canReanalyze = error.code === 'token_expired' || error.code === 'token_not_found';
    setStatus(extractionMessage(error), 'error', canReanalyze);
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
      markItemExpired(group, group.payload.media.indexOf(media));
    } else {
      setGroupStatus(group, '無法啟動下載。', 'error');
      setGroupError(group, error.message || '無法完成下載。');
      setStatus(error.message || '無法完成下載。', 'error');
    }
  } finally {
    downloadButton.disabled = false;
  }
}

/**
 * 清空兩份草稿、佇列、結果與選取。分析或下載進行中先請使用者確認；確認後讓分析與佇列版本失效、
 * 停止待辦與可控制的資料夾下載。執行中的擷取仍保留全頁互斥直到完成，其晚到結果會被丟棄；
 * 已交給瀏覽器的原生下載無法撤回，因此提醒文字不作此承諾。
 */
function clearWorkspace() {
  const busy = activeExtraction !== null || analysisQueue.active !== null || hasActiveDownloads();
  if (busy && !window.confirm('分析或下載仍在進行。清空會停止尚未開始的分析與可控制的資料夾下載，並丟棄稍後回傳的結果；已交給瀏覽器的下載不會被撤回。確定要清空嗎？')) {
    return;
  }
  analysisQueue.reset();
  clearResults();
  closeMultilinePrompt();
  input.value = '';
  batchInput.value = '';
  setFieldError(input, singleInputError, '');
  setFieldError(batchInput, batchInputError, '');
  updateInputHints();
  setAnalysisLoading(false);
  updateExtractionControls();
  setStatus('已清空工作區。');
  (input.disabled ? batchInput : input).focus();
}

/**
 * 立即在本頁套用外觀或排列偏好，只改根元素屬性，不重建卡片或中斷工作。
 * 本機儲存受阻時只影響下次開頁，目前頁面照常切換。
 */
function savePreference(name, value) {
  document.documentElement.dataset[name] = value;
  try {
    window.localStorage.setItem(`sns-media-list.${name}`, value);
  } catch (_error) {
    // 瀏覽器拒絕本機儲存時只在本頁生效。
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
  updateInputHints();
});
/** 批次輸入有效後清除欄位錯誤，仍需使用者明確啟動分析。 */
batchInput.addEventListener('input', () => {
  if (!batchInputError.hidden && !parseBatchUrls(batchInput.value).error) {
    setFieldError(batchInput, batchInputError, '');
  }
  updateInputHints();
});
/** 單行欄位會吃掉換行，必須在瀏覽器插入前辨識多行並改為詢問；單行過長也不交給原生截斷。 */
input.addEventListener('paste', event => {
  const text = event.clipboardData?.getData('text') ?? '';
  const lines = pastedLines(text);
  if (lines.length > 1) {
    event.preventDefault();
    offerMultilineTransfer(lines);
  } else if (text.trim().length > input.maxLength) {
    event.preventDefault();
    setFieldError(input, singleInputError, `內容超過欄位上限（${input.maxLength} 字元），請刪減後再貼上。`);
  }
});
/** 批次欄位依貼上後的實際長度檢查容量，避免 maxlength 靜默截斷。 */
batchInput.addEventListener('paste', event => {
  const text = event.clipboardData?.getData('text') ?? '';
  const length = batchInput.value.length - (batchInput.selectionEnd - batchInput.selectionStart) + text.length;
  if (length > batchInput.maxLength) {
    event.preventDefault();
    setFieldError(batchInput, batchInputError,
      `內容超過批次欄位上限（${batchInput.maxLength} 字元），請刪減後再貼上。`);
  }
});
/** Ctrl／Cmd + Enter 等同按下開始批次分析；忽略輸入法組字、按住重複與忙碌狀態，普通 Enter 保留換行。 */
batchInput.addEventListener('keydown', event => {
  if (event.key !== 'Enter' || !(event.ctrlKey || event.metaKey)
    || event.isComposing || event.keyCode === 229) {
    return;
  }
  event.preventDefault();
  if (event.repeat || batchButton.disabled) return;
  analyzeBatch();
});
singlePasteButton.addEventListener('click', () => pasteFromClipboard(input));
clearWorkspaceButton.addEventListener('click', clearWorkspace);
themeSelect.value = document.documentElement.dataset.theme;
densitySelect.value = document.documentElement.dataset.density;
themeSelect.addEventListener('change', () => savePreference('theme', themeSelect.value));
densitySelect.addEventListener('change', () => savePreference('density', densitySelect.value));
batchPasteButton.addEventListener('click', () => pasteFromClipboard(batchInput));
/** 整理只移除空白行與重複網址並保留首筆，不截斷超量內容。 */
tidyButton.addEventListener('click', () => {
  batchInput.value = parseBatchUrls(batchInput.value).unique.join('\n');
  batchInput.dispatchEvent(new Event('input'));
  batchInput.focus();
});
/** 確認後才切換並附加；超過容量時保留提示與兩份草稿，請使用者修正。 */
multilineConfirm.addEventListener('click', () => {
  const value = appendToBatchDraft(pendingMultiline);
  if (value.length > batchInput.maxLength) {
    multilineError.textContent = `加入後會超過批次欄位上限（${batchInput.maxLength} 字元），請先刪減批次草稿或改貼較少網址。`;
    multilineError.hidden = false;
    return;
  }
  batchInput.value = value;
  closeMultilinePrompt();
  setAnalysisMode('batch');
  batchInput.dispatchEvent(new Event('input'));
});
multilineCancel.addEventListener('click', () => {
  closeMultilinePrompt();
  input.focus();
});
form.addEventListener('submit', analyze);
singleModeButton.addEventListener('click', () => setAnalysisMode('single'));
batchModeButton.addEventListener('click', () => setAnalysisMode('batch'));
batchButton.addEventListener('click', analyzeBatch);
stopBatchButton.addEventListener('click', () => analysisQueue.stop());
/** 只重試全部失敗列；焦點先移到批次進度標題，避免按鈕隱藏後焦點遺失。 */
retryFailedButton.addEventListener('click', () => {
  queueHeading.focus();
  analysisQueue.retryFailed();
});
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
/** 依實際列高保留頁尾與捲動間距，讓末張卡片與之後的焦點捲動不被固定列遮住。 */
new ResizeObserver(() => {
  document.documentElement.style.setProperty('--quick-actions-height', `${quickActions.offsetHeight}px`);
}).observe(quickActions);

/** 分頁回到前景或自快取恢復時，依截止時間重算期限提示；背景期間的計時器可能被節流。 */
function refreshExpiryOnResume() {
  if (document.visibilityState === 'visible') refreshExpiryNotes();
}
document.addEventListener('visibilitychange', refreshExpiryOnResume);
window.addEventListener('pageshow', refreshExpiryOnResume);

/** 頁面離開時取消受控下載，不保證背景或跨重載持續執行。 */
window.addEventListener('pagehide', () => {
  viewer.close(false);
  stopAllDownloads();
});
const bookmarklet = buildBookmarklet(location.origin + location.pathname);
document.querySelector('#bookmarklet-link').href = bookmarklet;
document.querySelector('#bookmarklet-code').value = bookmarklet;
if (sourceEntry.kind === 'valid') {
  input.value = sourceEntry.source;
  updateInputHints();
  setStatus('已帶入來源網址，請確認後按「分析」。');
} else if (sourceEntry.kind === 'invalid') {
  setStatus('無法帶入來源網址，請手動貼上支援的 Instagram 或 X 內容 URL。', 'error');
}
