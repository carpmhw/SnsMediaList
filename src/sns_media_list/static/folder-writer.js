// 資料夾寫入：在當批取得的目錄內找不覆寫的檔名，逐段寫入同源串流並在 close 成功後才算提交。
// 只操作呼叫端傳入的 run（目錄 handle、已用檔名、停止狀態），不保存 handle，也不匯入入口模組；
// 預檢、錯誤轉換、進度顯示與停止判斷都由呼叫端以參數提供。

/** 在選定資料夾尋找有界的非覆寫名稱，查詢失敗不當成檔案不存在。 */
async function createDownloadFile(run, filename, assertActive) {
  const suffixAt = filename.lastIndexOf('.');
  const base = suffixAt > 0 ? filename.slice(0, suffixAt) : filename;
  const extension = suffixAt > 0 ? filename.slice(suffixAt) : '';
  for (let index = 0; index < 1000; index += 1) {
    assertActive();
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
    assertActive();
    if (!exists) {
      run.names.add(name);
      return await run.directory.getFileHandle(name, { create: true });
    }
  }
  throw new Error('無可用檔名');
}

/**
 * 將一個同源媒體逐段寫入檔案；失敗中止未提交內容並釋放串流。
 * 失敗時在 run 記下階段：磁碟階段（建立、寫入、關閉）設 fatal 並分權限與寫入，其餘為傳輸，
 * 讓呼叫端決定是否結束整批。每段寫入都等待完成才讀下一段，以檔案寫入速度形成背壓。
 */
export async function downloadToFolder(run, media, { preflight, readApiError, onProgress, assertActive }) {
  let reader = null;
  let writable = null;
  let closed = false;
  let ended = false;
  let diskOperation = false;
  try {
    await preflight(media, run.controller.signal);
    assertActive();
    const response = await fetch(media.download_url, {
      credentials: 'same-origin', cache: 'no-store', signal: run.controller.signal,
    });
    if (!response.ok) {
      throw await readApiError(response);
    }
    reader = response.body.getReader();
    assertActive();
    const lengthHeader = response.headers.get('content-length');
    const length = lengthHeader !== null && /^[0-9]+$/.test(lengthHeader)
      && Number.isSafeInteger(Number(lengthHeader)) ? Number(lengthHeader) : null;
    onProgress(0, length, true);
    diskOperation = true;
    const file = await createDownloadFile(run, media.filename || 'media-file', assertActive);
    assertActive();
    writable = await file.createWritable();
    assertActive();
    diskOperation = false;
    let received = 0;
    for (;;) {
      const { done, value } = await reader.read();
      assertActive();
      if (done) {
        ended = true;
        break;
      }
      received += value.byteLength;
      if (length !== null && received > length) {
        throw new Error('媒體長度不符');
      }
      onProgress(received, length, received === value.byteLength);
      diskOperation = true;
      await writable.write(value);
      assertActive();
      diskOperation = false;
    }
    if (length !== null && received !== length) {
      throw new Error('媒體長度不符');
    }
    onProgress(received, length, true);
    run.group.downloadDetail.textContent = '正在完成儲存...';
    diskOperation = true;
    await writable.close();
    closed = true;
    // close 成功即已提交；即使此時停止，仍回報本檔成功，由 caller 決定是否繼續。
  } catch (error) {
    run.fatal ||= diskOperation && !run.stopped;
    // 依失敗發生的階段歸類：磁碟階段再分權限與寫入，其餘皆為預檢或傳輸階段。
    run.failureReason = diskOperation
      ? (error?.name === 'NotAllowedError' || error?.name === 'SecurityError' ? 'permission' : 'write')
      : 'transfer';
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
