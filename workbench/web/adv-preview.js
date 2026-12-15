/* Our shell loads unmodified vendor scripts into a same-origin iframe. */
export function advFrameAt(payload, time) {
  const frames = payload?.frameMap || [];
  let frame = frames.length ? Math.max(0, frames[0].frame - 1) : 0;
  for (const item of frames) { if (Number(item.start) > time) break; frame = item.frame; }
  return frame;
}

if (typeof document !== 'undefined') {
  const $ = id => document.getElementById(id), params = new URLSearchParams(location.search);
  const origin = location.origin;
  let payload, childReady = false, assetsReady = false, currentFrame = -1, desiredTime = 0, timer, generation = 0;
  const post = data => $('player').contentWindow?.postMessage(data, origin);
  function fail(message) {
    clearTimeout(timer); assetsReady = false;
    $('status').textContent = message; $('message').hidden = false; $('retry').hidden = false;
  }
  function seek() {
    if (!childReady || !assetsReady || !payload) return;
    const frame = advFrameAt(payload, desiredTime);
    if (frame === currentFrame) return;
    currentFrame = frame;
    post({ messageType: 'fastForward', fastForward: { forward: true, target: frame } });
  }
  function shell() {
    const scripts = ['lib/pixi.js', 'lib/pixi-sound.js', 'lib/pixi-spine.umd.js', 'lib/gsap.min.js',
      'lib/PixiPlugin.min.js', 'lib/fontfaceobserver.js', 'scripts/SharedConstants.js', 'scripts/Utilities.js',
      'scripts/TrackManager.js', 'scripts/FgManager.js', 'scripts/BgManager.js', 'scripts/SpineManager.js',
      'scripts/TextManager.js', 'scripts/SelectManager.js', 'scripts/SoundManager.js', 'scripts/EffectManager.js',
      'scripts/MovieManager.js', 'scripts/StillManager.js', 'main.js'];
    return '<!doctype html><html><head><base href="/vendor/eventviewer/">' +
      '<link rel="stylesheet" href="main.css"><style>html,body{margin:0;width:100%;height:100%;overflow:hidden;background:#192438}canvas{display:block;margin:auto}</style>' +
      scripts.map(src => `<script src="${src}"><\/script>`).join('') +
      '<script src="/adv-adapter.js"><\/script></head><body onload="gwsInit()"></body></html>';
  }
  async function load() {
    const token = ++generation;
    clearTimeout(timer); childReady = assetsReady = false; currentFrame = -1;
    $('message').hidden = false; $('retry').hidden = true; $('status').textContent = '正在载入游戏 ADV…';
    $('player').hidden = true; $('language-bar').hidden = true;
    try {
      const vendor = await fetch('/vendor/eventviewer/main.html', { cache: 'no-store' });
      if (!vendor.ok) throw new Error('未安装本地播放器。请将本地 EventViewer 放入制作台的 work/vendor/eventviewer 目录。');
      const project = params.get('project'), scene = params.get('scene') || '0';
      if (project) {
        const response = await fetch('/api/review/adv?' + new URLSearchParams({ project, scene }), { cache: 'no-store' });
        if (!response.ok) throw new Error((await response.json()).error || '无法读取本场 ADV 数据。');
        payload = await response.json();
      }
      if (token !== generation) return;
      if (!payload) throw new Error('请选择工程与场景。');
      const notes = payload.unmapped || [];
      $('mapping').textContent = notes.length ? `有 ${notes.length} 项素材未映射` : '';
      $('mapping').title = notes.map(n => `${n.kind}: ${n.reason}`).join('\n'); $('mapping').hidden = !notes.length;
      $('player').srcdoc = shell();
      timer = setTimeout(() => fail('游戏素材载入超时。此预览需要联网访问 viewer.shinycolors.moe；请检查网络后重试。'), 25000);
    } catch (error) { if (token === generation) fail(error.message); }
  }
  window.addEventListener('message', event => {
    if (event.origin !== origin) return;
    if (event.source === window.parent && event.data?.messageType === 'gwsAdvSeek') {
      desiredTime = Number(event.data.time) || 0; seek(); return;
    }
    if (event.source !== $('player').contentWindow) return;
    if (event.data?.eventViewerIframeLoaded) {
      childReady = true;
      // csvText is the upstream translation-data channel. Our adapter handles
      // quoted CSV and attaches rows by frame index, including repeated text.
      post({ messageType: 'iframeJson', iframeJson: payload.tracks, csvText: payload.csvText });
    } else if (event.data?.gwsAdvAssetsReady) {
      clearTimeout(timer); assetsReady = true;
      $('player').hidden = false; $('message').hidden = true; $('language-bar').hidden = false;
      seek();
    } else if (event.data?.gwsAdvError) {
      fail('游戏 ADV 载入失败：' + event.data.gwsAdvError + '\n请检查游戏素材网络连接；未映射素材见左下角。');
    }
  });
  for (const button of document.querySelectorAll('[data-lang]')) button.onclick = () => post({ messageType: 'gwsAdvLanguage', language: Number(button.dataset.lang) });
  $('retry').onclick = load;
  load();
}
