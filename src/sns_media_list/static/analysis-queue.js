// 批次分析佇列：依原順序循序送出、停止尚未開始的項目、只重試失敗列，並把補回的結果插回原位置。
// 也持有全頁分析世代：單筆分析、批次與清空都推進同一世代，讓晚到回應失效。
// 分析請求、群組渲染、狀態與工作台鎖定屬於入口模組，以 createAnalysisQueue 的回呼注入，不反向匯入 app.js。

/**
 * 建立本頁唯一的批次佇列。elements 為佇列區與全頁狀態的 DOM 節點；
 * isExtracting 回報是否有分析請求在途，requestExtraction 送出單筆請求並維持全頁互斥，
 * renderResults 建立結果群組（可指定插入位置），showResultGroup 從佇列列前往結果，
 * setStatus／setAnalysisLoading／updateExtractionControls 同步全頁狀態，extractionMessage 選擇固定指引。
 */
export function createAnalysisQueue({
  elements: { status, queueStatus, queueProgress, queueItems, retryFailedButton, stopBatchButton, resultGroups },
  isExtracting, requestExtraction, renderResults, showResultGroup, setStatus, setAnalysisLoading,
  updateExtractionControls, extractionMessage,
}) {
  let extractionGeneration = 0;
  let activeBatchRun = null;
  let lastBatchRun = null;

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

  /**
   * 由項目狀態衍生進度及終態，僅由工作台外的狀態區公告批次生命週期。
   * 最近一次批次的成功列提供媒體數與前往結果、失敗列提供重試；重繪時把焦點還原到同一列，
   * 原操作消失時改落在該列其他可用操作或狀態文字，避免焦點掉回 body。
   */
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
    const focused = document.activeElement;
    const focusRow = queueItems.contains(focused)
      ? Array.prototype.indexOf.call(queueItems.children, focused.closest('li')) : -1;
    const focusAction = focusRow >= 0 ? focused.dataset.action : undefined;
    const actionable = run === lastBatchRun;
    const locked = isExtracting() || activeBatchRun !== null;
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
      state.tabIndex = -1;
      state.textContent = queueStateLabel(item.state);
      row.append(url, state);
      if (item.state === 'success' && Number.isInteger(item.mediaCount)) {
        const count = document.createElement('span');
        count.className = 'queue-item-count';
        count.textContent = `${item.mediaCount} 個媒體`;
        row.append(count);
      }
      if (actionable && item.state === 'success' && item.group?.root.isConnected) {
        const groupNumber = Array.prototype.indexOf.call(resultGroups.children, item.group.root) + 1;
        const goto = document.createElement('button');
        goto.type = 'button';
        goto.className = 'text-button';
        goto.dataset.action = 'goto';
        goto.textContent = '前往結果';
        goto.setAttribute('aria-label', `前往結果，第 ${groupNumber} 組`);
        goto.addEventListener('click', () => showResultGroup(item.group));
        row.append(goto);
      }
      if (actionable && item.state === 'error') {
        const retry = document.createElement('button');
        retry.type = 'button';
        retry.className = 'text-button';
        retry.dataset.action = 'retry';
        retry.textContent = '重試';
        retry.disabled = locked;
        retry.setAttribute('aria-label', `重試佇列第 ${index + 1} 項`);
        retry.addEventListener('click', () => retryBatchItems([index]));
        row.append(retry);
      }
      if (item.errorMessage) {
        const errorMessage = document.createElement('span');
        errorMessage.className = 'queue-item-error';
        errorMessage.textContent = item.errorMessage;
        row.append(errorMessage);
      }
      return row;
    }));
    retryFailedButton.hidden = !actionable || activeBatchRun === run || counts.error === 0;
    retryFailedButton.disabled = locked;
    if (focusRow >= 0) {
      const row = queueItems.children[focusRow];
      const target = row.querySelector(`[data-action="${focusAction}"]:not(:disabled)`)
        || row.querySelector('[data-action]:not(:disabled)')
        || row.querySelector('.queue-item-state');
      target.focus();
    }
  }

  /** 只把指定的失敗列改回等待中並沿用同一循序排程；成功與已停止列不重送，不自動重試。 */
  function retryBatchItems(indices) {
    const run = lastBatchRun;
    if (!run || isExtracting() || activeBatchRun) {
      return;
    }
    for (const index of indices) {
      const item = run.items[index];
      if (item.state === 'error') {
        item.state = 'pending';
        delete item.errorMessage;
      }
    }
    runBatch(run);
  }

  /** 找出原佇列中排在此項之後、仍在頁面上的第一個成功群組，作為補回結果的插入位置。 */
  function nextBatchResultRoot(run, index) {
    return run.items.slice(index + 1).find(item => item.group?.root.isConnected)?.group.root ?? null;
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

  /**
   * 依原佇列順序循序執行所有等待中的項目，首輪與重試共用；每筆保留獨立生命週期與結果。
   * 成功結果插在原佇列較後項目的群組之前，使補回的群組維持原順序。
   */
  async function runBatch(run) {
    run.generation = ++extractionGeneration;
    run.stopped = false;
    activeBatchRun = run;
    updateExtractionControls();
    stopBatchButton.hidden = false;
    stopBatchButton.disabled = false;
    renderBatchQueue(run);
    setAnalysisLoading(true);
    try {
      for (const [index, item] of run.items.entries()) {
        if (!isCurrentBatchRun(run)) {
          return;
        }
        if (run.stopped) {
          stopPendingBatchItems(run);
          break;
        }
        if (item.state !== 'pending') {
          continue;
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
            item.mediaCount = payload.media.length;
            item.group = renderResults(payload, false, null, nextBatchResultRoot(run, index));
          } else {
            item.state = 'error';
          }
        } catch (error) {
          if (!isCurrentBatchRun(run)) {
            return;
          }
          item.state = 'error';
          item.errorMessage = extractionMessage(error);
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
        // 結束後重繪一次以顯示重試與前往結果；相同終態不會重複公告。
        renderBatchQueue(run);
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

  return {
    /** 目前執行中的批次；沒有時為 null。 */
    get active() {
      return activeBatchRun;
    },
    /** 推進全頁分析世代並回傳新值，供單筆分析判斷回應是否仍有效。 */
    nextGeneration: () => ++extractionGeneration,
    /** 確認指定世代仍是最新分析。 */
    isCurrentGeneration: generation => generation === extractionGeneration,
    /** 以已驗證的網址清單建立新佇列並循序執行；成為最近一次批次。 */
    start(urls) {
      const run = { generation: 0, stopped: false, items: urls.map(url => ({ url, state: 'pending' })) };
      lastBatchRun = run;
      return runBatch(run);
    },
    stop: stopBatch,
    /** 重試最近一次批次所有失敗列。 */
    retryFailed() {
      retryBatchItems(lastBatchRun ? lastBatchRun.items.flatMap((item, index) => (item.state === 'error' ? [index] : [])) : []);
    },
    /** 結果被清除時讓最近批次的前往結果與重試入口失效，佇列文字保留。 */
    forget() {
      lastBatchRun = null;
      for (const action of queueItems.querySelectorAll('[data-action]')) action.remove();
      retryFailedButton.hidden = true;
    },
    /** 清空工作區：推進世代使在途回應失效、停止目前批次並清除佇列區。 */
    reset() {
      extractionGeneration += 1;
      if (activeBatchRun) {
        activeBatchRun.stopped = true;
        activeBatchRun = null;
      }
      stopBatchButton.hidden = true;
      this.forget();
      queueItems.replaceChildren();
      queueProgress.textContent = '';
      queueStatus.hidden = true;
    },
  };
}
