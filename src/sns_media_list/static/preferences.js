/**
 * 在樣式套用前把本機保存的外觀與排列偏好寫到根元素，避免首屏閃爍；以同源外部檔載入，不用行內腳本。
 * 只接受列舉值，讀取受阻或值無效時維持「跟隨系統／一般」預設。
 * 本機只保存這兩個值，不含網址、媒體、選取或授權。
 */
(() => {
  const choices = { theme: ['system', 'light', 'dark'], density: ['comfortable', 'compact'] };
  for (const [name, values] of Object.entries(choices)) {
    let stored = null;
    try {
      stored = window.localStorage.getItem(`sns-media-list.${name}`);
    } catch (_error) {
      // 瀏覽器拒絕本機儲存時沿用預設，不影響頁面運作。
    }
    document.documentElement.dataset[name] = values.includes(stored) ? stored : values[0];
  }
})();
