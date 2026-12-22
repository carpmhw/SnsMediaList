// 選取下載：預檢、原生交接、資料夾批次、逐項結果、失敗重試、未處理重選與停止。
// 群組畫面更新、過期標示與重新分析入口屬於入口模組，以 createDownloads 的回呼注入，
// 本模組不反向匯入 app.js；資料夾 handle 只存在當批 run 上，批次結束即隨 run 捨棄。
import { downloadToFolder } from './folder-writer.js';

const BATCH_DOWNLOAD_DELAY_MS = 500;

// 卡片上的選取下載結果；原生交付刻意只說交給瀏覽器，不宣稱已儲存。
const DOWNLOAD_STATE_TEXT = {
  pending: '選取下載：未開始',
  running: '選取下載：進行中',
  saved: '選取下載：已儲存',
  started: '選取下載：已交給瀏覽器',
  interrupted: '選取下載：已中斷',
};

// 只列有證據的失敗原因；無法歸類時使用通用訊息，不顯示底層錯誤內容。
const DOWNLOAD_FAILURE_TEXT = {
  expired: '下載參照已過期',
  transfer: '傳輸錯誤',
  permission: '沒有資料夾或檔案權限',
  write: '無法寫入檔案',
  unknown: '無法完成',
};

/**
 * 建立本頁唯一的下載控制器；進行中的批次集合只在此保存，入口以 stopAll／hasActive 操作。
 * 回呼：readApiError 轉換錯誤碼、setGroupStatus 寫群組狀態、updateSelectionUi／updateQuickActions
 * 同步選取與固定列、markItemExpired 標示確認過期、offerGroupRecovery 提供重新分析入口。
 */
export function createDownloads({
  readApiError, setGroupStatus, updateSelectionUi, updateQuickActions, markItemExpired, offerGroupRecovery,
}) {
  const activeDownloadRuns = new Set();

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

  /** 在預檢成功後啟動原生下載；呼叫端的 assertActive 在交接前確認工作仍有效，失效時不再建立連結。 */
  async function preflightAndStartDownload(media, signal = undefined, assertActive = () => {}) {
    await preflightDownload(media, signal);
    assertActive();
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

  /**
   * 依能力選擇資料夾或原生模式，固定快照、來源順序與群組狀態；計數放在 run 上供固定操作列讀取。
   * 傳入 retryIndices 時只處理該失敗快照而不讀勾選。批次結束後記下確定失敗的項目索引與原因，
   * 已啟動、已儲存、停止時進行中及未處理的項目都不列入；取消選資料夾則保留前次清單。
   * 每項另記最近一次結果（未開始、進行中、已儲存／已交給瀏覽器、已中斷或失敗原因），
   * 摘要中的未處理數即為本批已中斷加未開始的項目數。本組重新分析尚未結束時一律不啟動。
   */
  async function downloadSelectedMedia(group, retryIndices = null) {
    // 固定列以 aria-disabled 保留焦點仍可點擊，入口須再攔截本組更新中的情況。
    if (group.downloadRun || group.refreshing) {
      return;
    }
    const indices = retryIndices
      ?? group.payload.media.flatMap((_media, index) => (group.selectedIndices.has(index) ? [index] : []));
    const selectedMedia = indices.map(index => group.payload.media[index]);
    const failures = [];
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
      }
      // 資料夾模式到取得授權後才初始化，取消挑選時保留先前各項結果；本批以外的項目不受影響。
      for (const index of indices) setDownloadState(run, index, 'pending');
      if (run.directory) {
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
        setDownloadState(run, indices[index], 'running');
        let completed = false;
        try {
          if (run.directory) {
            await downloadToFolder(run, media, {
              preflight: preflightDownload,
              readApiError,
              onProgress: (received, length, force) => renderDownloadProgress(run, received, length, force),
              assertActive: () => assertDownloadActive(run),
            });
          } else {
            await preflightAndStartDownload(media, run.controller?.signal, () => assertDownloadActive(run));
          }
          run.started += 1;
          completed = true;
          // close 成功後即使已按停止也算已儲存，須在檢查停止前記錄。
          setDownloadState(run, indices[index], run.directory ? 'saved' : 'started');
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
            if (!completed) setDownloadState(run, indices[index], 'interrupted');
            break;
          }
          run.unavailable += 1;
          updateQuickActions();
          const expired = error.code === 'token_expired' || error.code === 'token_not_found';
          const reason = expired ? 'expired'
            : run.directory ? run.failureReason
              : error.code || error.name === 'TypeError' ? 'transfer' : 'unknown';
          setDownloadState(run, indices[index], 'failed', reason);
          failures.push({ index: indices[index], filename: media.filename, expired, reason });
          if (expired) markItemExpired(group, indices[index]);
          needsRecovery ||= expired;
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
          if (run.mode === 'native' || run.directory) {
            renderDownloadFailures(group, failures);
          }
          // 依本組逐項結果決定重選入口；取消挑選時結果未變，入口維持原狀。
          renderReselectButton(group);
          group.stopDownloadButton.hidden = true;
          group.downloadProgress.hidden = true;
          group.downloadDetail.textContent = '';
          updateSelectionUi(group);
        }
      }
    }
  }

  /** 顯示最近一次選取下載的確定失敗項目；只有非過期項目可重試，過期項目引導重新分析整組。 */
  function renderDownloadFailures(group, failures) {
    group.downloadFailures = failures;
    group.failureBox.hidden = failures.length === 0;
    group.failureList.replaceChildren(...failures.map(item => {
      const row = document.createElement('li');
      row.textContent = `項目 ${String(item.index + 1).padStart(2, '0')} · ${item.filename}：${
        item.expired ? '下載參照已過期，請重新分析此組。' : `${DOWNLOAD_FAILURE_TEXT[item.reason]}，可重試。`}`;
      return row;
    }));
    const retryable = failures.filter(item => !item.expired).length;
    group.retryFailuresButton.hidden = retryable === 0;
    group.retryFailuresButton.textContent = `重試失敗項目（${retryable}）`;
  }

  /**
   * 記錄並顯示單一來源索引最近一次選取下載結果。只接受仍是本組目前批次的回呼，
   * 停止中的批次仍可結算，被替換、清空或離頁後的遲到回呼一律忽略，不能寫回新結果。
   */
  function setDownloadState(run, index, state, reason = null) {
    const group = run.group;
    if (group.downloadRun !== run || !group.root.isConnected) return;
    group.downloadStates.set(index, { state, reason });
    const node = group.root.querySelectorAll('.media-card .download-state')[index];
    node.hidden = false;
    node.dataset.state = state;
    node.textContent = state === 'failed'
      ? `選取下載失敗：${DOWNLOAD_FAILURE_TEXT[reason]}`
      : DOWNLOAD_STATE_TEXT[state];
  }

  /**
   * 依來源順序列出本組最近結果為已中斷或未開始的索引，不含確定失敗項目，
   * 也排除之後經單檔下載或檢視確認失效的項目；逐項結果本身維持原批次紀錄不改寫。
   */
  function unprocessedIndices(group) {
    return [...group.downloadStates]
      .flatMap(([index, item]) => (
        (item.state === 'interrupted' || item.state === 'pending') && !group.expiredIndices.has(index) ? [index] : []))
      .sort((left, right) => left - right);
  }

  /** 以與點擊相同的候選清單更新重選入口的數量與顯示，候選歸零即隱藏。 */
  function renderReselectButton(group) {
    const unprocessed = unprocessedIndices(group).length;
    group.reselectButton.hidden = unprocessed === 0;
    group.reselectButton.textContent = `選取未處理項目（${unprocessed}）`;
  }

  return {
    preflightAndStartDownload,
    downloadSelectedMedia,
    stopDownloadRun,
    unprocessedIndices,
    renderReselectButton,
    /** 停止所有受控批次；已交給瀏覽器的原生下載無法撤回。 */
    stopAll() {
      for (const run of activeDownloadRuns) stopDownloadRun(run);
    },
    /** 是否仍有選取下載批次（含挑選資料夾中）。 */
    hasActive: () => activeDownloadRuns.size > 0,
  };
}
