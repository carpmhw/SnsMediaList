/**
 * 以單一 native dialog 管理原圖檢視、共享選取與可取消授權預檢。
 * 單檔下載由 app 注入 onDownload（共用 HEAD 預檢與原生下載），檢視器只負責觸發與顯示結果。
 */
export function createMediaViewer({ onSelection, onRecover, onDownload, onExpired, focusFallback }) {
  const dialog = document.querySelector('#media-viewer');
  const filename = document.querySelector('#viewer-filename');
  const kind = document.querySelector('#viewer-kind');
  const position = document.querySelector('#viewer-position');
  const content = document.querySelector('#viewer-content');
  const message = document.querySelector('#viewer-message');
  const closeButton = document.querySelector('#viewer-close');
  const previous = document.querySelector('#viewer-previous');
  const next = document.querySelector('#viewer-next');
  const selected = document.querySelector('#viewer-selected');
  const size = document.querySelector('#viewer-size');
  const play = document.querySelector('#viewer-play');
  const recovery = document.querySelector('#viewer-recovery');
  const download = document.querySelector('#viewer-download');
  const groupLabel = document.querySelector('#viewer-group');
  const selectedCount = document.querySelector('#viewer-selected-count');
  const strip = document.querySelector('#viewer-strip');
  const zoomIn = document.querySelector('#viewer-zoom-in');
  const zoomOut = document.querySelector('#viewer-zoom-out');
  const panGroup = document.querySelector('#viewer-pan');
  const SWIPE_DISTANCE = 48;
  const ZOOM_STEP = 1.5;
  // null 代表適合視窗；數值為相對原圖自然尺寸的倍率。
  let zoomScale = null;
  let gesture = null;
  const activePointers = new Set();
  let stripGroup = null;
  let stripGeneration = -1;
  let current = null;
  let opener = null;
  let savedOverflow = '';

  /** 確認 callback 仍屬於目前有效的群組與媒體節點。 */
  function isCurrent(entry) {
    return current === entry && entry.group.generation === entry.groupGeneration
      && entry.group.root.isConnected && dialog.open;
  }

  /** 只從完整、同源 root-relative download path 建立檢視路徑。 */
  function viewUrl(value) {
    if (typeof value !== 'string') return null;
    const match = value.match(/^\/api\/media\/[A-Za-z0-9_-]+\/download$/);
    return match && match[0] === value ? value.slice(0, -8) + 'view' : null;
  }

  /** 使舊請求與媒體事件失效，解除來源且不影響已啟動下載。 */
  function releaseCurrent() {
    const old = current;
    current = null;
    if (old) {
      old.controller.abort();
      if (old.node) {
        old.node.onload = null;
        old.node.onerror = null;
        old.node.onloadeddata = null;
        if (old.node.tagName === 'VIDEO') old.node.pause();
        old.node.removeAttribute('src');
        if (old.node.tagName === 'VIDEO') old.node.load();
      }
    }
    content.replaceChildren();
    content.classList.remove('actual-size');
    content.scrollTop = 0;
    content.scrollLeft = 0;
    zoomScale = null;
    gesture = null;
    panGroup.hidden = true;
  }

  /** 目前圖片在展示區內「適合視窗」時的倍率；不放大超過原始尺寸，與 CSS max-width／max-height 一致。 */
  function fitScale(image) {
    return Math.min(content.clientWidth / image.naturalWidth, content.clientHeight / image.naturalHeight, 1);
  }

  /**
   * 套用縮放並維持畫面中心；null 回到適合視窗並歸零偏移。
   * 放大後以有界捲動區平移，並顯示可用鍵盤啟動的平移按鈕；原始大小即倍率 1。
   */
  function applyZoom(scale) {
    const image = current?.node;
    if (!image || image.tagName !== 'IMG') return;
    const centerX = (content.scrollLeft + content.clientWidth / 2) / Math.max(content.scrollWidth, 1);
    const centerY = (content.scrollTop + content.clientHeight / 2) / Math.max(content.scrollHeight, 1);
    const wasFit = zoomScale === null;
    zoomScale = scale;
    content.classList.toggle('actual-size', scale !== null);
    image.style.width = scale === null ? '' : `${Math.round(image.naturalWidth * scale)}px`;
    size.textContent = scale === null ? '原始大小' : '適合視窗';
    panGroup.hidden = scale === null;
    zoomOut.disabled = scale === null;
    zoomIn.disabled = scale !== null && scale >= Math.max(fitScale(image) * 4, 1);
    if (scale === null) {
      content.scrollLeft = 0;
      content.scrollTop = 0;
    } else {
      content.scrollLeft = (wasFit ? 0.5 : centerX) * content.scrollWidth - content.clientWidth / 2;
      content.scrollTop = (wasFit ? 0.5 : centerY) * content.scrollHeight - content.clientHeight / 2;
    }
  }

  /** 關閉並恢復背景捲動，將焦點交還有效入口或分析欄位；縮圖列一併清空，下次開啟依最新預覽重建。 */
  function close(restoreFocus = true) {
    const group = current?.group;
    const wasOpen = dialog.open;
    releaseCurrent();
    strip.replaceChildren();
    stripGroup = null;
    if (wasOpen) {
      dialog.close();
      document.body.style.overflow = savedOverflow;
      if (restoreFocus) {
        const target = opener?.isConnected ? opener : group?.root.querySelector('.media-view');
        if (target?.isConnected) target.focus();
        else focusFallback();
      }
    }
    opener = null;
  }

  /** 將授權或媒體失敗轉成固定訊息，不顯示來源 body 或例外；確認過期時通知 app 標示該項。 */
  function showFailure(entry, status = 0) {
    if (!isCurrent(entry)) return;
    const expired = status === 404 || status === 410;
    message.textContent = expired ? '檢視參照已不可用，請重新分析此群組。'
      : status === 429 ? '服務目前忙碌中，請稍後再檢視。'
        : '目前無法檢視此媒體，請關閉後使用原有下載功能。';
    message.hidden = false;
    recovery.hidden = !expired;
    if (expired) onExpired(entry.group, entry.index);
    size.disabled = true;
    play.disabled = true;
    if (entry.node?.tagName === 'VIDEO') {
      entry.node.onerror = null;
      entry.node.onloadeddata = null;
      entry.node.pause();
      entry.node.removeAttribute('src');
      entry.node.load();
    }
  }

  /** 媒體 DOM 錯誤僅補做一次 token-only HEAD，不重送原始媒體。 */
  async function mediaError(entry) {
    if (!isCurrent(entry) || entry.errorChecked) return;
    entry.errorChecked = true;
    showFailure(entry);
    try {
      const response = await fetch(entry.url, {
        method: 'HEAD', credentials: 'same-origin', cache: 'no-store', signal: entry.controller.signal,
      });
      if (isCurrent(entry)) showFailure(entry, response.status === 204 ? 0 : response.status);
    } catch {
      if (isCurrent(entry)) showFailure(entry);
    }
  }

  /**
   * 依群組重建縮圖列：已解碼的卡片預覽畫進 canvas，缺圖或未載入只顯示編號。
   * 刻意不複製帶 src 的圖片，避免導覽列觸發額外預覽或原檔請求。
   */
  function buildStrip(group) {
    stripGroup = group;
    stripGeneration = group.generation;
    const groupNumber = Array.prototype.indexOf.call(group.root.parentElement.children, group.root) + 1;
    const cards = group.root.querySelectorAll('.media-card');
    strip.replaceChildren(...group.payload.media.map((_media, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.tabIndex = -1;
      button.dataset.index = String(index);
      button.setAttribute('aria-label', `跳至項目 ${String(index + 1).padStart(2, '0')}，第 ${groupNumber} 組`);
      const preview = cards[index]?.querySelector('.media-visual img');
      if (preview?.complete && preview.naturalWidth > 0) {
        const canvas = document.createElement('canvas');
        canvas.width = 96;
        canvas.height = 96;
        canvas.setAttribute('aria-hidden', 'true');
        // 以置中裁切繪製正方形縮圖，與卡片 object-fit: cover 一致。
        const side = Math.min(preview.naturalWidth, preview.naturalHeight);
        canvas.getContext('2d').drawImage(preview, (preview.naturalWidth - side) / 2,
          (preview.naturalHeight - side) / 2, side, side, 0, 0, 96, 96);
        button.append(canvas);
      } else {
        button.textContent = String(index + 1);
      }
      button.addEventListener('click', () => {
        if (current?.group === group && current.index !== index) void show(group, index);
      });
      return button;
    }));
  }

  /** 由目前組衍生組號與已選數，並更新縮圖列的目前項目、選取標示與唯一 Tab 停靠點。 */
  function updateSummary(group, index) {
    groupLabel.textContent = `第 ${Array.prototype.indexOf.call(group.root.parentElement.children, group.root) + 1} 組`;
    selectedCount.textContent = `已選 ${group.selectedIndices.size}`;
    for (const button of strip.children) {
      const itemIndex = Number(button.dataset.index);
      const active = itemIndex === index;
      button.tabIndex = active ? 0 : -1;
      button.classList.toggle('is-selected', group.selectedIndices.has(itemIndex));
      if (active) {
        button.setAttribute('aria-current', 'true');
        button.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      } else {
        button.removeAttribute('aria-current');
      }
    }
  }

  /** 切換目前項目，先驗授權再顯示原圖，不預載相鄰項目。 */
  async function show(group, index) {
    releaseCurrent();
    const media = group.payload.media[index];
    const entry = {
      group, index, groupGeneration: group.generation, controller: new AbortController(),
      url: viewUrl(media.download_url), node: null, errorChecked: false,
    };
    current = entry;
    filename.textContent = media.filename;
    kind.textContent = media.media_type === 'video' ? '影片' : '圖片';
    position.textContent = `${index + 1} / ${group.payload.media.length}`;
    if (stripGroup !== group || stripGeneration !== group.generation) buildStrip(group);
    updateSummary(group, index);
    previous.disabled = index === 0;
    next.disabled = index === group.payload.media.length - 1;
    selected.checked = group.selectedIndices.has(index);
    size.hidden = media.media_type !== 'image';
    size.disabled = true;
    size.textContent = '原始大小';
    zoomIn.hidden = media.media_type !== 'image';
    zoomOut.hidden = zoomIn.hidden;
    zoomIn.disabled = true;
    zoomOut.disabled = true;
    play.hidden = media.media_type !== 'video';
    play.disabled = true;
    recovery.hidden = true;
    recovery.disabled = false;
    download.setAttribute('aria-disabled', 'false');
    download.setAttribute('aria-label', `下載此項（項目 ${String(index + 1).padStart(2, '0')}，第 ${
      Array.prototype.indexOf.call(group.root.parentElement.children, group.root) + 1} 組）`);
    message.textContent = '正在載入原始媒體…';
    message.hidden = false;
    if (!entry.url) {
      showFailure(entry);
      return;
    }
    try {
      const response = await fetch(entry.url, {
        method: 'HEAD', credentials: 'same-origin', cache: 'no-store', signal: entry.controller.signal,
      });
      if (!isCurrent(entry)) return;
      if (response.status !== 204) {
        showFailure(entry, response.status);
        return;
      }
      if (media.media_type !== 'image') {
        const video = document.createElement('video');
        video.controls = true;
        // 明確設定屬性，避免未支援 playsInline property 的引擎僅建立自訂欄位。
        video.setAttribute('playsinline', '');
        video.preload = 'none';
        video.setAttribute('aria-label', media.filename);
        const poster = media.preview_url;
        video.poster = typeof poster === 'string'
          && /^\/api\/media\/[A-Za-z0-9_-]+\/preview$/.test(poster) && poster.endsWith('/preview')
          ? poster : '/placeholder.svg';
        /** 只有目前播放器的事件能更新狀態，不自動載入或接續下一則。 */
        video.onloadeddata = () => { if (isCurrent(entry)) message.hidden = true; };
        video.onerror = () => mediaError(entry);
        entry.node = video;
        content.append(video);
        play.disabled = false;
        message.textContent = '按「播放影片」開始載入；不自動播放下一則。';
        return;
      }
      const image = document.createElement('img');
      image.alt = media.filename;
      image.draggable = false;
      entry.node = image;
      /** 只讓目前原圖的成功載入解除尺寸控制。 */
      image.onload = () => {
        if (isCurrent(entry)) {
          message.hidden = true;
          size.disabled = false;
          zoomIn.disabled = false;
        }
      };
      /** 舊圖片失敗不得改寫新項目的狀態。 */
      image.onerror = () => mediaError(entry);
      content.append(image);
      image.src = entry.url;
    } catch {
      if (isCurrent(entry)) showFailure(entry);
    }
  }

  /** 開啟指定群組項目，保存觸發入口並隔離背景互動。 */
  function open(group, index, trigger) {
    close(false);
    opener = trigger;
    savedOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    dialog.showModal();
    closeButton.focus();
    void show(group, index);
  }

  /** 邊界不循環、不跨群組的前後導覽。 */
  function move(offset) {
    if (!current) return;
    const { group, index } = current;
    const target = index + offset;
    if (target >= 0 && target < group.payload.media.length) void show(group, target);
  }

  /** 同步唯一選取來源，不建立檢視器私有的選取集合；摘要與縮圖列標示跟著更新。 */
  function sync(group) {
    if (current?.group === group) {
      selected.checked = group.selectedIndices.has(current.index);
      updateSummary(group, current.index);
    }
  }

  /** 只有正在檢視的群組失效時才關閉。 */
  function invalidate(group) {
    if (current?.group === group) close();
  }

  /** 控制列動作明確分開，不攔截原生輸入或媒體控制。 */
  closeButton.addEventListener('click', () => close());
  previous.addEventListener('click', () => move(-1));
  next.addEventListener('click', () => move(1));
  selected.addEventListener('change', () => {
    if (current) onSelection(current.group, current.index, selected.checked);
  });
  /** 原始大小與適合視窗切換；任何放大狀態下此按鈕即為重設。 */
  size.addEventListener('click', () => {
    applyZoom(zoomScale === null ? 1 : null);
    content.scrollTop = 0;
    content.scrollLeft = 0;
  });
  zoomIn.addEventListener('click', () => {
    const image = current?.node;
    if (image?.tagName !== 'IMG') return;
    const limit = Math.max(fitScale(image) * 4, 1);
    applyZoom(Math.min((zoomScale ?? fitScale(image)) * ZOOM_STEP, limit));
  });
  /** 縮小到不大於適合視窗時直接回到適合視窗，避免出現比 fit 更小的狀態。 */
  zoomOut.addEventListener('click', () => {
    const image = current?.node;
    if (image?.tagName !== 'IMG' || zoomScale === null) return;
    const next = zoomScale / ZOOM_STEP;
    applyZoom(next <= fitScale(image) * 1.01 ? null : next);
  });
  /** 平移按鈕每次移動展示區四分之一，提供拖曳以外的鍵盤替代。 */
  panGroup.addEventListener('click', event => {
    const direction = event.target.closest('[data-pan]')?.dataset.pan;
    if (!direction) return;
    content.scrollBy({
      left: direction === 'left' ? -content.clientWidth / 4 : direction === 'right' ? content.clientWidth / 4 : 0,
      top: direction === 'up' ? -content.clientHeight / 4 : direction === 'down' ? content.clientHeight / 4 : 0,
    });
  });
  /**
   * 展示區指標手勢：放大時任何單一指標拖曳都只平移；適合視窗時只接受單指觸控或觸控筆，
   * 影片只在播放器以外的留白起手，避免搶走原生控制。多指或取消一律放棄本次手勢。
   */
  content.addEventListener('pointerdown', event => {
    activePointers.add(event.pointerId);
    if (activePointers.size > 1 || !current) {
      gesture = null;
      return;
    }
    if (zoomScale !== null) {
      gesture = { mode: 'pan', id: event.pointerId, x: event.clientX, y: event.clientY,
        left: content.scrollLeft, top: content.scrollTop };
    } else if (event.pointerType !== 'mouse'
      && (current.node?.tagName === 'IMG' || event.target === content)) {
      gesture = { mode: 'swipe', id: event.pointerId, x: event.clientX, y: event.clientY };
    }
  });
  content.addEventListener('pointermove', event => {
    if (gesture?.mode !== 'pan' || gesture.id !== event.pointerId) return;
    // 滑鼠在展示區外放開時收不到 pointerup，以按鍵狀態結束拖曳。
    if (event.pointerType === 'mouse' && event.buttons === 0) {
      gesture = null;
      return;
    }
    content.scrollLeft = gesture.left - (event.clientX - gesture.x);
    content.scrollTop = gesture.top - (event.clientY - gesture.y);
  });
  /** 水平位移至少 48 CSS px 且大於縱向 1.5 倍才換一頁，每次手勢最多一次。 */
  content.addEventListener('pointerup', event => {
    activePointers.delete(event.pointerId);
    const done = gesture;
    gesture = null;
    if (done?.mode !== 'swipe' || done.id !== event.pointerId) return;
    const dx = event.clientX - done.x;
    const dy = event.clientY - done.y;
    if (Math.abs(dx) >= SWIPE_DISTANCE && Math.abs(dx) > Math.abs(dy) * 1.5) move(dx < 0 ? 1 : -1);
  });
  content.addEventListener('pointercancel', event => {
    activePointers.delete(event.pointerId);
    gesture = null;
  });
  /** 原始 src 與 play 都在同一次使用者操作中設定，避免自動播放。 */
  play.addEventListener('click', () => {
    const entry = current;
    if (!entry?.node || !isCurrent(entry)) return;
    entry.node.src = entry.url;
    play.hidden = true;
    entry.node.focus();
    entry.node.play().catch(() => mediaError(entry));
  });
  /**
   * 只下載目前項目且不改選取；等待預檢時忽略重複點擊（以 aria-disabled 保留焦點）。
   * 換頁或關閉會中止 entry 的 controller，使尚未交給瀏覽器的舊下載失效且不改寫新項目訊息。
   */
  download.addEventListener('click', async () => {
    const entry = current;
    if (!entry || entry.downloading) return;
    entry.downloading = true;
    download.setAttribute('aria-disabled', 'true');
    message.textContent = '正在啟動下載…';
    message.hidden = false;
    try {
      await onDownload(entry.group, entry.index, entry.controller.signal);
      if (isCurrent(entry)) {
        message.textContent = `已開始下載項目 ${String(entry.index + 1).padStart(2, '0')}。實際儲存狀態請查看瀏覽器下載。`;
      }
    } catch (error) {
      if (!isCurrent(entry)) return;
      if (error.code === 'token_expired' || error.code === 'token_not_found') {
        message.textContent = '下載參照已過期，請重新分析此群組。';
        recovery.hidden = false;
        onExpired(entry.group, entry.index);
      } else {
        message.textContent = error.message || '無法啟動下載。';
      }
    } finally {
      if (isCurrent(entry)) {
        entry.downloading = false;
        download.setAttribute('aria-disabled', 'false');
      }
    }
  });
  recovery.addEventListener('click', () => {
    const group = current?.group;
    close();
    if (group) onRecover(group, recovery);
  });
  /** 原生 Esc 與 backdrop 都經過同一清理流程。 */
  dialog.addEventListener('cancel', event => { event.preventDefault(); close(); });
  dialog.addEventListener('close', () => { if (!dialog.open && current) close(); });
  dialog.addEventListener('click', event => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right
      || event.clientY < rect.top || event.clientY > rect.bottom) close();
  });
  /** Tab 與背景焦點隔離交由原生模態處理，方向鍵避開媒體及輸入控制。 */
  dialog.addEventListener('keydown', event => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey
      || event.target.closest('video, input, textarea, select, [contenteditable]')) return;
    if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
      event.preventDefault();
      move(event.key === 'ArrowLeft' ? -1 : 1);
      // 從縮圖列換項時讓焦點跟著目前項目，維持縮圖列唯一的 Tab 停靠點。
      if (strip.contains(event.target)) strip.querySelector('[aria-current="true"]')?.focus();
    }
  });
  return { open, close, sync, invalidate };
}
