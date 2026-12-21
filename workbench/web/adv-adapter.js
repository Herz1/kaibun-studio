/* Runtime adaptation owned by Kaibun Studio. No vendor file is rewritten. */
'use strict';
(() => {
  const origin = new URL(document.baseURI).origin;
  const tell = data => window.parent.postMessage(data, origin);
  const error = message => tell({ gwsAdvError: String(message).slice(0, 500) });
  let player, failed = false;
  window.addEventListener('error', event => error(event.message || '播放器脚本或素材加载失败'));
  window.addEventListener('unhandledrejection', event => error(event.reason?.message || event.reason || '播放器初始化失败'));
  // Capture the instance, keep upstream iframeJson and fastForward handlers.
  const create = AdvPlayer.prototype.createPlayer;
  AdvPlayer.prototype.createPlayer = function () { create.call(this); player = this; };
  const fonts = AdvPlayer.prototype.LoadFont;
  AdvPlayer.prototype.LoadFont = async function (font) {
    try { return await fonts.call(this, font); } catch { /* Local system-font fallback. */ }
  };
  // In a srcdoc shell the upstream query reader sees about:srcdoc. Always use
  // iframe mode; no remote event prompt and no arbitrary message senders.
  const readQuery = getQueryVariable;
  getQueryVariable = function (name, fallback) { return name === 'iframeMode' ? '1' : readQuery(name, fallback); };
  window.addEventListener('message', event => {
    if (event.origin !== origin || event.source !== window.parent) { event.stopImmediatePropagation(); return; }
    if (event.data?.messageType === 'gwsAdvLanguage' && player) {
      const language = Number(event.data.language);
      if ([0, 1, 2].includes(language)) {
        player._tm._translateLang = language;
        player._tm._textManager.toggleLanguage(language);
      }
    }
  });
  // Restrict the vendor's broad message listener before init installs it.
  const loader = PIXI.Loader.shared;
  const add = PIXI.Loader.prototype.add;
  PIXI.Loader.prototype.add = function (...args) {
    const match = typeof args[1] === 'string' && args[1].match(/^https:\/\/viewer\.shinycolors\.moe\/sounds\/voice\/events\/(\/media\/[^?#]+)\.m4a$/);
    if (match) args[1] = match[1];
    return add.apply(this, args);
  };
  loader.onError.add((failure, _loader, resource) => { failed = true; error(resource?.url || failure?.message || '游戏素材无法读取'); });
  // The upstream CSV parser splits commas without quoting; use a small RFC4180
  // reader here. Both this converter and our exporter preserve newlines.
  AdvPlayer.prototype.CSVToJSON = function (text) { return parseTranslation(text); };
  function parseTranslation(text) {
    const rows = []; let row = [], cell = '', quoted = false;
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (c === '"') { if (quoted && text[i + 1] === '"') { cell += '"'; i++; } else quoted = !quoted; }
      else if (!quoted && c === ',') { row.push(cell); cell = ''; }
      else if (!quoted && (c === '\r' || c === '\n')) {
        if (c === '\r' && text[i + 1] === '\n') i++;
        row.push(cell); rows.push(row); row = []; cell = '';
      } else cell += c;
    }
    if (cell || row.length) { row.push(cell); rows.push(row); }
    return { table: rows.slice(1).filter(r => r.length >= 4).map(r => ({ id: r[0], name: r[1], text: r[2].replaceAll('\\n', '\n'), trans: r[3].replaceAll('\\n', '\n') })) };
  }
  // CSVToJSON is an instance class field upstream, so override it while
  // creating the instance as well as the prototype above.
  AdvPlayer.prototype.createPlayer = function () { create.call(this); player = this; this.CSVToJSON = parseTranslation; };
  AdvPlayer.prototype.loadTranslateScript = function (script) {
    this._isTranslate = true;
    for (const row of script.table || []) {
      const track = this._tm._tracks[Number(row.id)];
      if (track) track.translated_text = row.trans;
    }
    this._tm.setTranslateJson = null; // Avoid upstream .find on repeated pages.
  };
  const start = AdvPlayer.prototype.start;
  AdvPlayer.prototype.start = function () {
    failed = false;
    const originalReady = this._ready;
    this._ready = resources => {
      originalReady(resources);
      // The review timeline owns playback/audio. Freeze after every requested
      // frame; fastForward reconstructs the visual state from the beginning.
      this._tm._autoPlayEnabled = false;
      this._tm.fastForward = true;
      this._tm.stopTrack = Math.max(0, this._tm._tracks.findIndex(track => track.text));
      // Begin a second load after the menu's completion signal has finished;
      // otherwise the same signal can announce game assets ready too early.
      Promise.resolve().then(() => {
        loader.onComplete.once(() => { if (!failed) tell({ gwsAdvAssetsReady: true }); });
        this._tm.loadAssetsByTrack();
      });
    };
    start.call(this);
  };
  const text = TextManager.prototype.processTextFrameByInput;
  TextManager.prototype.processTextFrameByInput = function (...args) {
    text.apply(this, args);
    if (this._languageType === 2 && this.textObj) this.toggleLanguage(2);
  };
  TextManager.prototype.toggleLanguage = function (type) {
    this._languageType = type;
    clearInterval(this._typingEffect); this._typingEffect = null;
    if (this.textObj) {
      this.textObj.style.fontFamily = type ? zhcnFont : usedFont;
      this.textObj.text = type === 2 ? this._currentText.jp + '\n' + this._currentText.zh : type === 1 ? this._currentText.zh : this._currentText.jp;
    }
  };
  TrackManager.prototype.toggleLangDisplay = function () {
    this._translateLang = (this._translateLang + 1) % 3;
    this._textManager.toggleLanguage(this._translateLang);
  };
  window.gwsInit = () => init().catch(exc => error(exc.message || exc));
})();
