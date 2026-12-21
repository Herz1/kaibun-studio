import { StandEngine } from './engine/StandEngine.js';
import {PerformanceLink,captionAt,captionPageInfo} from './performance.js';
import { stageMotion,presence } from './stage-motion.js';
import { CHAIN, drawChainPhone, preloadChain } from './chain/chain-phone.js';

import {drawPhoneUi, drawTears, fitItem, sampleItem, popupQuad, rectIntersectionArea, drawItemBackdrop, drawPlannedItem} from './cinema_fx.js';
import {resolveTimeStop, isTimeFrozenActor, timeStopFilter, drawTimeStop, drawStopWatermark,
  drawStopVignette, drawParticles, isSteinsFx, drawSteinsFx} from './cinema_fx.js';
import {isHeistFx, drawHeistFx, drawHeistBar, fxCovers} from './heist_fx.js';
const cinemaDurations = new Map([
  ['warm_fade', 1.45], ['light_leak_fade', 1.55], ['snow_dissolve', 1.65], ['crossfade', 1.35],
]);
let cinemaFxPromise;
function loadCinemaFx() {
  return cinemaFxPromise ??= import('./cinema_fx.js');
}


const CANVAS_W = 1920;
const CANVAS_H = 1080;
const FONT_FAMILY = '"Noto Sans SC", "Source Han Sans SC", "PingFang SC", "Microsoft YaHei", "Yu Gothic", sans-serif';
const CARD_UI = Object.freeze({
  ink: '#16131c',
  paper: '#f4efe6',
  crimson: '#8e1b2c',
  crimsonGlow: 'rgba(214,58,78,.55)',
  navy: '#1d2a4a',
  navyGlow: 'rgba(90,120,200,.5)',
  gold: '#d9b45a',
  dim: 'rgba(10,10,18,.55)',
  shadow: 'rgba(0,0,0,.45)',
  // 2026-12-14 Claude：本机没有 Yu Mincho / Noto Serif JP，回退到细字体后标题像空心字；Noto Serif TC 系统自带且有 900 字重
  titleFont: '"Shippori Mincho B1","Noto Serif JP","Noto Serif TC","Noto Serif SC","Yu Mincho",serif',
  titleDeep: '#4a0c18',
  titleDeepClose: '#121a33',
  titleWeight: 900,
  bodyFont: FONT_FAMILY,
});
const NO_LINE_START = /[，。！？、；：,.!?;:）」』”’…—]/;
const NEUTRAL_SPEAKERS = new Set([
  'narrator', 'all', 'chorus', 'crowd', 'mob', 'passerby', 'everyone',
  'tv', 'broadcast', 'radio', 'system', 'unknown', 'extra', 'teacher', 'clerk', 'student',
]);
const RAINBOW_COLORS = ['#eab2c0', '#f6e1a7', '#cbe4b8', '#b7daf2', '#d7c3ea'];
const BLOCKED_FX_ALWAYS = new Set(['crimson_impact', 'crimson_shock']);
const BLOCKED_FX_DEFAULT = new Set(['rain', 'blackout', 'spotlight', 'vignette', 'warm_lamp']);

const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const easeOutCubic = (t) => 1 - Math.pow(1 - clamp(t), 3);
const easeInOutQuad = (t) => {
  const k = clamp(t);
  return k < 0.5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
};
const nm_smoothstep = (t) => {
  const s = clamp(t);
  return s * s * (3 - 2 * s);
};
const nm_finite = (v, fallback) => (v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v)) ? Number(v) : fallback);

/** 判断当前工程是否启用新 Narcissuu 主题。旧主题（gal_pill/classic/未指定）一律返回 false。 */
function isNarcissuuTheme(project) {
  if (!project || typeof project !== 'object') return false;
  const theme = project.dialogueStyle?.theme;
  if (theme === 'narcissuu') return true;
  if (!theme && project.stylePreset === 'narcissuu') return true;
  return false;
}

/** 归一化 Narcissuu 预设配置（按细则 §11 路径读取，缺省按 format 分流默认值）。 */
export function resolveNarcissuuConfig(project) {
  const format = project?.format === 'ensemble28' ? 'ensemble28' : 'story';
  const isEnsemble = format === 'ensemble28';
  const style = project?.dialogueStyle || {};
  const stage = project?.stage || {};
  const mono = project?.monologue || {};
  const fieldSources = project?.fieldSources || {};
  const fromPreset = (path) => fieldSources[path] === 'preset:narcissuu';

  // F7 规范：按 DIAG-N1 §6 原片实测字形高 51–54px@1080p，默认字号 54px Bold（兼容旧预设落盘的 46/52px）
  const rawFontSize = nm_finite(style.fontSize, 54);
  const effFontSize = (rawFontSize === 46 || rawFontSize === 52) && fromPreset('dialogueStyle.fontSize') ? 54 : rawFontSize;
  const rawMaxChars = nm_finite(style.maxChars, 28);
  const effMaxChars = (rawMaxChars === 25 || rawMaxChars === 24) && fromPreset('dialogueStyle.maxChars') ? 28 : rawMaxChars;
  const rawHeadTop = nm_finite(stage.headTopMarginPct, 0.04);
  const effHeadTop = Math.abs(rawHeadTop - 0.06) < 1e-6 && fromPreset('stage.headTopMarginPct') ? 0.04 : rawHeadTop;
  const maxLines = Math.max(1, Math.min(3, Math.round(nm_finite(style.maxLines, 2))));
  const maxChars = Math.max(12, Math.min(34, Math.round(effMaxChars)));
  const defaultPageMaxChars = maxChars * maxLines;
  const rawPageMaxChars = nm_finite(style.pageMaxChars, defaultPageMaxChars);
  const effPageMaxChars = rawPageMaxChars === 30 && fromPreset('dialogueStyle.pageMaxChars')
    ? defaultPageMaxChars
    : rawPageMaxChars;
  // F10 规范：常规长停顿清屏阈值提升至 2.8s（兼容旧预设落盘的 1.2s 自动升级，保留人工显式覆盖）
  const rawClearPause = nm_finite(style.clearPauseMinSec, 2.8);
  const effClearPause = Math.abs(rawClearPause - 1.2) < 1e-6 && fromPreset('dialogueStyle.clearPauseMinSec')
    ? 2.8
    : rawClearPause;

  return {
    format,
    isEnsemble,
    isStory: !isEnsemble,
    caption: {
      mode: style.mode || 'zh',
      showSpeakerBadge: false, // 本主题恒为 false
      fitContent: style.fitContent !== false,
      minWidthPct: nm_finite(style.minWidthPct, isEnsemble ? 0.07 : 0.12),
      maxWidthPct: nm_finite(style.maxWidthPct, isEnsemble ? 0.88 : 0.86),
      bottomMarginPct: nm_finite(style.bottomMarginPct, isEnsemble ? 0.022 : 0.016),
      borderRadiusPx: nm_finite(style.borderRadiusPx, 12),
      bgAlpha: nm_finite(style.bgAlpha, isEnsemble ? 0.80 : 0.84),
      fontSize: clamp(effFontSize, 28, 72),
      fontWeight: Math.max(400, Math.min(900, Math.round(nm_finite(style.fontWeight, 700)))),
      strokeWidthPx: Math.max(0, nm_finite(style.strokeWidthPx, 4.8)),
      strokeColor: style.strokeColor || '#000000',
      lineHeightRatio: nm_finite(style.lineHeight, 1.32),
      maxLines,
      maxChars,
      pageMaxChars: Math.max(16, Math.min(Math.max(96, defaultPageMaxChars), Math.round(effPageMaxChars))),
      paddingX: 36,
      producerColor: style.producerColor || (isEnsemble ? '#3A3F47' : '#253664'),
      monologueColor: isEnsemble ? null : (style.monologueColor === null ? null : (style.monologueColor || '#333244')),
      neutralColor: style.neutralColor || (isEnsemble ? '#3A3F47' : '#545158'),
      // F7 规范：默认关闭 120ms 宽度缓动（瞬切换页），保留开关 widthTransitionSec
      widthTransitionSec: Math.max(0, nm_finite(style.widthTransitionSec, 0)),
      // F10 规范：常规长停顿清屏阈值 2.8s（原 1.2s）；换人淡入（actor_fade）清屏保持不变，均可通过开关覆盖
      clearOnLongPause: style.clearOnLongPause !== false,
      clearPauseMinSec: Math.max(0, effClearPause),
      clearPauseTailSec: Math.max(0, nm_finite(style.clearPauseTailSec, 0.35)),
      clearDuringActorFade: style.clearDuringActorFade !== false,
    },
    monologue: {
      vignetteEnabled: isEnsemble ? mono.vignetteEnabled === true : mono.vignetteEnabled !== false,
      vignetteFadeSec: Math.max(0, nm_finite(mono.vignetteFadeSec, 0.35)),
      fullScreenDimOpacity: 0, // C-01 禁止全屏压暗罩
    },
    stage: {
      defaultFraming: stage.defaultFraming || 'waist',
      headTopMarginPct: clamp(effHeadTop, 0.02, 0.16),
      waistScaleMult: 1.15,
      bgZoom: Math.max(0.5, nm_finite(stage.bgZoom, 1)),
      maxActors: Math.max(1, Math.min(6, Math.round(nm_finite(stage.maxActors, isEnsemble ? 1 : 6)))),
      producerSilhouette: stage.producerSilhouette !== undefined ? Boolean(stage.producerSilhouette) : !isEnsemble,
      // F10 规范：仅剧情篇剪影在入场/强震惊/致谢道歉三类节点触发轻动效，可由开关关闭
      silhouetteBeatMotion: isEnsemble
        ? false
        : (stage.silhouetteBeatMotion !== undefined
          ? Boolean(stage.silhouetteBeatMotion)
          : project?.performancePlugin?.silhouetteBeatMotion !== false),
      propOverlayEnabled: stage.propOverlayEnabled === true,
      phoneUiModes: Array.isArray(stage.phoneUiModes)
        ? stage.phoneUiModes
        : (isEnsemble ? [] : ['phone_side', 'phone_focus']),
      mangaFxEnabled: isEnsemble ? false : stage.mangaFxEnabled === true,
    },
    defaultBgBlurPx: isEnsemble ? 3.0 : 0,
  };
}

/** 判断某句在当前体裁下是否为内心独白。 */
function isNarcissuuMonologue(line, cfg) {
  if (!line || !cfg || cfg.isEnsemble) return false;
  if (line.monologue === false) return false;
  return line.monologue === true || line.voiceReverb === true;
}

/** 判断某句是否为纯沉默行（仅包含省略号/句点/空白）。 */
function isSilentEllipsisText(text) {
  const s = String(text || '').trim().replace(/^[（(]|[）)]$/g, '').trim();
  return s.length > 0 && /^[…\.・·]+$/.test(s);
}

/** 将角色代表色压暗到 Narcissuu 规范：L 锚定 0.20（范围 0.16–0.24，深色取下限、浅色取上限）、S = min(原 S × 0.45, 0.40)、色相不变，返回 { r, g, b }。 */
function darkenSpeakerColor(hex) {
  const clean = String(hex || '').trim().replace(/^#/, '');
  let r = 120, g = 105, b = 155;
  if (/^[0-9a-f]{6}$/i.test(clean)) {
    r = parseInt(clean.slice(0, 2), 16);
    g = parseInt(clean.slice(2, 4), 16);
    b = parseInt(clean.slice(4, 6), 16);
  } else if (/^[0-9a-f]{3}$/i.test(clean)) {
    r = parseInt(clean[0] + clean[0], 16);
    g = parseInt(clean[1] + clean[1], 16);
    b = parseInt(clean[2] + clean[2], 16);
  }
  const rn = r / 255, gn = g / 255, bn = b / 255;
  const max = Math.max(rn, gn, bn), min = Math.min(rn, gn, bn), d = max - min;
  let h = 0;
  let s = 0;
  const l = (max + min) / 2;
  if (d !== 0) {
    s = d / (1 - Math.abs(2 * l - 1));
    if (max === rn) h = 60 * (((gn - bn) / d) % 6);
    else if (max === gn) h = 60 * ((bn - rn) / d + 2);
    else h = 60 * ((rn - gn) / d + 4);
    if (h < 0) h += 360;
  }
  // F5 规范：L 锚定 0.20（范围 0.16–0.24，深色取下限、浅色取上限），S = min(原 S × 0.45, 0.40)，色相不变
  // 上下限收紧 0.002 以吸收 8-bit RGB 四舍五入量化误差，确保回算 HSL 严格落在 [0.16, 0.24] 且 S ≤ 0.40
  const s2 = clamp(Math.min(s * 0.45, 0.40), 0, 1);
  const l2 = clamp(0.20 + (l - 0.50) * 0.12, 0.162, 0.238);

  const c = (1 - Math.abs(2 * l2 - 1)) * s2;
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1));
  const m = l2 - c / 2;
  let r1 = 0, g1 = 0, b1 = 0;
  if (h < 60) [r1, g1, b1] = [c, x, 0];
  else if (h < 120) [r1, g1, b1] = [x, c, 0];
  else if (h < 180) [r1, g1, b1] = [0, c, x];
  else if (h < 240) [r1, g1, b1] = [0, x, c];
  else if (h < 300) [r1, g1, b1] = [x, 0, c];
  else [r1, g1, b1] = [c, 0, x];
  return {
    r: Math.round((r1 + m) * 255),
    g: Math.round((g1 + m) * 255),
    b: Math.round((b1 + m) * 255),
  };
}

function hexToRgb(hex, fallback = { r: 51, g: 50, b: 68 }) {
  const clean = String(hex || '').trim().replace(/^#/, '');
  if (/^[0-9a-f]{6}$/i.test(clean)) {
    return {
      r: parseInt(clean.slice(0, 2), 16),
      g: parseInt(clean.slice(2, 4), 16),
      b: parseInt(clean.slice(4, 6), 16),
    };
  }
  return fallback;
}

/** 计算 Narcissuu 字幕药丸底色（rgba 字符串）。 */
function resolveNarcissuuPillColor(project, line, catalog) {
  const cfg = resolveNarcissuuConfig(project);
  const alpha = cfg.caption.bgAlpha;
  if (isNarcissuuMonologue(line, cfg) && cfg.caption.monologueColor) {
    const rgb = hexToRgb(cfg.caption.monologueColor, { r: 51, g: 50, b: 68 });
    return `rgba(${rgb.r}, ${rgb.g}, ${rgb.b}, ${alpha})`;
  }
  const speakerId = line?.captionSpeaker || line?.soulSpeaker || line?.speaker || '';
  if (speakerId === 'producer') {
    const rgb = hexToRgb(cfg.caption.producerColor, { r: 37, g: 54, b: 100 });
    return `rgba(${rgb.r}, ${rgb.g}, ${rgb.b}, ${alpha})`;
  }
  if (!speakerId || NEUTRAL_SPEAKERS.has(speakerId) || line?.chorus === true || line?.unison === true) {
    const rgb = hexToRgb(cfg.caption.neutralColor, { r: 84, g: 81, b: 88 });
    return `rgba(${rgb.r}, ${rgb.g}, ${rgb.b}, ${alpha})`;
  }
  const character = catalog?.characters?.find((c) => c.id === speakerId);
  const rawColor = line?.speakerColor || character?.color;
  if (!rawColor) {
    const rgb = hexToRgb(cfg.caption.neutralColor, { r: 84, g: 81, b: 88 });
    return `rgba(${rgb.r}, ${rgb.g}, ${rgb.b}, ${alpha})`;
  }
  const rgb = darkenSpeakerColor(rawColor);
  return `rgba(${rgb.r}, ${rgb.g}, ${rgb.b}, ${alpha})`;
}

/** 独白文本自动补全角括号（已有外层全角/半角括号则不重复补）。 */
function formatNarcissuuText(rawText, isMonologue) {
  const text = String(rawText ?? '');
  if (!isMonologue) return text;
  const trimmed = text.trim();
  if (!trimmed) return text;
  if ((trimmed.startsWith('（') && trimmed.endsWith('）')) || (trimmed.startsWith('(') && trimmed.endsWith(')'))) {
    return trimmed;
  }
  return `（${trimmed}）`;
}

/** 按最大像素宽度与单行最大字数折行（最多 maxLines 行，尽量在标点处断行、避开行首标点且不劈裂成对省略号/破折号）。 */
function wrapNarcissuuRows(ctx, text, maxWidthPx, maxChars = 28, maxLines = 2) {
  const rows = [];
  const paragraphs = String(text ?? '').replaceAll('\r', '').split('\n');
  for (const para of paragraphs) {
    let chars = Array.from(para);
    if (!chars.length) {
      rows.push('');
      continue;
    }
    while (chars.length) {
      // 检查剩余是否直接在一行内放下
      const fullStr = chars.join('');
      if (chars.length <= maxChars && ctx.measureText(fullStr).width <= maxWidthPx) {
        rows.push(fullStr);
        break;
      }
      // 如果是最后允许的一行，尽量放下直到画布宽限（不硬截丢字，但控制在 maxWidthPx 内）
      if (rows.length >= maxLines - 1) {
        rows.push(fullStr);
        break;
      }
      // 找最大可放字数
      let fit = Math.min(chars.length, maxChars);
      while (fit > 1 && ctx.measureText(chars.slice(0, fit).join('')).width > maxWidthPx) {
        fit--;
      }
      // 优先在合理均衡区间内找标点自然断点（保证剩余行也不超长，且不劈裂 ……/——）
      const minCut = Math.min(fit, Math.max(6, chars.length - fit));
      const searchFloor = Math.max(minCut, Math.min(fit - 2, Math.floor(chars.length * 0.42)));
      let cut = -1;
      const isPairMid = (pos) => pos > 0 && pos < chars.length
        && ((chars[pos - 1] === '…' && chars[pos] === '…') || (chars[pos - 1] === '—' && chars[pos] === '—'));
      for (const floor of [searchFloor, minCut]) {
        for (let i = fit; i >= floor; i--) {
          if (isPairMid(i)) continue;
          if (/[，。！？、；：,.!?;:…—\s]/.test(chars[i - 1])) {
            cut = i;
            break;
          }
        }
        if (cut > 0) break;
      }
      if (cut < 0) cut = fit;
      // 避开行首标点禁则与成对省略号/破折号劈裂
      while (cut > 2 && (isPairMid(cut) || (cut < chars.length && NO_LINE_START.test(chars[cut])))) {
        cut--;
      }
      rows.push(chars.slice(0, cut).join(''));
      chars = chars.slice(cut);
    }
    if (rows.length >= maxLines) break;
  }
  return rows.length ? rows.slice(0, maxLines) : [''];
}

function measurePillWidth(ctx, text, cfg, isMonologue) {
  const c = cfg.caption;
  const formatted = formatNarcissuuText(text, isMonologue);
  const minW = Math.round(c.minWidthPct * CANVAS_W);
  const maxW = Math.round(c.maxWidthPct * CANVAS_W);
  const maxTextW = Math.max(100, maxW - c.paddingX * 2);
  const rows = wrapNarcissuuRows(ctx, formatted, maxTextW, c.maxChars, c.maxLines);
  const widest = Math.max(0, ...rows.map((r) => ctx.measureText(r).width));
  return {
    rows,
    width: clamp(Math.ceil(widest) + c.paddingX * 2, minW, maxW),
  };
}

/** 判断 Narcissuu 字幕当前是否应清屏留白（长 postGap 停顿或换人淡入 actor_fade 期间）。 */
export function shouldHideNarcissuuCaption(project, scene, timingData, current, timing, time, local, stillText, narcTrans) {
  if (stillText) return false;
  const cfg = resolveNarcissuuConfig(project);
  const c = cfg.caption;
  const line = current?.data;
  if (!line) return true;

  // 1) 换人淡入（actor_fade）与场首 actorFade 期间清屏
  if (c.clearDuringActorFade) {
    if (narcTrans?.type === 'actor_fade' && (timing?.transitionDuration || 0) > 0
      && time < timing.start + timing.transitionDuration) {
      return true;
    }
    const entranceStart = (timing?.start || 0) + (timing?.backgroundPause || 0);
    if ((timing?.actorFade || 0) > 0 && time < entranceStart + timing.actorFade) {
      return true;
    }
    // 下一场为 actor_fade 时，本场末句尾帧提前清屏，避免 previousFrame 携旧字幕一同淡出
    const nextScene = project?.scenes?.[current.scene + 1];
    const nextTrans = nextScene ? normalizeNarcissuuTransition(nextScene, project) : null;
    const isLastLine = current.line >= ((scene?.lines?.length || 1) - 1);
    if (isLastLine && nextTrans?.type === 'actor_fade'
      && !line.skipTts && !line.silentLine && !isSilentEllipsisText(line.translation || line.text)) {
      const duration = Math.max(0, Number(line.duration || (current.end - current.start) || 0));
      const explicitGap = line.postGap !== undefined && line.postGap !== null && line.postGap !== '' && Number.isFinite(Number(line.postGap))
        ? Number(line.postGap) : null;
      const audioDur = Number(line.audioDuration);
      const speechEnd = Number.isFinite(audioDur) && audioDur > 0
        ? Math.min(duration, audioDur)
        : (explicitGap !== null ? Math.max(0, duration - explicitGap) : duration);
      const clearAt = Math.min(speechEnd + c.clearPauseTailSec, Math.max(0, duration - 0.15));
      if (duration > 0.3 && local >= clearAt) {
        return true;
      }
    }
  }

  // 2) postGap ≥ clearPauseMinSec（默认 2.8s）长停顿期间清屏留白
  if (c.clearOnLongPause && c.clearPauseMinSec > 0) {
    if (line.skipTts || line.silentLine || isSilentEllipsisText(line.translation || line.text)) {
      return false;
    }
    const duration = Math.max(0, Number(line.duration || (current.end - current.start) || 0));
    const explicitGap = line.postGap !== undefined && line.postGap !== null && line.postGap !== '' && Number.isFinite(Number(line.postGap))
      ? Number(line.postGap) : null;
    const audioDur = Number(line.audioDuration);
    let speechEnd = null;
    if (Number.isFinite(audioDur) && audioDur > 0) {
      speechEnd = Math.min(duration, audioDur);
    } else if (explicitGap !== null) {
      speechEnd = Math.max(0, duration - explicitGap);
    }
    if (speechEnd !== null) {
      const tailGap = Math.max(0, duration - speechEnd);
      const effectiveGap = explicitGap !== null ? Math.min(explicitGap, tailGap + 0.05) : tailGap;
      if (effectiveGap >= c.clearPauseMinSec - 1e-6 && local >= speechEnd + c.clearPauseTailSec) {
        return true;
      }
    }
  }

  return false;
}

/** 绘制 Narcissuu 字幕药丸（1920×1080 坐标系）。 */
export function drawNarcissuuCaption(ctx, project, line, catalog, local, stillText, pageInfo) {
  const cfg = resolveNarcissuuConfig(project);
  const c = cfg.caption;
  const isMono = isNarcissuuMonologue(line, cfg);
  const pageText = pageInfo?.text ?? (c.mode === 'original' ? (line.text || '') : (line.translation || line.text || ''));
  if (!String(pageText).trim()) return;

  ctx.save();
  ctx.font = `${c.fontWeight} ${c.fontSize}px ${FONT_FAMILY}`;
  const currentMeasure = measurePillWidth(ctx, pageText, cfg, isMono);
  let pillW = currentMeasure.width;

  // 换页时药丸宽度缓动（F7 默认 widthTransitionSec = 0 瞬切，保留开关）
  if (!stillText && c.widthTransitionSec > 0 && pageInfo?.prevText && Number.isFinite(pageInfo.pageStart)) {
    const elapsedInPage = local - pageInfo.pageStart;
    if (elapsedInPage >= 0 && elapsedInPage < c.widthTransitionSec) {
      const prevMeasure = measurePillWidth(ctx, pageInfo.prevText, cfg, Boolean(pageInfo.prevMonologue ?? isMono));
      const k = easeOutCubic(elapsedInPage / c.widthTransitionSec);
      pillW = prevMeasure.width + (currentMeasure.width - prevMeasure.width) * k;
    }
  }

  const rows = currentMeasure.rows;
  const rowCount = rows.length;
  // 规范（F7）：fontSize=54 Bold（实测字形高 51–54px@1080p）时单行 116px（∈ 108–119）、两行 188px（∈ 173–216）
  const scaleRatio = c.fontSize / 54;
  const pillH = rowCount <= 1
    ? Math.round(116 * scaleRatio)
    : rowCount === 2
      ? Math.round(188 * scaleRatio)
      : Math.round((188 + (rowCount - 2) * 72) * scaleRatio);

  const bottomMarginPx = Math.round(c.bottomMarginPct * CANVAS_H);
  const left = (CANVAS_W - pillW) / 2;
  const top = CANVAS_H - bottomMarginPx - pillH;
  const radius = Math.min(c.borderRadiusPx, pillH / 2, pillW / 2);

  // 药丸底色（无描边外框）
  const testimony = resolveCardOverlayTestimony(line, local);
  if (testimony?.shakeX) ctx.translate(testimony.shakeX, 0);
  ctx.fillStyle = resolveNarcissuuPillColor(project, line, catalog);
  ctx.beginPath();
  ctx.roundRect(left, top, pillW, pillH, radius);
  ctx.fill();
  if (testimony) drawCardOverlayTestimonyBoxDecor(ctx, left, top, pillW, pillH, radius);

  // 沿当前药丸圆角底板裁剪文字：文字绝不超出底板，且不横向压扁
  ctx.save();
  ctx.beginPath();
  ctx.roundRect(left, top, pillW, pillH, radius);
  ctx.clip();

  // 文字：白色 #FFFFFF，700 Bold 黑体，默认 52px，实黑外描边（4.8px @ 1080p）先描边再填白字
  ctx.fillStyle = '#FFFFFF';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.lineJoin = 'round';
  ctx.miterLimit = 2;
  const strokeW = c.strokeWidthPx > 0 ? Math.max(1, Number((c.strokeWidthPx * scaleRatio).toFixed(2))) : 0;
  ctx.lineWidth = strokeW;
  ctx.strokeStyle = c.strokeColor;

  const lineStep = c.fontSize * c.lineHeightRatio;
  const centerY = top + pillH / 2;
  const firstY = centerY - ((rowCount - 1) * lineStep) / 2;
  const finalMaxInnerW = Math.max(40, currentMeasure.width - c.paddingX * 2);
  const hlTerms = testimony ? (c.mode === 'original' ? testimony.hlJa : testimony.hlZh) : null;
  rows.forEach((row, i) => {
    const w = ctx.measureText(row).width;
    const y = firstY + i * lineStep;
    const limitW = w > finalMaxInnerW + 2 ? finalMaxInnerW : undefined;
    if (testimony && hlTerms?.length) {
      drawCardOverlayTestimonyRow(ctx, row, CANVAS_W / 2, y, 'center', c.fontSize, hlTerms, {
        strokeWidth: strokeW,
        strokeColor: c.strokeColor,
        fillColor: '#FFFFFF',
        shadow: strokeW > 0 ? { color: 'rgba(0, 0, 0, 0.35)', offsetX: 0, offsetY: 1, blur: 2 } : null,
        maxWidth: limitW,
      });
      return;
    }
    if (strokeW > 0) {
      ctx.shadowColor = 'rgba(0, 0, 0, 0.35)';
      ctx.shadowOffsetX = 0;
      ctx.shadowOffsetY = 1;
      ctx.shadowBlur = 2;
      if (limitW !== undefined) ctx.strokeText(row, CANVAS_W / 2, y, limitW);
      else ctx.strokeText(row, CANVAS_W / 2, y);
    }
    // 填充阶段关闭阴影，保持白字笔画锐利清透
    ctx.shadowColor = 'transparent';
    ctx.shadowOffsetX = 0;
    ctx.shadowOffsetY = 0;
    ctx.shadowBlur = 0;
    if (limitW !== undefined) ctx.fillText(row, CANVAS_W / 2, y, limitW);
    else ctx.fillText(row, CANVAS_W / 2, y);
  });
  ctx.restore();
  if (testimony && testimony.strikeProgress >= 0) {
    drawCardOverlayTestimonyStrike(ctx, left, top, pillW, pillH, testimony.strikeProgress);
  }
  ctx.restore();
}

/** 计算当前时刻的独白边缘暗角淡入淡出系数（0..1），支持跨连续独白句不闪烁。 */
function resolveMonologueVignetteAlpha(project, scene, timingData, current, time, local) {
  const cfg = resolveNarcissuuConfig(project);
  if (!cfg.monologue.vignetteEnabled) return 0;
  const line = current?.data;
  if (!line || !isNarcissuuMonologue(line, cfg)) return 0;

  const fade = cfg.monologue.vignetteFadeSec;
  if (fade <= 0) return 1;

  const idx = current.line;
  const prevLine = idx > 0 ? scene?.lines?.[idx - 1] : null;
  const nextLine = idx + 1 < (scene?.lines?.length || 0) ? scene.lines[idx + 1] : null;
  const prevItem = prevLine ? timingData?.items?.find((e) => e.scene === current.scene && e.line === idx - 1) : null;
  const nextItem = nextLine ? timingData?.items?.find((e) => e.scene === current.scene && e.line === idx + 1) : null;

  const prevContinuous = Boolean(prevLine && isNarcissuuMonologue(prevLine, cfg) && prevItem && (current.start - prevItem.end) <= 1.2);
  const nextContinuous = Boolean(nextLine && isNarcissuuMonologue(nextLine, cfg) && nextItem && (nextItem.start - current.end) <= 1.2);

  if (time < current.start) {
    return prevContinuous ? 1 : 0;
  }

  const dur = Math.max(0.05, Number(line.duration || (current.end - current.start) || 3));
  const fadeIn = prevContinuous ? 1 : nm_smoothstep(local / fade);
  const fadeOut = nextContinuous ? 1 : nm_smoothstep((dur - local) / fade);
  return clamp(Math.min(fadeIn, fadeOut), 0, 1);
}

/** 绘制独白边缘暗角（仅剧情篇 C-01：左右 12% 宽、上下 8% 高，边缘 alpha 0.20 → 内侧 0，中心不变）。 */
function drawNarcissuuMonologueVignette(ctx, project, scene, timingData, current, time, local) {
  const factor = resolveMonologueVignetteAlpha(project, scene, timingData, current, time, local);
  if (factor <= 0.001) return;

  const edgeAlpha = 0.20 * factor;
  const sideW = CANVAS_W * 0.12; // 230.4 px
  const vertH = CANVAS_H * 0.08; // 86.4 px

  ctx.save();
  ctx.filter = 'none';

  // 左边缘
  const leftG = ctx.createLinearGradient(0, 0, sideW, 0);
  leftG.addColorStop(0, `rgba(0, 0, 0, ${edgeAlpha})`);
  leftG.addColorStop(1, 'rgba(0, 0, 0, 0)');
  ctx.fillStyle = leftG;
  ctx.fillRect(0, 0, sideW, CANVAS_H);

  // 右边缘
  const rightG = ctx.createLinearGradient(CANVAS_W, 0, CANVAS_W - sideW, 0);
  rightG.addColorStop(0, `rgba(0, 0, 0, ${edgeAlpha})`);
  rightG.addColorStop(1, 'rgba(0, 0, 0, 0)');
  ctx.fillStyle = rightG;
  ctx.fillRect(CANVAS_W - sideW, 0, sideW, CANVAS_H);

  // 上边缘
  const topG = ctx.createLinearGradient(0, 0, 0, vertH);
  topG.addColorStop(0, `rgba(0, 0, 0, ${edgeAlpha})`);
  topG.addColorStop(1, 'rgba(0, 0, 0, 0)');
  ctx.fillStyle = topG;
  ctx.fillRect(0, 0, CANVAS_W, vertH);

  // 下边缘
  const botG = ctx.createLinearGradient(0, CANVAS_H, 0, CANVAS_H - vertH);
  botG.addColorStop(0, `rgba(0, 0, 0, ${edgeAlpha})`);
  botG.addColorStop(1, 'rgba(0, 0, 0, 0)');
  ctx.fillStyle = botG;
  ctx.fillRect(0, CANVAS_H - vertH, CANVAS_W, vertH);

  ctx.restore();
}

/** 剧情篇站位自动分配（2 人 0.28/0.72；3 人 0.19/0.50/0.81；4–6 人 0.10–0.90 均分）。 */
function defaultSlotsForCount(count) {
  if (count <= 1) return [0.50];
  if (count === 2) return [0.28, 0.72];
  if (count === 3) return [0.19, 0.50, 0.81];
  const n = Math.min(6, count);
  return Array.from({ length: n }, (_, i) => 0.10 + (0.80 * i) / (n - 1));
}

function isSilhouetteActor(member, cfg, catalog) {
  if (!member) return false;
  if (member.silhouette === true || member.type === 'silhouette') return true;
  if (member.character === 'producer' && cfg.stage.producerSilhouette) return true;
  return Boolean(catalog?.silhouettes?.[member.character]);
}

/** 查找场景级 shotPlan（支持按 lineId / lineIndex / start..end 匹配，硬切 0 帧过渡）。 */
function findShotOverride(scene, line, lineIndex, time, timing) {
  if (line?.shot && typeof line.shot === 'object') return line.shot;
  const plan = scene?.shotPlan;
  if (!Array.isArray(plan) || !plan.length) return null;
  const sceneTime = Math.max(0, time - (timing?.start || 0));
  for (let i = plan.length - 1; i >= 0; i--) {
    const s = plan[i];
    if (!s || typeof s !== 'object') continue;
    if (s.lineId !== undefined && s.lineId === line?.id) return s;
    if (s.lineIndex !== undefined && Number(s.lineIndex) === lineIndex) return s;
    if (Array.isArray(s.lines) && (s.lines.includes(line?.id) || s.lines.includes(lineIndex))) return s;
    if (s.start !== undefined) {
      const st = Number(s.start);
      const ed = s.end !== undefined ? Number(s.end) : Infinity;
      if (sceneTime >= st && sceneTime < ed) return s;
    }
  }
  return null;
}

/** 解析 Narcissuu 主题下的实际同屏演员、站位与景别。 */
function resolveNarcissuuCast(project, scene, line, lineIndex, time, timing, baseCast, catalog, phoneLayout) {
  const cfg = resolveNarcissuuConfig(project);
  const shot = findShotOverride(scene, line, lineIndex, time, timing);

  let cast = Array.isArray(baseCast) ? baseCast.map((m) => ({ ...m })) : [];

  // 同场正反打 shotPlan 硬切覆盖
  const shotActors = shot?.activeCast || shot?.cast || shot?.actors;
  if (Array.isArray(shotActors)) {
    const pool = [...cast, ...(scene?.cast || [])];
    cast = shotActors.map((item) => {
      if (typeof item === 'string') {
        const found = pool.find((m) => m.character === item);
        return found ? { ...found } : { character: item };
      }
      const found = pool.find((m) => m.character === item.character);
      return found ? { ...found, ...item } : { ...item };
    }).filter((m) => m.hidden !== true);
  }

  // 上限人数截断（28 人合集锁定 1 人；剧情篇上限 6 人）
  if (cfg.isEnsemble) {
    if (cast.length > 1) {
      const speaker = cast.find((m) => m.character === line?.speaker);
      cast = [speaker || cast[0]];
    }
  } else if (cast.length > cfg.stage.maxActors) {
    cast = cast.slice(0, cfg.stage.maxActors);
  }

  // 计算站位
  if (cfg.isEnsemble) {
    // 28 人合集强制锁死中心 x = 0.50
    cast = cast.map((m) => ({
      ...m,
      x: 0.50,
      framing: m.framing === 'chest' ? 'chest' : (cfg.stage.defaultFraming === 'chest' ? 'chest' : 'waist'),
      silhouette: m.silhouette === true || m.type === 'silhouette',
    }));
    return cast;
  }

  // 剧情篇：判断当前 cast 是否缺少显式区分的 x 坐标
  const needAutoLayout = cast.length > 1 && (
    cast.some((m) => m.x === undefined || m.x === null) ||
    new Set(cast.map((m) => Number(m.x).toFixed(2))).size < cast.length
  );

  if (cast.length === 1) {
    const m = cast[0];
    if (m.x === undefined || m.x === null) m.x = 0.50;
    // 有人同屏右侧手机模式：单人未显式左移时自动挪到 0.35 避让手机卡
    if (phoneLayout === 'phone_side' && Number(m.x) >= 0.45) {
      m.x = 0.35;
    }
  } else if (needAutoLayout) {
    const slots = defaultSlotsForCount(cast.length);
    // 双人同屏且有制作人/剪影时，剪影默认站左侧 0.28
    if (cast.length === 2) {
      const silIdx = cast.findIndex((m) => isSilhouetteActor(m, cfg, catalog));
      if (silIdx === 1 && !isSilhouetteActor(cast[0], cfg, catalog)) {
        const tmp = cast[0];
        cast[0] = cast[1];
        cast[1] = tmp;
      }
    }
    cast.forEach((m, i) => {
      m.x = slots[i] ?? 0.50;
    });
  }

  // 景别：4–6 人自动切 knees；1–3 人默认 waist（支持 shot.framing / member.framing 覆盖）
  const autoGroupFraming = cast.length >= 4 ? 'knees' : cfg.stage.defaultFraming;
  cast = cast.map((m) => ({
    ...m,
    framing: shot?.framing || (cast.length >= 4 && !m.framingManual ? 'knees' : (m.framing || autoGroupFraming || 'waist')),
    silhouette: isSilhouetteActor(m, cfg, catalog),
  }));

  return cast;
}

/** 计算头顶留白偏移量（px@1080p），使人物头顶严格对齐 headTopMarginPct（默认 0.04）。 */
function resolveNarcissuuHeadroomOffset(engine, member, headTopMarginPct = 0.04) {
  if (!engine?.pose?.bounds) return 0;
  // 若数据显式指定了非 0 的 y 偏移，尊重数据
  if (member?.y !== undefined && member?.y !== null && Number(member.y) !== 0) return 0;
  const framing = engine.framing || 'waist';
  if (framing === 'full') return 0;
  const framingHeight = { knees: 0.85, waist: 0.66, chest: 0.52, face: 0.36 }[framing] || 0.66;
  const bounds = engine.pose.bounds;
  const refAspect = engine.referenceAspect || 700 / 1080;
  const viewH = framing === 'face'
    ? bounds.height * framingHeight
    : Math.max(bounds.height * framingHeight, (bounds.width * 0.7) / refAspect);
  // StandEngine 中 HEADROOM 固定为 0.03 * bounds.height
  const currentHeadRatio = (bounds.height * 0.03) / Math.max(1e-4, viewH);
  const scale = Number(member?.scale || 1);
  return (headTopMarginPct - currentHeadRatio) * CANVAS_H * scale;
}

/** 计算 Narcissuu 主题下立绘绘制矩形：腰上景别以人物中线与画面底边为锚整体放大 15%，并保证头顶留白对齐 headTopMarginPct（默认 0.04）。 */
function resolveNarcissuuActorRect(engine, member, baseRect, headTopMarginPct = 0.04, waistScaleMult = 1.15) {
  const framing = engine?.framing || member?.framing || 'waist';
  const zoom = framing === 'waist' ? waistScaleMult : 1;
  const cx = baseRect.x + baseRect.w / 2;
  const w = baseRect.w * zoom;
  const h = baseRect.h * zoom;
  const x = cx - w / 2;
  if (zoom <= 1) {
    const y = baseRect.y + resolveNarcissuuHeadroomOffset(engine, member, headTopMarginPct);
    return { x, y, w, h };
  }
  // 以画面底边 CANVAS_H 为锚向上放大；放大后超出底边的部分自然裁掉
  let y = CANVAS_H - (CANVAS_H - baseRect.y) * zoom;
  if (engine?.pose?.bounds && framing !== 'full') {
    const framingHeight = { knees: 0.85, waist: 0.66, chest: 0.52, face: 0.36 }[framing] || 0.66;
    const bounds = engine.pose.bounds;
    const refAspect = engine.referenceAspect || 700 / 1080;
    const viewH = framing === 'face'
      ? bounds.height * framingHeight
      : Math.max(bounds.height * framingHeight, (bounds.width * 0.7) / refAspect);
    const currentHeadRatio = (bounds.height * 0.03) / Math.max(1e-4, viewH);
    const effScale = Number(member?.scale || 1) * zoom;
    const headInCanvas = 270 + currentHeadRatio * CANVAS_H;
    const targetHeadY = headTopMarginPct * CANVAS_H;
    if (y + headInCanvas * effScale < targetHeadY) {
      y = targetHeadY - headInCanvas * effScale;
    }
  }
  return { x, y, w, h };
}

/** Narcissuu 镜头解析：不做持续推拉；爆点仅允许 0–1 次瞬时放大 1.28× 或 1.55×（0.18s ease-out）。 */
function resolveNarcissuuCamera(project, scene, line, local) {
  const burst = line?.burstZoom ?? line?.camera;
  const shotZoom = typeof line?.shot === 'object' ? line.shot?.zoom : undefined;
  let targetZoom = 1;
  let pivotY = 480;

  const parseTarget = (v) => {
    if (v === 'approach' || v === 'near' || v === 'burst_near') return 1.28;
    if (v === 'closeup' || v === 'face' || v === 'burst_face' || v === 'duilian') return 1.55;
    if (typeof v === 'number' && Number.isFinite(v) && v > 1.01) return v;
    if (v && typeof v === 'object') {
      if (v.preset === 'approach' || v.preset === 'near') return 1.28;
      if (v.preset === 'closeup' || v.preset === 'face') return 1.55;
      if (v.instant === true || v.burst === true || (Number(v.duration) > 0 && Number(v.duration) <= 0.35)) {
        return nm_finite(v.toZoom ?? v.zoom, 1);
      }
      if (v.zoom !== undefined && v.fromZoom === undefined && v.toZoom === undefined) {
        return nm_finite(v.zoom, 1);
      }
    }
    return 1;
  };

  targetZoom = parseTarget(burst);
  if (targetZoom === 1 && shotZoom !== undefined) {
    targetZoom = parseTarget(shotZoom);
  }
  if (targetZoom <= 1.001) {
    return { zoom: 1, panX: 0, panY: 0, pivotY: 480 };
  }

  // 限制在规范两档或显式值，默认 0.18 s ease-out 进入
  const enterSec = (burst && typeof burst === 'object' && Number.isFinite(Number(burst.duration)))
    ? clamp(Number(burst.duration), 0.05, 0.35)
    : 0.18;
  const k = easeOutCubic(local / enterSec);
  const zoom = 1 + (targetZoom - 1) * k;
  // 放大时锚点靠近面部上方，确保怼脸 1.55× 时头顶留白约 1%–2% 而不切头
  pivotY = targetZoom >= 1.45 ? 160 : 260;
  return { zoom, panX: 0, panY: 0, pivotY };
}

/** 在剪影角色头部绘制剧情道具（如好感度眼镜），不受纯黑剪影滤镜影响。 */
function drawSilhouetteAccessories(ctx, rect, accessories, member = null, fx = null) {
  if (!Array.isArray(accessories) || !accessories.length || !rect) return;
  for (const acc of accessories) {
    if (acc?.kind === 'scarf') {
      fx.drawProducerScarf(ctx, rect, acc, member);
      continue;
    }
    if (acc?.kind !== 'glasses') continue;
    ctx.save();
    ctx.filter = 'none';
    // producer.png (1024×1536) 头部主干：头顶 y≈0.006h、下巴 y≈0.180h（头高 0.174h），太阳穴头宽约 0.235w，脸中线 x≈0.481w
    const headTopY = rect.y + rect.h * 0.006;
    const headH = rect.h * 0.174;
    const headW = rect.w * 0.235;
    const cx = rect.x + rect.w * 0.481;
    // 眼线高度：头顶下约 45% 头高（≈ rect.y + 0.0843 * rect.h）
    const eyeY = headTopY + headH * 0.45;
    const frameColor = '#D9DDE3';

    const isBackView = Boolean(
      acc?.back === true || acc?.backView === true ||
      acc?.facing === 'back' || acc?.view === 'back' || acc?.side === 'back' ||
      member?.back === true || member?.backView === true ||
      member?.facing === 'back' || member?.view === 'back' ||
      member?.pose === 'back' || member?.silhouetteView === 'back'
    );

    if (isBackView) {
      // 背面镜头（剪影背对）：不画镜片与鼻梁，仅在头两侧画 1.5 px 镜腿短线
      const halfHeadW = headW * 0.5;
      const templeLen = Math.max(8, headW * 0.10);
      const inset = templeLen * 0.35;
      ctx.strokeStyle = frameColor;
      ctx.lineWidth = 1.5;
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.moveTo(cx - halfHeadW - (templeLen - inset), eyeY - 1);
      ctx.lineTo(cx - halfHeadW + inset, eyeY + 1);
      ctx.moveTo(cx + halfHeadW - inset, eyeY + 1);
      ctx.lineTo(cx + halfHeadW + (templeLen - inset), eyeY - 1);
      ctx.stroke();
      ctx.restore();
      continue;
    }

    // F5 规范：两片镜总宽 = 剪影头宽 × 0.40，单片高 = 单片宽 × 0.55，圆角 4 px，细银框 2.5 px + 深色镜片，鼻梁 1.5 px
    const totalW = headW * 0.40;
    const bridgeW = totalW * 0.14;
    const lensW = (totalW - bridgeW) / 2;
    const lensH = lensW * 0.55;
    const leftX = cx - totalW / 2;
    const rightX = cx + bridgeW / 2;
    const topY = eyeY - lensH / 2;
    const r = Math.min(4, lensH / 2, lensW / 2);

    // 两侧细镜腿（1.5 px）
    const templeLen = Math.min(lensW * 0.35, (headW - totalW) * 0.32);
    ctx.strokeStyle = frameColor;
    ctx.lineWidth = 1.5;
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.moveTo(leftX - templeLen, topY + lensH * 0.24);
    ctx.lineTo(leftX, topY + lensH * 0.30);
    ctx.moveTo(rightX + lensW, topY + lensH * 0.30);
    ctx.lineTo(rightX + lensW + templeLen, topY + lensH * 0.24);
    ctx.stroke();

    // 左右镜片（深色半透填充 + 2.5 px 细银框）
    for (const lx of [leftX, rightX]) {
      ctx.fillStyle = 'rgba(20, 20, 24, 0.55)';
      ctx.beginPath();
      ctx.roundRect(lx, topY, lensW, lensH, r);
      ctx.fill();

      ctx.strokeStyle = frameColor;
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      ctx.roundRect(lx, topY, lensW, lensH, r);
      ctx.stroke();
    }

    // 鼻梁细线（1.5 px）
    ctx.strokeStyle = frameColor;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(leftX + lensW, topY + lensH * 0.35);
    ctx.lineTo(rightX, topY + lensH * 0.35);
    ctx.stroke();
    ctx.restore();
  }
}

/** 当数据标记 silhouette: true 但 catalog 未提供外部剪影图片时，程序绘制纯黑日系剪影立绘。 */
function drawFallbackSilhouette(ctx, member, headTopMarginPct = 0.04, waistScaleMult = 1.15) {
  const isWaist = !member?.framing || member.framing === 'waist';
  const zoom = isWaist ? waistScaleMult : 1;
  const scale = Number(member?.scale || 1) * zoom;
  const cx = Number(member?.x ?? 0.5) * CANVAS_W;
  const topY = headTopMarginPct * CANVAS_H;
  const isFemale = /mother|mom|mama|sister|girl|woman|female|母|妹|女/i.test(String(member?.character || member?.gender || ''));

  ctx.save();
  ctx.translate(cx, topY);
  ctx.scale(scale * (member?.flip ? -1 : 1), scale);
  ctx.fillStyle = '#06070a';

  // 头部与发型轮廓（宽约 190，高约 230）
  ctx.beginPath();
  ctx.ellipse(0, 125, isFemale ? 86 : 82, 108, 0, 0, Math.PI * 2);
  ctx.fill();

  if (isFemale) {
    // 女性及肩长发轮廓
    ctx.beginPath();
    ctx.moveTo(-98, 105);
    ctx.bezierCurveTo(-115, 220, -135, 360, -118, 450);
    ctx.lineTo(118, 450);
    ctx.bezierCurveTo(135, 360, 115, 220, 98, 105);
    ctx.arc(0, 105, 98, 0, Math.PI, true);
    ctx.closePath();
    ctx.fill();
  } else {
    // 男性短发微碎轮廓（参考制作人剪影）
    ctx.beginPath();
    ctx.moveTo(-88, 118);
    ctx.bezierCurveTo(-96, 40, -68, -2, 0, -6);
    ctx.bezierCurveTo(72, -2, 96, 42, 88, 118);
    ctx.lineTo(74, 155);
    ctx.lineTo(-74, 155);
    ctx.closePath();
    ctx.fill();
  }

  // 颈部
  const neckW = isFemale ? 38 : 48;
  ctx.fillRect(-neckW, 210, neckW * 2, 95);

  // 肩部与躯干（直抵画底）
  const shoulderW = isFemale ? 190 : 255;
  const waistW = isFemale ? 155 : 220;
  ctx.beginPath();
  ctx.moveTo(-neckW, 275);
  ctx.quadraticCurveTo(-shoulderW * 0.72, 290, -shoulderW, 380);
  ctx.lineTo(-shoulderW - 22, 1080);
  ctx.lineTo(shoulderW + 22, 1080);
  ctx.lineTo(shoulderW, 380);
  ctx.quadraticCurveTo(shoulderW * 0.72, 290, neckW, 275);
  ctx.closePath();
  ctx.fill();

  // 微微收腰以增加剪影立体感
  ctx.fillStyle = '#06070a';
  ctx.fillRect(-waistW, 560, waistW * 2, 520);

  ctx.restore();
}

/** 归一化场景转场配置（兼容字符串与对象，禁用 stripes，补齐五种转场默认时长）。 */
function normalizeNarcissuuTransition(scene, project) {
  const raw = scene?.transition;
  if (!raw || raw === 'none') return { type: 'none', duration: 0, text: '' };

  const type = typeof raw === 'string' ? raw : (raw.type || 'none');
  if (!type || type === 'none' || type === 'stripes') {
    // Narcissuu 主题下强制禁用旧 stripes 彩带
    return { type: 'none', duration: 0, text: '' };
  }

  const defaults = {
    actor_fade: 1.35,
    fade_black: 1.5,
    rainbow_wipe: 0.7,
    slide_push: 0.5,
    clock_interlude: 2.0,
    fade: 0.6,
    dissolve: 0.6,
    white: 0.6,
  };
  const obj = typeof raw === 'object' ? raw : {};
  const duration = clamp(nm_finite(obj.duration, cinemaDurations.get(obj.type) ?? defaults[type] ?? 0.6), 0, 5);
  const text = obj.text || obj.timeText || obj.label || obj.title || '';
  return { type, duration, text, raw: obj };
}

/** 计算 actor_fade 期间当前新场景人物的 alpha 乘子（前 1.0s 隐藏，1.0~1.35s 淡入）。 */
function resolveActorFadeAlpha(trans, elapsed) {
  if (!trans || trans.type !== 'actor_fade' || trans.duration <= 0) return 1;
  if (elapsed < 0 || elapsed >= trans.duration) return 1;
  const outDur = trans.duration * (0.35 / 1.35);
  const holdDur = trans.duration * (0.65 / 1.35);
  const inStart = outDur + holdDur;
  const inDur = Math.max(0.01, trans.duration - inStart);
  if (elapsed < inStart) return 0;
  return clamp((elapsed - inStart) / inDur, 0, 1);
}

/** 绘制 Narcissuu 五种规范转场（在 1920×1080 坐标系内调用，或自动缩放至画布尺寸）。 */
function drawNarcissuuTransition(ctx, canvas, previousFrame, trans, progress) {
  if (!trans || trans.type === 'none' || trans.duration <= 0) return;
  const w = canvas.width;
  const h = canvas.height;
  const p = clamp(progress, 0, 1);

  ctx.save();
  if (trans.type === 'actor_fade') {
    // 0~0.35s 旧人淡出（同景下叠加 previousFrame 从 1→0）；0.35~1.00s 纯空景；1.00~1.35s 新人淡入（已在人物层处理）
    const outFrac = 0.35 / 1.35;
    if (p < outFrac && previousFrame) {
      ctx.globalAlpha = 1 - p / outFrac;
      ctx.drawImage(previousFrame, 0, 0, w, h);
    }
  } else if (trans.type === 'fade_black') {
    // 总 1.5s：前 0.6s(0..0.4) 压黑；中 0.3s(0.4..0.6) 纯黑停留；后 0.6s(0.6..1.0) 新场景淡入
    if (p < 0.4) {
      if (previousFrame) ctx.drawImage(previousFrame, 0, 0, w, h);
      ctx.fillStyle = `rgba(0, 0, 0, ${clamp(p / 0.4)})`;
      ctx.fillRect(0, 0, w, h);
    } else if (p < 0.6) {
      ctx.fillStyle = '#000000';
      ctx.fillRect(0, 0, w, h);
    } else {
      ctx.fillStyle = `rgba(0, 0, 0, ${clamp(1 - (p - 0.6) / 0.4)})`;
      ctx.fillRect(0, 0, w, h);
    }
  } else if (trans.type === 'rainbow_wipe') {
    // 0.7s，45° 方向 5 条柔和低饱和彩色斜带从左下扫到右上覆盖再揭开，ease-in-out
    const k = easeInOutQuad(p);
    if (p < 0.5 && previousFrame) {
      ctx.drawImage(previousFrame, 0, 0, w, h);
    }
    ctx.save();
    ctx.scale(w / CANVAS_W, h / CANVAS_H);
    // 在以画布中心为原点、逆时针旋转 45° 的坐标系中：
    // +X 轴方向即原画布的「左下 → 右上」45° 方向；Y 轴垂直于 5 条带排列
    ctx.translate(CANVAS_W / 2, CANVAS_H / 2);
    ctx.rotate(-Math.PI / 4);
    const diag = Math.hypot(CANVAS_W, CANVAS_H); // ≈ 2203
    const halfLen = diag * 0.56;
    const totalCross = diag * 0.92;
    const bandCount = RAINBOW_COLORS.length;
    const bandW = totalCross / bandCount + 2; // +2px 微重叠杜绝抗锯齿漏缝
    const stagger = 0.055;

    for (let i = 0; i < bandCount; i++) {
      const y0 = -totalCross / 2 + i * (totalCross / bandCount) - 1;
      // 前半程（k: 0→0.5）每条带从左端 (-halfLen) 伸展到右端 (+halfLen) 覆盖全屏；
      // 后半程（k: 0.5→1.0）尾端从 (-halfLen) 追到 (+halfLen) 揭开新场景
      let xStart = -halfLen;
      let xEnd = halfLen;
      if (k < 0.5) {
        const localK = clamp((k * 2 - i * stagger) / (1 - (bandCount - 1) * stagger), 0, 1);
        xStart = -halfLen - 80;
        xEnd = -halfLen + (halfLen * 2 + 80) * easeInOutQuad(localK);
      } else {
        const localK = clamp(((k - 0.5) * 2 - i * stagger) / (1 - (bandCount - 1) * stagger), 0, 1);
        xStart = -halfLen + (halfLen * 2 + 80) * easeInOutQuad(localK);
        xEnd = halfLen + 80;
      }
      const segW = xEnd - xStart;
      if (segW <= 1) continue;
      ctx.fillStyle = RAINBOW_COLORS[i];
      // 前端/尾端在非全覆盖时带柔和圆角帽，对齐参考图 BV13f4B6hEFG 00:07.7
      const r = Math.min(bandW * 0.45, segW / 2);
      ctx.beginPath();
      ctx.roundRect(xStart, y0, segW, bandW, r);
      ctx.fill();
    }
    ctx.restore();
  } else if (trans.type === 'slide_push') {
    // 0.5s 水平推移，新画面从右侧推入
    const k = easeInOutQuad(p);
    const incoming = document.createElement('canvas');
    incoming.width = w;
    incoming.height = h;
    incoming.getContext('2d').drawImage(canvas, 0, 0);
    ctx.fillStyle = '#000000';
    ctx.fillRect(0, 0, w, h);
    if (previousFrame) {
      ctx.drawImage(previousFrame, -w * k, 0, w, h);
    }
    ctx.drawImage(incoming, w * (1 - k), 0, w, h);
  } else if (trans.type === 'clock_interlude') {
    // 2.0s 纯黑屏，中间淡入淡出白色极简线框时钟 + 可选时间文字
    ctx.fillStyle = '#000000';
    ctx.fillRect(0, 0, w, h);

    const fadeFrac = 0.35 / Math.max(0.7, trans.duration);
    const alpha = p < fadeFrac
      ? nm_smoothstep(p / fadeFrac)
      : p > 1 - fadeFrac
        ? nm_smoothstep((1 - p) / fadeFrac)
        : 1;

    ctx.save();
    ctx.scale(w / CANVAS_W, h / CANVAS_H);
    ctx.globalAlpha = alpha;

    const hasText = Boolean(trans.text && String(trans.text).trim());
    const cx = CANVAS_W / 2;
    const cy = hasText ? 470 : 540;
    const r = 64;

    // 极简白线时钟
    ctx.strokeStyle = '#FFFFFF';
    ctx.fillStyle = '#FFFFFF';
    ctx.lineWidth = 4;
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.stroke();

    // 12/3/6/9 四个极简刻度点
    for (let i = 0; i < 4; i++) {
      const a = (i * Math.PI) / 2;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(a) * (r - 12), cy + Math.sin(a) * (r - 12));
      ctx.lineTo(cx + Math.cos(a) * (r - 4), cy + Math.sin(a) * (r - 4));
      ctx.stroke();
    }

    // 时针与缓缓转动的分针
    const minuteAngle = -Math.PI / 2 + p * Math.PI * 1.4;
    const hourAngle = -Math.PI / 2 + Math.PI * 0.55 + p * 0.25;
    ctx.lineWidth = 4.5;
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.lineTo(cx + Math.cos(hourAngle) * (r * 0.48), cy + Math.sin(hourAngle) * (r * 0.48));
    ctx.stroke();
    ctx.lineWidth = 3.5;
    ctx.beginPath();
    ctx.moveTo(cx, cy);
    ctx.lineTo(cx + Math.cos(minuteAngle) * (r * 0.72), cy + Math.sin(minuteAngle) * (r * 0.72));
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(cx, cy, 4.5, 0, Math.PI * 2);
    ctx.fill();

    // 时间文字（数据给文本时显示）
    if (hasText) {
      ctx.font = `500 42px ${FONT_FAMILY}`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillStyle = '#FFFFFF';
      ctx.fillText(String(trans.text).trim(), cx, cy + r + 58);
    }
    ctx.restore();
  } else if (trans.type === 'dissolve' && previousFrame) {
    ctx.globalAlpha = 1 - p;
    ctx.drawImage(previousFrame, 0, 0, w, h);
  } else if (trans.type === 'white') {
    ctx.globalAlpha = 1 - p;
    ctx.fillStyle = '#FFFFFF';
    ctx.fillRect(0, 0, w, h);
  } else {
    ctx.globalAlpha = 1 - p;
    ctx.fillStyle = '#000000';
    ctx.fillRect(0, 0, w, h);
  }
  ctx.restore();
}

/** 绘制剧情篇左上角地点签（scene.locationBadge）。28 人合集自动跳过。 */
function drawNarcissuuLocationBadge(ctx, project, scene, timing, time) {
  const cfg = resolveNarcissuuConfig(project);
  if (cfg.isEnsemble) return;
  const raw = scene?.locationBadge;
  if (!raw) return;

  const badge = typeof raw === 'string' ? { text: raw } : raw;
  const text = String(badge.text || badge.label || badge.title || scene.location || '').trim();
  if (!text) return;

  // 若前置转场是全屏黑场（clock_interlude / fade_black），从转场结束开始计；否则从场景开始计
  const trans = normalizeNarcissuuTransition(scene, project);
  const baseStart = (trans.type === 'clock_interlude' || trans.type === 'fade_black')
    ? timing.start + timing.transitionDuration
    : timing.start;
  const elapsed = time - baseStart;

  const delay = Math.max(0, nm_finite(badge.delay, 0.3));
  const fade = Math.max(0.01, nm_finite(badge.fadeSec, 0.3));
  const hold = Math.max(0.1, nm_finite(badge.dur ?? badge.duration, 3.0));
  const totalEnd = delay + fade + hold + fade;
  if (elapsed < delay || elapsed > totalEnd) return;

  let alpha = 1;
  if (elapsed < delay + fade) alpha = (elapsed - delay) / fade;
  else if (elapsed > delay + fade + hold) alpha = 1 - (elapsed - delay - fade - hold) / fade;
  alpha = clamp(alpha, 0, 1);
  if (alpha <= 0.001) return;

  const x = Math.round(nm_finite(badge.x, 0.02) * CANVAS_W);
  const y = Math.round(nm_finite(badge.y, 0.02) * CANVAS_H);
  const h = Math.round(0.065 * CANVAS_H); // 70 px
  const minW = Math.round(0.16 * CANVAS_W); // 307 px
  const maxW = Math.round(0.22 * CANVAS_W); // 422 px
  const radius = 8;

  ctx.save();
  ctx.globalAlpha *= alpha;
  ctx.font = `600 30px ${FONT_FAMILY}`;
  const textW = ctx.measureText(text).width;
  const w = clamp(Math.ceil(textW) + 48, minW, maxW);

  ctx.fillStyle = 'rgba(30, 30, 36, 0.78)';
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, radius);
  ctx.fill();

  ctx.fillStyle = '#FFFFFF';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText(text, x + w / 2, y + h / 2 + 1, w - 28);
  ctx.restore();
}

/** 判定当前手机界面的摆位模式：'phone_side' | 'phone_focus' | null（禁用）。 */
function resolveNarcissuuPhoneLayout(project, phone, hasActors) {
  const cfg = resolveNarcissuuConfig(project);
  if (cfg.isEnsemble || !phone || typeof phone !== 'object') return null;
  const allowed = cfg.stage.phoneUiModes;
  if (!allowed || !allowed.length) return null;

  const allowSide = allowed.includes('phone_side') || allowed.includes('side');
  const allowFocus = allowed.includes('phone_focus') || allowed.includes('focus');

  const explicit = phone.uiMode || phone.layout || phone.placement;
  if (explicit === 'phone_side' || explicit === 'side') return allowSide ? 'phone_side' : null;
  if (explicit === 'phone_focus' || explicit === 'focus') return allowFocus ? 'phone_focus' : null;

  if (hasActors && allowSide) return 'phone_side';
  if (!hasActors && allowFocus) return 'phone_focus';
  return allowSide ? 'phone_side' : (allowFocus ? 'phone_focus' : null);
}

let phoneOffscreen = null;
function getPhoneOffscreen() {
  if (!phoneOffscreen) {
    phoneOffscreen = document.createElement('canvas');
    phoneOffscreen.width = CANVAS_W;
    phoneOffscreen.height = CANVAS_H;
  }
  return phoneOffscreen;
}

/** 复用 chain-phone.js 绘制 Narcissuu 两种手机摆位（phone_side / phone_focus）。 */
function drawNarcissuuPhone(ctx, bgImage, phone, elapsed, phoneImages, layout, hasSubtitle) {
  if (!layout || !phone) return;

  const isMap = phone.mode === 'map' || phone.subtype === 'map';
  const off = getPhoneOffscreen();
  const octx = off.getContext('2d');
  octx.clearRect(0, 0, CANVAS_W, CANVAS_H);

  // 保存 CHAIN 全局几何以便 try/finally 精确还原，绝不污染旧主题
  const savedPhone = { ...CHAIN.phone };
  const savedMaxText = CHAIN.maxText;
  const savedEnter = CHAIN.enter;

  // 竖屏手机内部绘制宽度（地图模式保留宽屏防硬编码裁切）
  const virtualW = isMap ? 1120 : 760;
  const virtualH = 1240;
  const virtualTop = 34;
  const virtualR = isMap ? 104 : 78;

  try {
    CHAIN.phone.cx = CANVAS_W / 2;
    CHAIN.phone.top = virtualTop;
    CHAIN.phone.w = virtualW;
    CHAIN.phone.h = virtualH;
    CHAIN.phone.r = virtualR;
    CHAIN.phone.enterShift = 0; // 滑入动画由外层按规范 0.4s 控制
    CHAIN.enter = 0.001;
    if (!isMap) {
      CHAIN.maxText = Math.max(320, virtualW - 2 * (CHAIN.phone.bezel + CHAIN.phone.inner) - 245);
    }

    const innerState = {
      ...phone,
      frame: undefined, // 不走暗房斜切 handheld
      bottomSafe: hasSubtitle && phone.bottomSafe === undefined ? 40 : phone.bottomSafe,
    };
    drawChainPhone(octx, innerState, elapsed, { ...phoneImages, background: null });
  } finally {
    Object.assign(CHAIN.phone, savedPhone);
    CHAIN.maxText = savedMaxText;
    CHAIN.enter = savedEnter;
  }

  // 从离屏取出机身区域（顶部 virtualTop 到 1080）
  const srcX = CANVAS_W / 2 - virtualW / 2;
  const srcY = virtualTop;
  const srcW = virtualW;
  const srcH = CANVAS_H - virtualTop; // 1046 px

  if (layout === 'phone_side') {
    // 有人同屏：右侧竖屏卡片，中心 x = 78% (1497.6)，高 70% (756 px)，背景不模糊
    const kIn = easeOutCubic(elapsed / 0.30);
    const dstH = CANVAS_H * 0.70; // 756 px
    const dstW = isMap ? Math.min(620, dstH * (srcW / srcH)) : dstH * (srcW / srcH);
    const centerX = CANVAS_W * 0.78; // 1497.6 px
    const dstX = Math.min(CANVAS_W - dstW - 28, Math.max(CANVAS_W * 0.52, centerX - dstW / 2));
    const dstY = (CANVAS_H - dstH) / 2 - 42 + (1 - kIn) * 36;
    const cornerR = (virtualR / srcW) * dstW;

    ctx.save();
    ctx.globalAlpha *= kIn;
    // 柔和悬浮投影
    ctx.save();
    ctx.shadowColor = 'rgba(0, 0, 0, 0.32)';
    ctx.shadowBlur = 32;
    ctx.shadowOffsetY = 10;
    ctx.fillStyle = '#f7f7f8';
    ctx.beginPath();
    ctx.roundRect(dstX, dstY, dstW, dstH, cornerR);
    ctx.fill();
    ctx.restore();

    // 圆角裁切贴入离屏手机画面
    ctx.beginPath();
    ctx.roundRect(dstX, dstY, dstW, dstH, cornerR);
    ctx.clip();
    ctx.drawImage(off, srcX, srcY, srcW, srcH, dstX, dstY, dstW, dstH);
    ctx.restore();
  } else {
    // phone_focus：纯群聊，背景高斯模糊 16 px，手机卡居中从下方 0.4 s 滑入
    const kIn = easeOutCubic(elapsed / 0.40);
    ctx.save();
    if (bgImage) {
      ctx.filter = `blur(${16 * kIn}px)`;
      const pad = 36;
      const s = Math.max((CANVAS_W + pad * 2) / bgImage.width, (CANVAS_H + pad * 2) / bgImage.height);
      const iw = bgImage.width * s;
      const ih = bgImage.height * s;
      ctx.drawImage(bgImage, (CANVAS_W - iw) / 2, (CANVAS_H - ih) / 2, iw, ih);
      ctx.filter = 'none';
    }
    ctx.fillStyle = `rgba(10, 14, 24, ${0.14 * kIn})`;
    ctx.fillRect(0, 0, CANVAS_W, CANVAS_H);

    const dstH = hasSubtitle ? CANVAS_H * 0.84 : CANVAS_H * 0.90;
    const dstW = dstH * (srcW / srcH);
    const dstX = (CANVAS_W - dstW) / 2;
    const baseY = hasSubtitle ? 34 : (CANVAS_H - dstH) / 2;
    const dstY = baseY + (1 - kIn) * 760;
    const cornerR = (virtualR / srcW) * dstW;

    ctx.save();
    ctx.shadowColor = 'rgba(0, 0, 0, 0.36)';
    ctx.shadowBlur = 40;
    ctx.shadowOffsetY = 12;
    ctx.fillStyle = '#f7f7f8';
    ctx.beginPath();
    ctx.roundRect(dstX, dstY, dstW, dstH, cornerR);
    ctx.fill();
    ctx.restore();

    ctx.beginPath();
    ctx.roundRect(dstX, dstY, dstW, dstH, cornerR);
    ctx.clip();
    ctx.drawImage(off, srcX, srcY, srcW, srcH, dstX, dstY, dstW, dstH);
    ctx.restore();
  }
}

/** 过滤 Narcissuu 主题下禁用的滤镜与特效（红色暗角恒禁；雨/暗沉仅当显式开启才放行）。 */
function filterNarcissuuEffects(project, scene, line, effects) {
  const allowWeather = Boolean(line?.allowWeatherFx || scene?.allowWeatherFx || project?.allowWeatherFx);
  return (effects || []).filter((fx) => {
    if (!fx?.type) return false;
    if (BLOCKED_FX_ALWAYS.has(fx.type)) return false;
    if (BLOCKED_FX_DEFAULT.has(fx.type)) {
      return fx.explicit === true || allowWeather;
    }
    return true;
  });
}

/* ---- narcissuu 主题结束 ---- */

/* ---- 逐句镜头 shot 渲染模块（SHOT-SPEC v1）---- */
const SHOT_TYPES = new Set(['single', 'two', 'group', 'ots', 'reaction', 'empty', 'insert']);
const SHOT_FACE_FRAMING_HEIGHT = 0.36;
const SHOT_DISSOLVE_SEC = 0.25;
const SHOT_OTS_SCALE = 1.35;
const SHOT_OTS_Y = 0.08;
const SHOT_OTS_FILTER = 'blur(6px) brightness(0.35)';

const easeInOutSine = (t) => -(Math.cos(Math.PI * clamp(t, 0, 1)) - 1) / 2;

/** 判断句子是否带有符合 SHOT-SPEC v1 的逐句 shot 字段；无 shot 时走旧路径。 */
export function isLineShot(shot) {
  return Boolean(shot && typeof shot === 'object' && typeof shot.type === 'string' && SHOT_TYPES.has(shot.type));
}

/** 判定 ots 前景剪影所在侧（'left' | 'right'）：默认在左（主体在右 0.62）。 */
function resolveShotOtsSide(shot) {
  if (shot?.fgSide === 'right' || shot?.side === 'right') return 'right';
  if (shot?.fgSide === 'left' || shot?.side === 'left') return 'left';
  if (shot?.look === 'right') return 'right';
  return 'left';
}

function shotSubjectId(item) {
  return typeof item === 'string' ? item : (item?.character || item?.id || '');
}

/** 镜头构图签名：用于判定相邻句是否延续同一机位。 */
function shotSignature(shot) {
  if (!isLineShot(shot)) return '';
  const subjects = Array.isArray(shot.subjects) ? shot.subjects.map(shotSubjectId).filter(Boolean).join(',') : '';
  const fg = shot.type === 'ots' ? `${shot.fg || 'producer'}:${resolveShotOtsSide(shot)}` : '';
  return `${shot.type}|${subjects}|${shot.framing || ''}|${shot.look || ''}|${fg}`;
}

/** 解析当前句所在的连续镜头段落（同机位跨句延续时不重置位置与运镜进度）。 */
export function resolveShotSegment(scene, timingData, current, timing) {
  const line = current?.data;
  if (!isLineShot(line?.shot)) return null;
  const lines = scene?.lines || [];
  const sig = shotSignature(line.shot);

  let firstIdx = current.line;
  while (firstIdx > 0) {
    const cur = lines[firstIdx];
    const prev = lines[firstIdx - 1];
    if (cur?.shot?.cut === 'hard' || cur?.shot?.cut === 'dissolve') break;
    if (!isLineShot(prev?.shot) || shotSignature(prev.shot) !== sig) break;
    firstIdx--;
  }

  let lastIdx = current.line;
  while (lastIdx + 1 < lines.length) {
    const next = lines[lastIdx + 1];
    if (!isLineShot(next?.shot)) break;
    if (next.shot.cut === 'hard' || next.shot.cut === 'dissolve') break;
    if (shotSignature(next.shot) !== sig) break;
    lastIdx++;
  }

  const firstItem = timingData?.items?.find((e) => e.scene === current.scene && e.line === firstIdx) || current;
  const lastItem = timingData?.items?.find((e) => e.scene === current.scene && e.line === lastIdx) || current;
  const prevBefore = firstIdx > 0 ? timingData?.items?.find((e) => e.scene === current.scene && e.line === firstIdx - 1) : null;
  const firstShot = lines[firstIdx].shot;

  let cutStart;
  if (firstIdx === 0 && firstShot.type === 'empty') {
    cutStart = timing?.start ?? firstItem.start;
  } else if (firstIdx > 0 && prevBefore) {
    cutStart = prevBefore.end;
  } else if (firstIdx === 0) {
    cutStart = (timing?.start ?? 0) + (timing?.backgroundPause ?? 0);
  } else {
    cutStart = firstItem.start;
  }

  const segEnd = lastItem ? lastItem.end : current.end;
  const segDuration = Math.max(0.05, segEnd - cutStart);
  const entryCut = firstShot.cut === 'dissolve' ? 'dissolve' : 'hard';
  const segmentKey = `${current.scene}:${firstIdx}:${sig}`;
  // A director can cue a push after the opening line. Keep its final pose
  // through the rest of this shot, including lines without a move field.
  let latePush = null;
  for (let i = firstIdx + 1; i <= lastIdx; i++) {
    const {move, auto} = lines[i].shot;
    if (move?.kind !== 'push' || (auto && move.dur == null)) continue;
    const before = timingData.items.find(e => e.scene === current.scene && e.line === i - 1);
    if (before) latePush = {move, start: before.end};
    break;
  }

  return {
    shot: line.shot,
    firstShot,
    latePush,
    firstLineIndex: firstIdx,
    lastLineIndex: lastIdx,
    cutStart,
    segEnd,
    segDuration,
    entryCut,
    segmentKey,
  };
}

/** 解析逐句镜头相机与背景运镜（仅 move.kind=push 允许画布缩放；empty 背景 1.06× 起线性平移 30px）。 */
export function resolveShotCamera(shotSeg, time, local, isNarcissuu, project, scene, line) {
  const shot = shotSeg.shot;
  // A move belongs to the shot, not to whichever dialogue line is active.
  // Older film_kit projects stamped a duration-based push on individual lines.
  const entry = shotSeg.firstShot || shot;
  const autoPush = project?.shotPolicy === 'calm' && entry.auto === true &&
    entry.move?.kind === 'push' && entry.move.amount === .035 && entry.move.dur == null;
  const late = (!entry.move || autoPush) && shotSeg.latePush;
  const move = late ? late.move : autoPush ? null : entry.move;
  const elapsed = Math.max(0, time - (late ? late.start : shotSeg.cutStart));
  const duration = late ? Math.max(.05, shotSeg.segEnd - late.start) : shotSeg.segDuration;
  let zoom = 1;
  let panX = 0;
  let panY = 0;
  let pivotY = 480;
  let bgZoomMult = 1;
  let bgPanX = 0;

  if (shot.type === 'empty') {
    bgZoomMult = 1.06;
    const moveKind = move?.kind || 'drift';
    if (moveKind === 'drift') {
      const dist = Number.isFinite(Number(move?.px))
        ? Number(move.px)
        : (Number.isFinite(Number(move?.amount)) && Math.abs(Number(move.amount)) > 1 ? Number(move.amount) : 30);
      const dur = Number.isFinite(Number(move?.dur)) && Number(move.dur) > 0 ? Number(move.dur) : shotSeg.segDuration;
      const p = clamp(elapsed / dur, 0, 1);
      const half = Math.abs(dist) / 2;
      bgPanX = move?.dir === 'right' ? (-half + Math.abs(dist) * p) : (half - Math.abs(dist) * p);
    } else if (moveKind === 'push') {
      const amount = Number.isFinite(Number(move?.amount)) ? Number(move.amount) : 0.04;
      const dur = Number.isFinite(Number(move?.dur)) && Number(move.dur) > 0 ? Number(move.dur) : duration;
      zoom = 1 + amount * easeInOutSine(elapsed / dur);
    }
    return { zoom, panX, panY, pivotY, bgZoomMult, bgPanX };
  }

  if (move?.kind === 'push') {
    const amount = Number.isFinite(Number(move.amount)) ? Number(move.amount) : 0.04;
    const dur = Number.isFinite(Number(move.dur)) && Number(move.dur) > 0 ? Number(move.dur) : duration;
    zoom = 1 + amount * easeInOutSine(elapsed / dur);
    return { zoom, panX, panY, pivotY, bgZoomMult, bgPanX };
  }

  if (move?.kind === 'drift') {
    bgZoomMult = 1.06;
    const dist = Number.isFinite(Number(move.px))
      ? Number(move.px)
      : (Number.isFinite(Number(move.amount)) && Math.abs(Number(move.amount)) > 1 ? Number(move.amount) : 30);
    const dur = Number.isFinite(Number(move.dur)) && Number(move.dur) > 0 ? Number(move.dur) : shotSeg.segDuration;
    const p = clamp(elapsed / dur, 0, 1);
    const half = Math.abs(dist) / 2;
    bgPanX = move.dir === 'right' ? (-half + Math.abs(dist) * p) : (half - Math.abs(dist) * p);
    return { zoom, panX, panY, pivotY, bgZoomMult, bgPanX };
  }

  // 保留 Narcissuu 爆点瞬时放大能力（仅显式 burstZoom 时生效）
  if (isNarcissuu && line?.burstZoom !== undefined) {
    const burst = resolveNarcissuuCamera(project, scene, line, local);
    return { ...burst, bgZoomMult: 1, bgPanX: 0 };
  }

  return { zoom, panX, panY, pivotY, bgZoomMult, bgPanX };
}

/** 按 SHOT-SPEC §2 数值表解析本句实际绘制的角色列表、x 站位、景别与过肩前景。 */
export function resolveShotCast(shotSeg, project, scene, line, baseCast, catalog, isNarcissuu, narcCfg, phoneLayout = null) {
  const shot = shotSeg.shot;
  if (shot.type === 'empty' || shot.type === 'insert') return [];

  // 汇总本场及同工程角色元数据池，便于 subjects / ots fg 获取衣装、剪影与饰品配置
  const pool = new Map();
  for (const s of (project?.scenes || [])) {
    for (const m of (s?.cast || [])) {
      if (m?.character && !pool.has(m.character)) pool.set(m.character, m);
    }
  }
  for (const m of (scene?.cast || [])) {
    if (m?.character) pool.set(m.character, m);
  }
  for (const m of (baseCast || [])) {
    if (m?.character) pool.set(m.character, m);
  }

  const buildMember = (spec) => {
    const id = shotSubjectId(spec);
    const base = pool.get(id) || {};
    const extra = spec && typeof spec === 'object' ? spec : {};
    const merged = { ...base, ...extra, character: id, hidden: false };
    if (!merged.type && (id === 'producer' || catalog?.silhouettes?.[id])) {
      merged.type = 'silhouette';
    }
    if (isNarcissuu && narcCfg) {
      merged.silhouette = isSilhouetteActor(merged, narcCfg, catalog);
    }
    return merged;
  };

  if (shot.type === 'single' || shot.type === 'reaction') {
    const raw = Array.isArray(shot.subjects) && shot.subjects.length ? shot.subjects[0] : line?.speaker;
    if (!raw) return [];
    let x = shot.look === 'right' ? 0.40 : shot.look === 'left' ? 0.60 : 0.50;
    if (isNarcissuu && phoneLayout === 'phone_side' && !shot.look && x >= 0.45) {
      x = 0.35;
    }
    const framing = shot.framing || 'chest';
    return [{
      ...buildMember(raw),
      x,
      framing,
      _fromShot: true,
      _shotLook: shot.look || null,
    }];
  }

  if (shot.type === 'two') {
    const subjs = Array.isArray(shot.subjects) && shot.subjects.length
      ? shot.subjects.slice(0, 2)
      : (baseCast || []).slice(0, 2).map((m) => m.character);
    const xs = subjs.length <= 1 ? [0.50] : [0.34, 0.66];
    const framing = shot.framing || 'waist';
    return subjs.map((s, i) => ({
      ...buildMember(s),
      x: xs[i] ?? 0.50,
      framing,
      _fromShot: true,
    }));
  }

  if (shot.type === 'group') {
    const subjs = Array.isArray(shot.subjects) && shot.subjects.length
      ? shot.subjects
      : (baseCast || []).map((m) => m.character);
    const n = subjs.length;
    if (!n) return [];
    const members = subjs.map((s) => buildMember(s));
    let xs = null;
    if (n === 1) xs = [0.50];
    else if (n === 2) xs = [0.34, 0.66];
    else if (n === 3) xs = [0.25, 0.50, 0.75];
    else if (n === 4) xs = [0.17, 0.39, 0.61, 0.83];
    else {
      // ≥5 人沿用现有排布；若缺省则均匀分布
      const hasDistinctX = members.every((m) => m.x !== undefined && m.x !== null)
        && new Set(members.map((m) => Number(m.x).toFixed(2))).size === n;
      xs = hasDistinctX
        ? members.map((m) => Number(m.x))
        : Array.from({ length: n }, (_, i) => 0.10 + (0.80 * i) / (n - 1));
    }
    const framing = shot.framing || (n >= 4 ? 'knees' : 'waist');
    return members.map((m, i) => ({
      ...m,
      x: xs[i] ?? 0.50,
      framing,
      _fromShot: true,
    }));
  }

  if (shot.type === 'ots') {
    const fgId = shot.fg || 'producer';
    const fgSide = resolveShotOtsSide(shot);
    const subjList = (Array.isArray(shot.subjects) ? shot.subjects : [])
      .filter((s) => shotSubjectId(s) && shotSubjectId(s) !== fgId);
    const mainSpec = subjList[0]
      || (line?.speaker && line.speaker !== fgId ? line.speaker : null)
      || (baseCast || []).find((m) => m.character !== fgId)?.character;
    const result = [];
    if (mainSpec) {
      const mainX = fgSide === 'left' ? 0.62 : 0.38;
      result.push({
        ...buildMember(mainSpec),
        x: mainX,
        framing: shot.framing || 'chest',
        _fromShot: true,
        _shotLook: fgSide === 'left' ? 'left' : 'right',
      });
    }
    const fgBase = buildMember(fgId);
    const fgIsSil = fgBase.type === 'silhouette' || fgBase.silhouette === true || Boolean(catalog?.silhouettes?.[fgId]) || fgId === 'producer';
    result.push({
      ...fgBase,
      x: fgSide === 'left' ? 0.10 : 0.90,
      y: SHOT_OTS_Y,
      scale: SHOT_OTS_SCALE,
      framing: fgIsSil ? 'knees' : (fgBase.framing || 'waist'),
      flip: fgSide === 'right',
      backView: true,
      _fromShot: true,
      _otsFg: true,
      _otsSide: fgSide,
    });
    return result;
  }

  return [];
}
/* ---- 逐句镜头 shot 渲染模块结束 ---- */
/* ---- 纸片卡与证词界面---- */
const CARD_BACK_S = 1.2827; // 对应 easeOutBack 精确 6% 过冲
const easeOutBack6 = (t) => {
  const k = clamp(t, 0, 1);
  return 1 + (CARD_BACK_S + 1) * Math.pow(k - 1, 3) + CARD_BACK_S * Math.pow(k - 1, 2);
};

let cardNoiseCanvas = null;
function getCardOverlayNoisePattern(ctx) {
  if (!cardNoiseCanvas) {
    cardNoiseCanvas = document.createElement('canvas');
    cardNoiseCanvas.width = 256;
    cardNoiseCanvas.height = 256;
    const nctx = cardNoiseCanvas.getContext('2d');
    const img = nctx.createImageData(256, 256);
    const data = img.data;
    let seed = 20261214;
    for (let i = 0; i < data.length; i += 4) {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      const v = (seed >>> 24) & 0xff;
      data[i] = v;
      data[i + 1] = v;
      data[i + 2] = v;
      data[i + 3] = 255;
    }
    nctx.putImageData(img, 0, 0);
  }
  return ctx.createPattern(cardNoiseCanvas, 'repeat');
}

function resolveOverlayCardWindow(card, lineDur) {
  const start = Math.max(0, Number(card?.start ?? 0));
  const rawDur = card?.duration;
  const dur = (rawDur === null || rawDur === undefined || rawDur === '')
    ? Math.max(0.05, lineDur - start)
    : Math.max(0.05, Number(rawDur));
  return { start, end: start + dur, dur };
}

function computeCardOverlayDimAlpha(line, local, lineDur) {
  let alpha = 0;
  if (line?.card && typeof line.card === 'object' && line.card.kind !== 'evidence') {
    const { start, end } = resolveOverlayCardWindow(line.card, lineDur);
    const elapsed = local - start;
    const remain = end - local;
    if (elapsed >= 0 && remain > 0) {
      alpha = Math.max(alpha, Math.min(clamp(elapsed / 0.18, 0, 1), clamp(remain / 0.22, 0, 1)));
    }
  }
  if (line?.trialTitle && typeof line.trialTitle === 'object' && line.trialTitle.text) {
    const start = Math.max(0, Number(line.trialTitle.start ?? 0));
    const elapsed = local - start;
    const enterDur = 0.25;
    const holdDur = 1.4;
    const exitDur = 0.4;
    const totalDur = enterDur + holdDur + exitDur;
    if (elapsed >= 0 && elapsed < totalDur) {
      const a = elapsed < enterDur
        ? clamp(elapsed / enterDur, 0, 1)
        : elapsed < enterDur + holdDur
          ? 1
          : clamp((totalDur - elapsed) / exitDur, 0, 1);
      alpha = Math.max(alpha, a);
    }
  }
  return alpha;
}

function drawCardOverlayPaperFrame(ctx, im, imgX, imgY, imgW, imgH, bottomBarText = '') {
  const border = 14;
  const radius = 6;
  const barH = bottomBarText ? 54 : 0;
  const outerX = imgX - border;
  const outerY = imgY - border;
  const outerW = imgW + border * 2;
  const outerH = imgH + border * 2 + barH;

  // 纸白边底板 + 投影
  ctx.save();
  ctx.shadowColor = CARD_UI.shadow;
  ctx.shadowOffsetX = 0;
  ctx.shadowOffsetY = 18;
  ctx.shadowBlur = 36;
  ctx.fillStyle = CARD_UI.paper;
  ctx.beginPath();
  ctx.roundRect(outerX, outerY, outerW, outerH, radius);
  ctx.fill();
  ctx.restore();

  // 仅白边与标签条叠加 3% 细噪点（不覆盖原图区）
  const pattern = getCardOverlayNoisePattern(ctx);
  if (pattern) {
    ctx.save();
    ctx.beginPath();
    ctx.roundRect(outerX, outerY, outerW, outerH, radius);
    ctx.rect(imgX, imgY, imgW, imgH);
    ctx.clip('evenodd');
    ctx.globalAlpha *= 0.03;
    ctx.fillStyle = pattern;
    ctx.fillRect(outerX, outerY, outerW, outerH);
    ctx.restore();
  }

  // 原图按目标框 cover 裁切
  ctx.save();
  ctx.beginPath();
  ctx.rect(imgX, imgY, imgW, imgH);
  ctx.clip();
  cover(ctx, im, imgX, imgY, imgW, imgH, 1);
  ctx.restore();

  // 证物下方标签条（高 54 px，paper 底，ink 28 px 字）
  if (bottomBarText) {
    const barTop = imgY + imgH + border;
    ctx.save();
    ctx.font = `600 28px ${CARD_UI.bodyFont}`;
    ctx.fillStyle = CARD_UI.ink;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(String(bottomBarText), outerX + outerW / 2, barTop + barH / 2, outerW - 40);
    ctx.restore();
  }
}

function drawOverlayCard(ctx, card, im, local, lineDur, scene, line, cast, bgPanX = 0) {
  const kind = card.kind || 'still';
  const { start, end } = resolveOverlayCardWindow(card, lineDur);
  const elapsed = local - start;
  const remain = end - local;
  if (elapsed < 0 || remain <= 0) return;

  if (kind === 'cutin') {
    const imgW = 1780;
    const imgH = 1000;
    const outerW = imgW + 28;
    const cx = CANVAS_W / 2;
    const cy = CANVAS_H / 2;
    const dir = card.side === 'right' ? 1 : -1;
    const travel = CANVAS_W / 2 + outerW / 2 + 24;
    const enterDur = 0.18;
    const exitDur = 0.22;

    let tx = 0;
    let floatY = 0;
    let scaleX = 1;
    let skewDeg = -dir * 2.5;
    let alpha = 1;

    if (elapsed < enterDur) {
      const tIn = clamp(elapsed / enterDur, 0, 1);
      const kScale = easeOutCubic(tIn);
      tx = dir * travel * (1 - easeOutBack6(tIn));
      scaleX = 0.86 + 0.14 * kScale;
      skewDeg = -dir * (6 - 3.5 * kScale);
    } else if (remain < exitDur) {
      const tOut = clamp(1 - remain / exitDur, 0, 1);
      tx = -dir * travel * (tOut * tOut);
      alpha = 1 - tOut;
    } else {
      floatY = Math.sin((elapsed - enterDur) * 2 * Math.PI * 0.6) * 4;
    }

    ctx.save();
    ctx.globalAlpha *= clamp(alpha, 0, 1);
    ctx.translate(cx + tx, cy + floatY);
    ctx.transform(1, Math.tan((skewDeg * Math.PI) / 180), 0, 1, 0, 0);
    ctx.scale(scaleX, 1);
    drawCardOverlayPaperFrame(ctx, im, -imgW / 2, -imgH / 2, imgW, imgH);

    if (card.label && elapsed >= 0.08) {
      const lElapsed = elapsed - 0.08;
      const lK = easeOutCubic(clamp(lElapsed / 0.12, 0, 1));
      const lScale = 1.35 - 0.35 * lK;
      const lAlpha = clamp(lElapsed / 0.06, 0, 1);
      const labelText = String(card.label);
      ctx.save();
      ctx.globalAlpha *= lAlpha;
      ctx.font = `${CARD_UI.titleWeight} 150px ${CARD_UI.titleFont}`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.lineJoin = 'round';
      ctx.miterLimit = 2;
      const tw = ctx.measureText(labelText).width;
      const anchorX = Math.max(-imgW / 2 + 48 + tw / 2, -imgW / 2 + imgW / 6);
      const anchorY = -imgH / 2 + imgH / 6;
      ctx.translate(anchorX, anchorY);
      ctx.scale(lScale, lScale);
      ctx.shadowColor = CARD_UI.crimsonGlow;
      ctx.shadowBlur = 24;
      ctx.shadowOffsetX = 0;
      ctx.shadowOffsetY = 0;
      ctx.lineWidth = 12;
      ctx.strokeStyle = CARD_UI.ink;
      ctx.strokeText(labelText, 0, 0);
      ctx.shadowColor = 'transparent';
      ctx.shadowBlur = 0;
      ctx.fillStyle = CARD_UI.crimson;
      ctx.fillText(labelText, 0, 0);
      ctx.restore();
    }
    ctx.restore();
    return;
  }

  if (kind === 'still') {
    const imgW = 1528;
    const imgH = 860;
    const cx = CANVAS_W / 2;
    const cy = CANVAS_H / 2 - 20;
    const kIn = easeOutCubic(clamp(elapsed / 0.3, 0, 1));
    const scale = 0.96 + 0.04 * kIn;
    const alpha = Math.min(kIn, clamp(remain / 0.3, 0, 1));
    const phase = (elapsed / 4) * Math.PI * 2;
    const rotRad = Math.sin(phase) * (1.2 * Math.PI / 180);
    const parallaxDir = bgPanX < 0 ? 1 : -1;
    const shiftX = parallaxDir * Math.sin(phase) * 12;

    ctx.save();
    ctx.globalAlpha *= clamp(alpha, 0, 1);
    ctx.translate(cx + shiftX, cy);
    ctx.rotate(rotRad);
    ctx.scale(scale, scale);
    drawCardOverlayPaperFrame(ctx, im, -imgW / 2, -imgH / 2, imgW, imgH);
    ctx.restore();
    return;
  }

  if (kind === 'evidence') {
    const imgW = 900;
    const imgH = 560;
    const outerW = imgW + 28;
    const effCast = Array.isArray(cast) && cast.length ? cast : (scene?.cast || []);
    const speakerActor = effCast.find((c) => c.character === line?.speaker);
    let onLeft = false;
    if (card.side === 'left') onLeft = true;
    else if (card.side === 'right') onLeft = false;
    else if (speakerActor) onLeft = Number(speakerActor.x ?? 0.5) >= 0.58;
    else onLeft = effCast.some((c) => Number(c.x ?? 0.5) >= 0.58) && !effCast.some((c) => Number(c.x ?? 0.5) <= 0.42);

    const outerX = onLeft ? 56 : (CANVAS_W - 56 - outerW);
    const outerY = 56;
    const kIn = easeOutCubic(clamp(elapsed / 0.28, 0, 1));
    const dy = -30 * (1 - kIn);
    const alpha = Math.min(clamp(elapsed / 0.28, 0, 1), clamp(remain / 0.35, 0, 1));

    ctx.save();
    ctx.globalAlpha *= clamp(alpha, 0, 1);
    drawCardOverlayPaperFrame(ctx, im, outerX + 14, outerY + 14 + dy, imgW, imgH, card.label || '');
    ctx.restore();
  }
}

function drawCardOverlayTrialTitle(ctx, trialTitle, local) {
  const text = String(trialTitle?.text || '');
  if (!text) return;
  const start = Math.max(0, Number(trialTitle.start ?? 0));
  const elapsed = local - start;
  const enterDur = 0.25;
  const holdDur = 1.4;
  const exitDur = 0.4;
  const totalDur = enterDur + holdDur + exitDur;
  if (elapsed < 0 || elapsed >= totalDur) return;

  let scale = 1;
  let alpha = 1;
  let lineHalfW = 550;
  if (elapsed < enterDur) {
    const k = easeOutCubic(elapsed / enterDur);
    scale = 1.3 - 0.3 * k;
    alpha = clamp(elapsed / enterDur, 0, 1);
    lineHalfW = 550 * k;
  } else if (elapsed >= enterDur + holdDur) {
    alpha = clamp((totalDur - elapsed) / exitDur, 0, 1);
  }

  const isClose = trialTitle.tone === 'close';
  const fontSize = 220;
  const spacing = fontSize * 0.08;
  const chars = Array.from(text);

  ctx.save();
  ctx.globalAlpha *= clamp(alpha, 0, 1);

  // 上下两条 2 px 金色细线从中心向两侧展开到 1100 px
  if (lineHalfW > 0.5) {
    ctx.fillStyle = CARD_UI.gold;
    ctx.fillRect(CANVAS_W / 2 - lineHalfW, CANVAS_H / 2 - 148, lineHalfW * 2, 2);
    ctx.fillRect(CANVAS_W / 2 - lineHalfW, CANVAS_H / 2 + 148, lineHalfW * 2, 2);
  }

  ctx.translate(CANVAS_W / 2, CANVAS_H / 2);
  ctx.scale(scale, scale);
  ctx.font = `${CARD_UI.titleWeight} ${fontSize}px ${CARD_UI.titleFont}`;
  ctx.textAlign = 'left';
  ctx.textBaseline = 'middle';
  ctx.lineJoin = 'round';
  ctx.miterLimit = 2;

  const widths = chars.map((ch) => ctx.measureText(ch).width);
  const totalW = widths.reduce((sum, w) => sum + w, 0) + Math.max(0, chars.length - 1) * spacing;
  const startX = -totalW / 2;

  const grad = ctx.createLinearGradient(0, -fontSize * 0.5, 0, fontSize * 0.5);
  grad.addColorStop(0, isClose ? CARD_UI.navy : CARD_UI.crimson);
  // 底端用深红 / 深蓝而不是近黑的 ink：暗背景上近黑会读不出字形
  grad.addColorStop(1, isClose ? CARD_UI.titleDeepClose : CARD_UI.titleDeep);

  // Pass 1：外描边 4 px paper + 外发光 30 px
  ctx.shadowColor = isClose ? CARD_UI.navyGlow : CARD_UI.crimsonGlow;
  ctx.shadowBlur = 30;
  ctx.shadowOffsetX = 0;
  ctx.shadowOffsetY = 0;
  ctx.lineWidth = 8;
  ctx.strokeStyle = CARD_UI.paper;
  let x = startX;
  for (let i = 0; i < chars.length; i++) {
    ctx.strokeText(chars[i], x, 0);
    x += widths[i] + spacing;
  }

  // Pass 2：自上而下渐变填色，再用同色 5 px 描边把笔画加粗（明朝体横画很细）
  ctx.shadowColor = 'transparent';
  ctx.shadowBlur = 0;
  ctx.fillStyle = grad;
  ctx.strokeStyle = grad;
  ctx.lineWidth = 5;
  x = startX;
  for (let i = 0; i < chars.length; i++) {
    ctx.strokeText(chars[i], x, 0);
    ctx.fillText(chars[i], x, 0);
    x += widths[i] + spacing;
  }
  ctx.restore();
}

function resolveCardOverlayTestimony(line, local) {
  const raw = line?.testimony;
  if (!raw) return null;
  const t = typeof raw === 'object' ? raw : {};
  const toList = (v) => (Array.isArray(v) ? v : v ? [v] : []).map((s) => String(s || '')).filter(Boolean);
  const hlJa = [...new Set(toList(t.highlight))];
  const hlZh = [...new Set([...toList(t.highlightZh), ...hlJa])];
  const struck = t.struck === true;
  const lineDur = Math.max(0.4, Number(line?.duration || 3));
  const strikeStart = Math.max(0, lineDur - 0.3);
  const strikeElapsed = local - strikeStart;
  const strikeProgress = struck && strikeElapsed >= 0 ? clamp(strikeElapsed / 0.18, 0, 1) : -1;
  const frameSec = 1 / 30;
  const shakeX = struck && strikeElapsed >= 0 && strikeElapsed < frameSec * 2
    ? (strikeElapsed < frameSec ? 6 : -6)
    : 0;
  return { hlJa, hlZh, struck, strikeProgress, shakeX };
}

function splitCardOverlayTestimonyRuns(text, terms) {
  const s = String(text ?? '');
  if (!s || !Array.isArray(terms) || !terms.length) return [{ text: s, highlight: false }];
  const sorted = [...terms].filter(Boolean).sort((a, b) => b.length - a.length);
  if (!sorted.length) return [{ text: s, highlight: false }];
  const runs = [];
  let i = 0;
  let plain = '';
  while (i < s.length) {
    let matched = '';
    for (const term of sorted) {
      if (s.startsWith(term, i)) {
        matched = term;
        break;
      }
    }
    if (matched) {
      if (plain) {
        runs.push({ text: plain, highlight: false });
        plain = '';
      }
      runs.push({ text: matched, highlight: true });
      i += matched.length;
    } else {
      plain += s[i];
      i++;
    }
  }
  if (plain) runs.push({ text: plain, highlight: false });
  return runs;
}

function drawCardOverlayTestimonyBoxDecor(ctx, x, y, w, h, radius) {
  ctx.save();
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, radius);
  ctx.clip();
  ctx.fillStyle = 'rgba(0, 0, 0, 0.10)';
  ctx.fillRect(x, y, w, h);
  ctx.fillStyle = CARD_UI.gold;
  ctx.fillRect(x, y, 6, h);
  ctx.restore();
}

function drawCardOverlayTestimonyStrike(ctx, x, y, w, h, progress) {
  if (progress < 0) return;
  const p = easeOutCubic(clamp(progress, 0, 1));
  const cx = x + w / 2;
  const cy = y + h / 2;
  const rad = (-6 * Math.PI) / 180;
  const halfLen = (w + 24) / 2;
  const x1 = cx - halfLen * Math.cos(rad);
  const y1 = cy - halfLen * Math.sin(rad);
  const x2 = cx + halfLen * Math.cos(rad);
  const y2 = cy + halfLen * Math.sin(rad);
  const curX = x1 + (x2 - x1) * p;
  const curY = y1 + (y2 - y1) * p;

  ctx.save();
  ctx.strokeStyle = CARD_UI.crimson;
  ctx.lineWidth = 8;
  ctx.lineCap = 'round';
  ctx.shadowColor = CARD_UI.shadow;
  ctx.shadowBlur = 8;
  ctx.beginPath();
  ctx.moveTo(x1, y1);
  ctx.lineTo(curX, curY);
  ctx.stroke();
  ctx.restore();
}

function drawCardOverlayTestimonyRow(ctx, text, anchorX, y, align, fontSize, terms, opts = {}) {
  const runs = splitCardOverlayTestimonyRuns(text, terms);
  const totalW = ctx.measureText(text).width;
  const scaleX = opts.maxWidth && totalW > opts.maxWidth ? opts.maxWidth / totalW : 1;
  const startX = align === 'center' ? anchorX - (totalW * scaleX) / 2 : anchorX;
  const strokeW = Number(opts.strokeWidth || 0);
  const strokeColor = opts.strokeColor || CARD_UI.ink;
  const fillColor = opts.fillColor || '#FFFFFF';

  ctx.save();
  ctx.textAlign = 'left';
  ctx.translate(startX, y);
  if (scaleX < 1) ctx.scale(scaleX, 1);

  let cx = 0;
  const underlineY = ctx.textBaseline === 'middle' ? fontSize * 0.52 : fontSize * 0.14;
  for (const run of runs) {
    const segW = ctx.measureText(run.text).width;
    if (strokeW > 0) {
      ctx.lineWidth = strokeW;
      ctx.strokeStyle = strokeColor;
      if (opts.shadow) {
        ctx.shadowColor = opts.shadow.color;
        ctx.shadowOffsetX = opts.shadow.offsetX || 0;
        ctx.shadowOffsetY = opts.shadow.offsetY || 0;
        ctx.shadowBlur = opts.shadow.blur || 0;
      }
      ctx.strokeText(run.text, cx, 0);
    }
    ctx.shadowColor = 'transparent';
    ctx.shadowOffsetX = 0;
    ctx.shadowOffsetY = 0;
    ctx.shadowBlur = 0;
    ctx.fillStyle = run.highlight ? CARD_UI.gold : fillColor;
    ctx.fillText(run.text, cx, 0);
    if (run.highlight && segW > 0) {
      ctx.save();
      ctx.strokeStyle = CARD_UI.gold;
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(cx, underlineY);
      ctx.lineTo(cx + segW, underlineY);
      ctx.stroke();
      ctx.restore();
    }
    cx += segW;
  }
  ctx.restore();
}
/* ---- 纸片卡模块结束 ---- */
function samePhoneSegment(a, b) {
  if (a === b) return true;
  if (!a || !b) return false;
  if (a.segmentId && b.segmentId) return a.segmentId === b.segmentId;
  return a.mode === b.mode && a.owner === b.owner && a.thread === b.thread && a.subtype === b.subtype;
}

export function resolvePhoneState(scene, timingData, current, timing, time) {
  if (!scene?.lines?.length) return null;
  const atLine = (idx) => {
    const item = scene.lines[idx];
    if (!item) return null;
    const p = item.phone === undefined ? scene.phone : item.phone;
    return p && typeof p === 'object' ? p : null;
  };
  let idx = current.line;
  let phone = atLine(idx);
  if (time < current.start) {
    if (idx === 0) return null;
    const prev = atLine(idx - 1);
    if (!prev) return null;
    if (!phone || !samePhoneSegment(phone, prev)) {
      idx = idx - 1;
      phone = prev;
    }
  }
  if (!phone) return null;
  let firstIdx = idx;
  while (firstIdx > 0 && samePhoneSegment(atLine(firstIdx - 1), phone)) firstIdx--;
  const firstEntry = timingData.items.find(e => e.scene === current.scene && e.line === firstIdx);
  const startAt = firstEntry ? firstEntry.start : timing.dialogueStart;
  return { phone, elapsed: Math.max(0, time - startAt) };
}

export function timeline(project) {
  let at=0; const items=[],scenes=[];
  const isNarcissuu=isNarcissuuTheme(project);
  project.scenes.forEach((scene,si)=>{
    const sceneLines=Array.isArray(scene.lines)?scene.lines:[];
    if(!sceneLines.length&&scene.edSequence){
      const start=at,edDuration=Math.max(0,Number(scene.edSequence.duration||0));
      if(edDuration>0){
        items.push({scene:si,line:0,start,end:start+edDuration,data:{id:`${scene.id||'ed'}-seq`,duration:edDuration,hideDialogue:true,hideCast:true,_edSequence:true}});
        at+=edDuration;
      }
      scenes.push({scene:si,start,dialogueStart:start,end:at,transitionDuration:0,backgroundPause:0,actorFade:0});
      return;
    }
    const start=at,backgroundPause=Math.max(0,Math.min(4,Number(scene.backgroundPause||0))),actorFade=Math.max(0,Math.min(1.5,Number(scene.actorFade||0)));const transitionDuration=isNarcissuu?normalizeNarcissuuTransition(scene,project).duration:(scene.transition?.type&&scene.transition.type!=='none'?Math.max(0,Math.min(3,Number(scene.transition.duration??cinemaDurations.get(scene.transition.type)??.6))):0);at+=backgroundPause+actorFade+transitionDuration;const dialogueStart=at+Math.max(0,Math.min(5,Number(sceneLines[0]?.preGap||0)));sceneLines.forEach((line,li)=>{at+=Math.max(0,Math.min(5,Number(line.preGap||0)));const duration=Number(line.duration||3);items.push({scene:si,line:li,start:at,end:at+duration,data:line});at+=duration;});scenes.push({scene:si,start,dialogueStart,end:at,transitionDuration,backgroundPause,actorFade});
  });
  return {items,scenes,total:at};
}

export function locate(project,time,{items}=timeline(project)) {
  return items.find(e=>time<e.end)||items.at(-1)||{scene:0,line:0,start:0,end:1,data:{}};
}

function cgOf(scene,line) {
  const value=line.cg===undefined?scene.cg:line.cg;
  return typeof value==='string'?{url:value}:value;
}

// Derive the entire shot from the timeline, including the silence before its
// first line. Seeking, previewing a single line and sequential export must agree.
function cgSpan(project,items,current,time,isNarcissuu) {
  const idx=items.findIndex(e=>e.scene===current.scene&&e.line===current.line);
  const at=i=>cgOf(project.scenes[items[i].scene],items[i].data);
  const url=at(idx).url;
  let lo=idx,hi=idx;
  while(lo>0&&at(lo-1)?.url===url)lo--;
  while(hi+1<items.length&&at(hi+1)?.url===url)hi++;
  const first=at(lo),last=at(hi);
  const firstItem=items[lo],end=items[hi].end;
  // A line CG following a scene transition begins with its preGap. The
  // transition may be longer than the entire waking/blur effect.
  const start=firstItem.line===0&&firstItem.data.cg!==undefined
    ?firstItem.start-clamp(Number(firstItem.data.preGap||0),0,5)
    :items[lo-1]?.end??0;
  // A clock cue in a pre-gap occupies wall time, not part of the CG push-in.
  let held=0,skip=0;
  for(let i=lo;i<=hi;i++){
    for(const f of effectList(items[i].data.fx)){
      if(!f.holdPerformance||!['timestop_in','timestop_out','reading_steiner','time_leap','nixie_meter'].includes(f.type))continue;
      const from=Math.max(start,items[i].start+f.at);
      const span=Math.max(0,Math.min(end,items[i].start+f.at+f.dur)-from);
      held+=span;skip+=clamp(time-from,0,span);
    }
  }
  const elapsed=clamp(time-start-skip,0,end-start-held),progress=elapsed/Math.max(.001,end-start-held);
  const fadeIn=Math.min(Number(first.fadeIn)||0,items[lo].end-start);
  const fadeOut=Math.min(Number(last.fadeOut)||0,end-Math.max(start,items[hi-1]?.end??0));
  const alpha=Math.min(fadeIn>0?elapsed/fadeIn:1,fadeOut>0?(end-time)/fadeOut:1);
  const lerp=(a,b)=>a+(b-a)*progress;
  const x0=nm_finite(first.panX0,0),x1=nm_finite(last.panX1,x0);
  const y0=nm_finite(first.panY0,0),y1=nm_finite(last.panY1,y0);
  // Reserve enough overscan for both endpoints, even for explicit pan keys.
  const floor=1+Math.max(Math.abs(x0)/960,Math.abs(x1)/960,Math.abs(y0)/540,Math.abs(y1)/540);
  const z0=nm_finite(first.z0,1),z1=nm_finite(last.z1,isNarcissuu?z0:z0+.035);
  return {first,start,end,elapsed,progress,alpha:clamp(alpha,0,1),
    x:lerp(x0,x1),y:lerp(y0,y1),zoom:lerp(Math.max(floor,z0),Math.max(floor,z1))};
}

const imageCache=new Map();
function image(url) {
  if(!url) return Promise.resolve(null);
  if(!imageCache.has(url)) imageCache.set(url,new Promise((resolve,reject)=>{const im=new Image();im.onload=()=>resolve(im);im.onerror=()=>{imageCache.delete(url);reject(new Error('无法载入图片 '+url));};im.src=url;}));
  return imageCache.get(url);
}

function rounded(ctx,x,y,w,h,r) {ctx.beginPath();ctx.roundRect(x,y,w,h,r);}
export function actorRect(member,sourceWidth,sourceHeight,overscan=null){
  const scale=Number(member.scale||1),h=(overscan?sourceHeight:1080)*scale,w=h*sourceWidth/sourceHeight;
  return {w,h,x:Number(member.x??.5)*1920-w/2,y:Number(member.y||0)*1080-(overscan?.top||0)*scale};
}
// A TTS split is still one utterance. Do not bridge speaker changes, edits
// with explicit pages, or unrelated consecutive lines.
function sameUtterance(a,b) {
  const id=String(a?.id||'').match(/^(.*\d-?)([a-z])$/);
  return !!id && b?.id===id[1]+String.fromCharCode(id[2].charCodeAt(0)+1) &&
    a.speaker===b.speaker && !a.hideDialogue && !b.hideDialogue;
}

// Some importers split Chinese by sentence count even when the Japanese
// recording contains several sentences. Match corresponding stops across the
// group. Move boundaries only, never edit the stored lines or their wording.
export function enzaSplitLine(lines,index) {
  const line=lines[index];
  let lo=index,hi=index;
  while(lo>0&&sameUtterance(lines[lo-1],lines[lo]))lo--;
  while(hi+1<lines.length&&sameUtterance(lines[hi],lines[hi+1]))hi++;
  if(lo===hi)return line;
  const group=lines.slice(lo,hi+1);
  if(group.some(l=>!l.translation||!l.text||l.captionCues?.length))return line;
  const ja=group.map(l=>l.text).join(''),zh=group.map(l=>l.translation).join('');
  const stops=(s,re)=>Array.from(s.matchAll(re),m=>m.index+m[0].length);
  const marks=[
    [/[。！？!?]+/gu,/[。！？!?：]+/gu],
    [/…+/gu,/…+/gu],
    [/[」』]/gu,/[”》」』]/gu],
    [/、/gu,/[，、]/gu],
  ].map(([a,b])=>[stops(ja,a),stops(zh,b)]);
  const cuts=[0];
  let src=0,old=0;
  for(const part of group.slice(0,-1)){
    src+=part.text.length;
    old+=part.translation.length;
    const prev=cuts.at(-1);
    let next=old;
    for(const [a,b] of marks){
      const k=a.indexOf(src);
      if(k>=0&&a.length===b.length){
        // Commas are weak evidence. Keep an existing clause boundary, and
        // re-evaluate consumed boundaries against the remaining text below.
        if(!part.text.endsWith('、')||(old>prev&&zh[old-1]!=='，'))next=b[k];
        break;
      }
    }
    // A previous correction may have consumed the next original boundary.
    // Prefer a matching form of address, then a nearby clause boundary.
    if(!/[，、]/u.test(zh[old-1])&&part.text.endsWith('プロデューサーさん、')&&zh.indexOf('制作人先生',prev)>=0)
      next=zh.indexOf('制作人先生',prev)+'制作人先生'.length;
    if(next<=prev){
      const target=prev+(zh.length-prev)*part.text.length/(ja.length-src+part.text.length);
      const options=stops(zh,/[，、；]/gu).filter(i=>i>prev&&i<zh.length);
      next=options.sort((a,b)=>Math.abs(a-target)-Math.abs(b-target))[0];
    }
    if(!(next>prev&&next<zh.length)||/[，。！？、；：）》」』”]/u.test(zh[next]))return line;
    cuts.push(next);
  }
  cuts.push(zh.length);
  const i=index-lo,translation=zh.slice(cuts[i],cuts[i+1]);
  return translation===line.translation?line:{...line,translation};
}

// noMidSplit is a single *page*, possibly with two visual rows. Only
// paginated ENzA uses author cues or automatic page turns. Never let the
// duration of the reading hold participate in a page-time calculation.
export function enzaCaptionCues(line,source,rows,full) {
  const dur=Math.max(.001,Number(line.audioDuration)||Number(line.duration)-Number(line.postGap||0)||3);
  const single=[{text:source,start:0,end:dur}];
  if(full)return single;
  const saved=line.captionCues;
  const authored=saved?.length>1&&saved.every(c=>c.text)&&saved.map(c=>c.text).join('')===source;
  if(!authored&&rows.length<=2)return single;
  const pages=authored?saved.map(c=>c.text):[];
  if(!authored)for(let i=0;i<rows.length;i+=2)pages.push(rows.slice(i,i+2).join(''));
  const timing=line.wordTimes?.length?line.wordTimes:line.speechSegments||[];
  const words=timing.filter(w=>Number.isFinite(w.start)&&w.start>=0&&w.start<dur);
  const clauseEnds=words.slice(1).filter((w,i)=>/[、。！？…—，!?]$/u.test(words[i].word||words[i].text||''));
  const breaks=s=>s.match(/[，。！？；：、…—!?]+/gu)||[];
  const clean=s=>String(s||'').replace(/[\p{P}\p{Z}\s]/gu,'');
  const spoken=words.map(w=>clean(w.word||w.text)).join('');
  const starts=[0];
  let prefix='',japanese='';
  for(let i=1;i<pages.length;i++){
    prefix+=pages[i-1];
    if(authored)japanese+=saved[i-1].sourceJapanese||'';
    const proposed=authored?Number(saved[i].start):NaN;
    const valid=proposed>starts.at(-1)&&proposed<dur;
    const stops=breaks(prefix);
    const paired=breaks(source).length-Number(/[，。！？；：、…—!?]$/u.test(source))===clauseEnds.length;
    const clause=paired&&stops.length&&prefix.endsWith(stops.at(-1))?clauseEnds[stops.length-1]:null;
    const target=clause?.start??(valid?proposed:dur*prefix.length/source.length);
    let start=target;
    // Exact Japanese token alignment wins over estimates. When ASR spelling
    // differs, prefer a genuine breath or a clause onset close to the cue.
    const anchor=clean(japanese);
    let best=Infinity,offset=0;
    for(const [j,w] of words.entries()){
      const at=offset;
      offset+=clean(w.word||w.text).length;
      if(!j||w.start<=starts.at(-1))continue;
      if(anchor&&spoken.startsWith(anchor)&&at===anchor.length){start=w.start;break;}
      const prev=words[j-1];
      const boundary=/[、。！？…—，!?]$/u.test(prev.word||prev.text)||w.start-prev.end>=.18;
      const cost=Math.abs(w.start-target)+(boundary?0:.35);
      if(cost<best){best=cost;start=w.start;}
    }
    if(start<=starts.at(-1)||start>=dur)return single;
    starts.push(start);
  }
  return pages.map((text,i)=>({text,start:starts[i],end:starts[i+1]??dur}));
}

// Measure whole substrings so kerning, fallback fonts and mixed scripts count.
// Among safe partitions minimize row count first, then squared pixel imbalance.
export function wrapBalancedEnza(ctx,text,maxWidthPx) {
  const width=s=>ctx.measureText(s).width, total=width(text);
  if(total<=maxWidthPx)return [text];
  const strongPunc=/[。！？…—」』】》”’!?.]/u;
  const softPunc=/[，、；：,:;]/u;
  const punctuation=/[，。！？、；：…—」』）】》”’％,.!?:;%)\]]/u;
  const tokens=text.match(/制作人先生|制作人|P酱|283事务所|黛?冬优子[酱桑]?|[a-zA-Z0-9]+|./gsu)||[];
  const protectedCuts=new Set();
  // Keep short quoted terms, titles and nested names intact. Long stretches
  // of quoted dialogue can still wrap at an internal phrase boundary.
  for(const m of text.matchAll(/《[^》]{1,16}》|「[^」]{1,16}」|『[^』]{1,16}』|“[^”]{1,16}”|‘[^’]{1,16}’/gu)){
    if(width(m[0])<=maxWidthPx)
      for(let i=1;i<m[0].length;i++)protectedCuts.add(m.index+i);
  }
  const words=new Set();
  if(typeof Intl.Segmenter==='function'){
    for(const part of new Intl.Segmenter('zh',{granularity:'word'}).segment(text))words.add(part.index);
  }
  const cuts=[0];
  let at=0;
  for(const token of tokens){
    // An oversized unbroken Latin string may still span several rows.
    if(/^[a-zA-Z0-9]+$/.test(token)&&width(token)>maxWidthPx){
      for(let k=1;k<token.length;k++)cuts.push(at+k);
    }
    at+=token.length;
    if(at===text.length||(!protectedCuts.has(at)&&!punctuation.test(text[at])&&!/[「『（【《“‘(]/u.test(text[at-1])))cuts.push(at);
  }
  // Greedy longest fitting row gives the minimum count. Cache measured spans
  // for the balancing pass. An indivisible oversized token is fitted at draw time.
  const last=cuts.length-1, cache=new Map();
  function measure(i,j){
    const key=i*cuts.length+j;
    if(!cache.has(key))cache.set(key,width(text.slice(cuts[i],cuts[j])));
    return cache.get(key);
  }
  let count=0;
  for(let i=0;i<last;count++){
    let j=i+1;
    while(j<last&&measure(i,j+1)<=maxWidthPx)j++;
    i=j;
  }
  const target=total/count;
  let paths=new Map([[0,{cost:0,rows:[]}]]);
  for(let row=1;row<=count;row++){
    const next=new Map();
    for(const [i,path] of paths){
      for(let j=row===count?last:i+1;j<=last-(count-row);j++){
        const w=measure(i,j);
        if(w>maxWidthPx&&j>i+1)break;
        const end=cuts[j];
        const prevCh=text[end-1]||'';
        // 强烈优先按语气停顿和句读标点断句，避免硬拆短语；仅在无合适标点时退回词界与均衡宽度
        const detached=/^(?:的|本人|们|了|着|过|吗|吧|呢|啊)/u.test(text.slice(end));
        const penalty=j===last?0:detached?1:strongPunc.test(prevCh)?0:softPunc.test(prevCh)?.09:
          /[「『“《]/u.test(text[end])?.12:words.has(end)?.62:3;
        const shortPenalty=Array.from(text.slice(cuts[i],end).trim()).length<=3?10:0;
        const cost=path.cost+(w-target)**2+(penalty+shortPenalty)*target**2;
        if(!next.has(j)||next.get(j).cost>cost)
          next.set(j,{cost,rows:[...path.rows,text.slice(cuts[i],end)]});
      }
    }
    paths=next;
  }
  return paths.get(last).rows;
}

export function measureEnzaLayout(ctx,project,line,local=0,stillText=false,scene=null,acrossPages=true) {
  const style=project.dialogueStyle||{},mode=style.mode||'zh';
  const showName=style.showSpeakerBadge!==false&&scene?.hideSpeakerBadge!==true&&!line.hideSpeaker&&(line.speaker!=='narrator'||!!line.speakerNameZh);
  const initialSize=Math.max(30,Math.min(60,Number(style.fontSize||44)));
  const full=style.noMidSplit===true,left=Number(style.boxLeft??300),W=Number(style.boxWidth??1320);
  const maxTextW=Math.max(1,W-128);
  const source=mode==='original'?(line.text||''):(line.translation||line.text||'');
  ctx.save();
  ctx.font=`600 ${initialSize}px "Microsoft YaHei","Yu Gothic",sans-serif`;
  const measured=wrapBalancedEnza(ctx,source,maxTextW);
  const cues=enzaCaptionCues(line,source,measured,full);
  const voiceTime=clamp(local,0,cues.at(-1).end);
  const page=captionAt({...line,translation:source,captionCues:cues},voiceTime,stillText,'zh');
  const measurePage=text=>{
    let size=initialSize;
    ctx.font=`600 ${size}px "Microsoft YaHei","Yu Gothic",sans-serif`;
    let rows=text===source?measured:wrapBalancedEnza(ctx,text,maxTextW);
    while(rows.length>2&&size>30){
      size=Math.max(30,Math.round(size*.90));
      ctx.font=`600 ${size}px "Microsoft YaHei","Yu Gothic",sans-serif`;
      rows=wrapBalancedEnza(ctx,text,maxTextW);
    }
    const lh=size*1.36, minH=Number(style.minBoxHeight??176);
    const bodyH=Math.max(minH,rows.length*lh+(rows.length===1?56:64));
    const bottom=1080-Number(style.bottomMargin??30),top=bottom-bodyH,tabTop=top-(showName?58:0);
    return {rows,size,lh,bodyH,bottom,top,tabTop};
  };
  const current=measurePage(page);
  const minTop=acrossPages && cues.length>1
    ? Math.min(...cues.map(c=>measurePage(c.text).tabTop)) : current.tabTop;
  ctx.restore();
  return {...current,showName,full,left,W,maxTextW,cues,safeY:Math.min(820,minTop-24)};
}

function wrap(ctx,text,maxWidth) {
  const result=[];
  for(const paragraph of (text||'').replaceAll('\r','').split('\n')) {
    let line='';
    for(const char of paragraph) {if(line&&ctx.measureText(line+char).width>maxWidth){result.push(line);line=char;}else line+=char;}
    result.push(line);
  }
  return result;
}

function captionColor(hex,speaker){
  if(speaker==='producer')return '#263e68';if(speaker==='president')return '#34364a';if(speaker==='narrator')return '#34334b';
  const values=hex.replace('#','').match(/../g)?.map(x=>parseInt(x,16)/255)||[.7,.3,.6];
  const [r,g,b]=values,max=Math.max(...values),min=Math.min(...values),d=max-min;
  let hue=d===0?320:max===r?60*((g-b)/d%6):max===g?60*((b-r)/d+2):60*((r-g)/d+4);if(hue<0)hue+=360;
  return `hsl(${hue},52%,29%)`;
}

// 新增镜头与调度只根据请求时间计算，不保存上一帧的插值状态。
export function smoothstep(t){const s=Math.max(0,Math.min(1,t));return s*s*(3-2*s);}
// 逐字测宽包含额外字距；不依赖真实浏览器独有的 TextMetrics 字段。
export function drawSpacedText(ctx,text,cx,cy,spacing){
  const rows=[];
  for(const paragraph of String(text??'').replaceAll('\r','').split('\n')){
    let row=[],width=0;
    for(const char of paragraph){
      const w=ctx.measureText(char).width;
      if(row.length&&width+spacing+w>1640&&rows.length===0){rows.push(row);row=[];width=0;}
      width+=(row.length?spacing:0)+w;row.push({char,width:w});
    }
    rows.push(row);if(rows.length>=2)break;
  }
  ctx.save();ctx.textAlign='left';ctx.textBaseline='middle';
  rows.slice(0,2).forEach((row,i)=>{
    const width=row.reduce((sum,c)=>sum+c.width,0)+Math.max(0,row.length-1)*spacing;
    let x=cx-width/2;const y=cy+(i-(Math.min(2,rows.length)-1)/2)*78;
    for(const c of row){ctx.fillText(c.char,x,y);x+=c.width+spacing;}
  });
  ctx.restore();
}
// 所有冲击强度只由句内时间计算，随机寻址与顺序播放共用同一曲线。
export function crimsonImpactProfile(local){
  const p={whiteAlpha:0,redAlpha:0,blackAlpha:0,slashAlpha:0,glitchAlpha:0,vignetteAlpha:0};
  if(!Number.isFinite(local)||local<0)return p;
  if(local<.07){p.whiteAlpha=.88*(1-local/.07);p.redAlpha=.86*(local/.07);}
  else if(local<.24){p.redAlpha=.86;p.slashAlpha=1-(local-.07)/.17;}
  else if(local<.33){p.blackAlpha=.92;p.redAlpha=.22;}
  else if(local<.58){p.redAlpha=.72*(1-(local-.33)/.25);p.glitchAlpha=.55*(1-(local-.33)/.25);}
  else{p.vignetteAlpha=.54+.10*Math.pow(Math.max(0,Math.sin(local*6.5)),4);p.redAlpha=.14*Math.exp(-(local-.58)*2.2);}
  return p;
}
export function crimsonShockProfile(local){
  const p={flashAlpha:0,glitchAlpha:0,vignetteAlpha:0};
  if(!Number.isFinite(local)||local<0)return p;
  if(local<.12)p.flashAlpha=.56*(1-local/.12);
  else if(local>=.18&&local<.32)p.flashAlpha=.40*(1-(local-.18)/.14);
  if(local<.38)p.glitchAlpha=.32*(1-local/.38);
  const cycle=(local*1.35)%1,beat=Math.exp(-Math.pow((cycle-.12)/.07,2))+.65*Math.exp(-Math.pow((cycle-.28)/.08,2));
  p.vignetteAlpha=.42+.26*Math.min(1,beat);return p;
}
const finite=(value,fallback)=>Number.isFinite(Number(value))?Number(value):fallback;
export function resolveCamera(scene,line,time,local,timing){
  const fromLine=line.camera!==undefined,value=fromLine?line.camera:scene?.camera;
  const presets={zoom_in:{fromZoom:1,toZoom:1.10},zoom_out:{fromZoom:1.10,toZoom:1},
    pan_left:{fromPanX:30,toPanX:-30,fromZoom:1.05,toZoom:1.05},pan_right:{fromPanX:-30,toPanX:30,fromZoom:1.05,toZoom:1.05}};
  const cue=typeof value==='string'?Object.assign({},...value.split(/[,，\s]+/).map(p=>presets[p]||{})):value||{};
  const elapsed=fromLine?local:time-timing.start,duration=Math.max(.001,finite(cue.duration,fromLine?Number(line.duration||3):timing.end-timing.start));
  const k=smoothstep((elapsed-finite(cue.start,0))/duration),lerp=(a,b,fallback)=>{const from=finite(cue[a],fallback);return from+(finite(cue[b],from)-from)*k;};
  return {zoom:Math.max(.01,lerp('fromZoom','toZoom',1)),panX:lerp('fromPanX','toPanX',0),panY:lerp('fromPanY','toPanY',0)};
}
const cueList=value=>Array.isArray(value)?value:value?[value]:[];
function visibility(cue){
  if(cue.hidden===true||cue.preset==='hide')return 'hide';
  if(cue.preset?.startsWith('exit_')||cue.preset==='fade_out')return 'exit';
  if(cue.hidden===false||cue.preset?.startsWith('enter_')||['fade_in','show'].includes(cue.preset))return 'show';
  return null;
}
function targets(cue,member,line){
  return cue.character ? cue.character===member.character : !visibility(cue)||member.character===line.speaker;
}
const crowdId = m => typeof m === 'string' ? m : m.character ?? m.id;
const crowdSilhouette = m => Boolean(m.silhouette || m.type === 'silhouette' || m.id === 'producer' || crowdId(m) === 'producer');

export function singleActorScene(project, scene) {
  if (scene.crowdMode === 'normal') return false;
  if (scene.crowdMode === 'single') return true;
  if (project.stage?.singleActorWhenCrowded !== true) return false;
  const ids = new Set();
  const roster = scene.cast?.length ? scene.cast : (scene.lines || []).map(l => l.speaker);
  for (const m of roster) {
    if (m && crowdId(m) && crowdId(m) !== 'narrator' && !crowdSilhouette(m)) ids.add(crowdId(m));
  }
  return ids.size > nm_finite(project.stage.crowdThreshold, 5);
}

// Use the untruncated scene roster, even if the theme or a reaction shot would
// have dropped the speaker. Only an explicit line snapshot supplies partners.
export function singleActorCast(scene, line) {
  const pool = new Map();
  const merge = item => {
    const character = crowdId(item);
    const member = {...pool.get(character), ...(typeof item === 'string' ? {} : item), character};
    pool.set(character, member);
    return member;
  };
  for (const item of scene.cast || []) merge(item);
  const active = (line.activeCast || []).map(merge);
  const allowed = line.privateCast ?? scene.privateCast;
  const visible = m => !m.hidden && (!allowed || allowed.some(a => crowdId(a) === m.character));
  const speaker = pool.get(line.speaker) || {character: line.speaker};
  const silhouettes = active.filter(m => visible(m) && crowdSilhouette(m));
  let lead;
  if (crowdSilhouette(speaker)) {
    if (visible(speaker) && !silhouettes.some(m => m.character === speaker.character)) silhouettes.push(speaker);
    lead = active.find(m => visible(m) && !crowdSilhouette(m));
  } else if (line.speaker && line.speaker !== 'narrator' && visible(speaker)) {
    lead = speaker;
  }
  const left = Number(lead?.x ?? .5) < .5;
  const cast = silhouettes.map((m, i) => {
    // Additional silhouettes share the outer side, leaving the lead's slot free.
    const side = .28 * (i + 1) / silhouettes.length;
    const x = lead ? (left ? 1 - side : side) : (i + 1) / (silhouettes.length + 1);
    return {...m, x, silhouette: true};
  });
  if (lead) cast.push({...lead, x: !silhouettes.length ? .5 : left ? .4 : .6});
  return cast;
}

export function stageCast(scene,line,index,npc){
  const privateCast=line.privateCast??scene.privateCast;
  const allowed=privateCast&&new Set(privateCast.map(actor=>actor.character??actor));
  let cast=line.activeCast;
  if(cast===undefined){
    let first=index;
    while(first>0&&!Array.isArray(scene.lines[first-1].activeCast))first--;
    const previous=first>0?scene.lines[first-1]:null;
    cast=previous?previous.activeCast:npc&&scene.npcMode!=='cast'?[{character:line.speaker,type:'silhouette',x:.5,y:.12,scale:1.04}]:scene.cast||[];
    const members=new Map(cast.map(actor=>[actor.character,actor]));
    // Replay visibility when reading older or partially annotated projects. An exit animates on its own line.
    const hidden=new Set(cast.filter(actor=>actor.hidden).map(actor=>actor.character));
    for(let i=previous?first-1:0;i<=index;i++){
      const beat=scene.lines[i];
      for(const cue of cueList(beat.actorCues)){
        const actor=cue.character||beat.speaker,action=visibility(cue);
        if(action==='show'){
          hidden.delete(actor);
          const original=scene.cast?.find(member=>member.character===actor);
          if(!members.has(actor)&&original)members.set(actor,original);
        }else if(action==='hide'||(action==='exit'&&i<index))hidden.add(actor);
      }
    }
    cast=[...members.values()].filter(actor=>!hidden.has(actor.character)).map(actor=>actor.hidden?{...actor,hidden:false}:actor);
  }else{
    cast=cast.filter(actor=>actor.hidden!==true);
  }
  return allowed?cast.filter(actor=>allowed.has(actor.character)):cast;
}
// All anchors use absolute timeline time, including the gaps inside a group.
function itemSpans(project, scene, timingData) {
  const index = project.scenes.indexOf(scene);
  const entries = timingData.items.filter(e => e.scene === index);
  const spans = [];
  const add = (spec, first, last) => {
    if (!first || !last || last.line < first.line) return;
    const start = first.start + (spec.offset ?? spec.start ?? 0);
    const end = spec.duration == null ? last.end : Math.min(last.end, start + spec.duration);
    spans.push({spec, start, end, first, last});
  };
  for (const spec of scene.itemEvents || []) {
    const first = entries.find(e => e.data.id === (spec.firstId ?? spec.fromLine));
    const lastId = spec.lastId ?? spec.toLine ?? first?.data.id;
    add(spec, first, entries.find(e => e.data.id === lastId));
  }
  for (const entry of entries) {
    const popup = entry.data.itemPopup;
    if (popup && (popup.mode || project.stage?.itemLayoutVersion === 2 || scene.itemEvents?.length))
      add(popup, entry, entry);
  }
  return spans;
}

export function itemSafeBottom(ctx, project, scene, first, last) {
  if (!ctx || project.showDialogue === false || project.dialogueStyle?.box !== 'enza') return 820;
  let safeY = 820;
  for (let i=first; i<=last; i++) {
    const line = project.film_kit?.mode === 'split' ? enzaSplitLine(scene.lines,i) : scene.lines[i];
    if (!line.hideDialogue) safeY = Math.min(safeY, measureEnzaLayout(ctx,project,line,0,false,scene).safeY);
  }
  return safeY;
}

// Shared with offline preflight. Work in screen space after crowd/shot selection.
export function itemCast(project, scene, index, catalog = {}) {
  const line = scene.lines[index];
  if (line.hideCast ?? scene.hideCast) return [];
  if (singleActorScene(project,scene)) return singleActorCast(scene,line);
  const base = stageCast(scene,line,index,catalog.silhouettes?.[line.speaker]);
  return isLineShot(line.shot) ? resolveShotCast({shot:line.shot},project,scene,line,base,catalog,false,null) : base;
}

export function splitPlacement(layout, spec, bounds = {w:820,h:1080,y:0}) {
  const x = clamp(spec.castX ?? .30,.28,.32)*1920;
  // Reserve the full swept width, including hair and raised hands. Apply
  // one uniform framing change about the feet, never stretch the sprite.
  const scale = Math.min(1, 2*Math.min(x-24, layout.left-24-x)/bounds.w);
  const w = bounds.w*scale, h = bounds.h*scale;
  return {x, scale, screenRect:{x:x-w/2, y:1080-(1080-bounds.y)*scale, w, h}};
}

export function resolveItemPlan(project, scene, timingData, time, cast, camera = {}, ui = {}, bounds) {
  const spans = itemSpans(project,scene,timingData);
  const active = spans.find(s => time >= s.start && time < s.end);
  const span = active ?? spans.find(({spec,start,end}) => !spec.hardCut &&
    spec.mode !== 'cinematic_cg' && time >= start-(spec.mode==='split' ? .35 : .20) &&
    time < end+(spec.mode==='split' ? .35 : .20));
  if (!span) return null;
  const {spec,start,end,first,last} = span;
  const elapsed = time-start, totalDuration = end-start+(spec.holdEnd ? 1 : 0);
  const groupId = spec.groupId ?? spec.id ?? first.data.id;
  const current = locate(project,time,timingData);
  const safeY = ui.safeY ?? itemSafeBottom(ui.ctx,project,scene,first.line,last.line);
  const name = spec.speaker || (typeof spec.soloCut === 'string' ? spec.soloCut : null);
  let mode = spec.mode ?? 'focus', fallbackReason = null;
  if (mode === 'split') {
    for (let i=first.line; i<=last.line; i++) {
      const members = cast && i===current.line ? cast : itemCast(project,scene,i,ui.catalog);
      const lead = name || scene.lines[i].speaker;
      if ((members.length !== 1 && !spec.soloCut && !name) ||
          !members.some(m => crowdId(m) === lead)) {
        mode = 'focus';
        fallbackReason = 'ITEM_CAST';
        break;
      }
    }
  }
  const split = mode === 'split', move = split ? .35 : .20;
  const distance = Math.max(0,-elapsed,elapsed-totalDuration);
  if (!active && distance >= move) return null;
  const mix = spec.hardCut ? 1 : elapsed < 0
    ? 1-clamp(-elapsed/move)**3 : (1-clamp(distance/move))**3;
  const base = {...spec, mode, groupId, elapsed, totalDuration, safeY, fallbackReason,
    sceneId:scene.id, lineId:current.data.id, t:time, lead:name || current.data.speaker,
    mix, hideCast:mode!=='split', cgOnly:mode==='cinematic_cg',
    castAlpha:mode==='focus' ? 1-mix : 1, backdropAlpha:mix, active:!!active};
  if (!ui.imageSize && !base.cgOnly) return base;
  return sizeItemPlan(base,ui.imageSize,camera,bounds);
}

function sizeItemPlan(base,imageSize,camera,bounds) {
  const {elapsed,totalDuration,safeY} = base;
  const layout = fitItem(imageSize,base,safeY);
  const frame = {...base,...sampleItem(layout,elapsed,totalDuration,base.hardCut)};
  if (base.mode === 'split') {
    const target = splitPlacement(layout,base,bounds);
    frame.target = target;
    frame.castX = (960+(target.x-960-(camera.panX??0))/(camera.zoom??1))/1920;
    frame.intersectionPx = frame.alpha > 0 ? rectIntersectionArea(target.screenRect,frame.rect) : 0;
  }
  return frame;
}

// The Python gate batches these calls in one DOM-free Node process. A fixed
// angle and monotone slide mean the extreme corners occur at the two endpoints.
export function inspectItem(project, {sceneIndex,first,last,spec,imageSize,toast,tag}, ctx, catalog) {
  const scene=project.scenes[sceneIndex];
  const safeY=itemSafeBottom(ctx,project,scene,first,last);
  if(!(safeY>0)) return {unsafe:true};
  const casts=[];
  for(let i=first;i<=last;i++){
    const members=itemCast(project,scene,i,catalog);
    casts.push(members.filter(m=>{
      const cue=resolveActorCue(m,scene.lines[i],0);
      return cue.alpha>0 || resolveActorCue(m,scene.lines[i],scene.lines[i].duration??3).alpha>0;
    }).map(crowdId));
  }
  if(spec.mode==='cinematic_cg')return {casts,safeY};
  let layout;
  try{layout=fitItem(imageSize,spec,safeY);}
  catch{return {unsafe:true,casts};}
  const frames=[0,1].map(t=>sampleItem(layout,t,4,spec.hardCut));
  const zones=[];
  if(toast)zones.push({x:1160,y:35,w:710,h:76});
  if(tag?.text){
    ctx.font='600 30px "Microsoft YaHei","Yu Gothic",sans-serif';
    const glass=tag.style==='clock_glass';
    zones.push({x:glass?32:26,y:glass?28:24,h:64,
      w:Math.ceil(ctx.measureText(tag.text).width)+(glass?100:112)});
  }
  const unsafe=frames.some(f=>{
    const xs=f.quad.map(p=>p.x),ys=f.quad.map(p=>p.y);
    const box={x:Math.min(...xs),y:Math.min(...ys),w:Math.max(...xs)-Math.min(...xs),h:Math.max(...ys)-Math.min(...ys)};
    return f.quad.some(p=>p.x<0 || p.x>1920 || p.y<0 || p.y>safeY) ||
      zones.some(z=>rectIntersectionArea(box,z)>0);
  });
  const split=spec.mode==='split';
  const actor=split && splitPlacement(layout,spec).screenRect;
  const overlap=split && frames.some(f=>rectIntersectionArea(actor,f.rect)>0);
  return {casts,safeY,unsafe,overlap,cx:layout.cx,scale:layout.scale};
}

// Measure only painted content. A Spine source includes 270px overscan and
// nearly a full screen of transparent padding. Never fit its canvas as a face.
const spriteBounds = new WeakMap();
function normalizedActorBounds(source, engine) {
  const camera=engine?.renderer?.camera, skeleton=engine?.pose?.skeleton;
  if (camera?.viewportWidth && camera.viewportHeight && skeleton?.getBounds) {
    const offset=new window.spine.Vector2(), size=new window.spine.Vector2();
    skeleton.getBounds(offset,size,[]);
    return {x:.5+(offset.x-camera.position.x)/camera.viewportWidth,
      y:.5-(offset.y+size.y-camera.position.y)/camera.viewportHeight,
      w:size.x/camera.viewportWidth,h:size.y/camera.viewportHeight};
  }
  if (spriteBounds.has(source)) return spriteBounds.get(source);
  const canvas=document.createElement('canvas');
  const w=canvas.width=source.width, h=canvas.height=source.height;
  const ctx=canvas.getContext('2d',{willReadFrequently:true});
  ctx.drawImage(source,0,0);
  const pixels=ctx.getImageData(0,0,w,h).data;
  let l=w,t=h,r=0,b=0;
  for(let i=3;i<pixels.length;i+=4)if(pixels[i]){
    const p=i>>2,x=p%w,y=Math.floor(p/w);
    l=Math.min(l,x);t=Math.min(t,y);r=Math.max(r,x+1);b=Math.max(b,y+1);
  }
  const box=r>l?{x:l/w,y:t/h,w:(r-l)/w,h:(b-t)/h}:{x:0,y:0,w:1,h:1};
  spriteBounds.set(source,box);
  return box;
}

// The planned framing handles the normal pose. A gesture wider than the
// envelope must still clear the card after camera, movement and mirror.
function guardSplitActor(ctx, plan, member, source, rect, engine) {
  if (!plan?.target || member.character!==plan.lead || !plan.active) return;
  const matrix=ctx.getTransform?.();
  if (!matrix?.transformPoint) return;
  const box=normalizedActorBounds(source,engine);
  const x=rect.x+(member.flip?1-box.x-box.w:box.x)*rect.w;
  const y=rect.y+box.y*rect.h;
  const points=popupQuad({x,y,w:box.w*rect.w,h:box.h*rect.h}).map(p=>matrix.transformPoint(p));
  const xs=points.map(p=>p.x*1920/ctx.canvas.width), ys=points.map(p=>p.y*1080/ctx.canvas.height);
  const l=Math.min(...xs),r=Math.max(...xs),t=Math.min(...ys),b=Math.max(...ys);
  const pivot=plan.target.x;
  const k=Math.min(1,(plan.left-24-pivot)/Math.max(1,r-pivot),(pivot-24)/Math.max(1,pivot-l));
  if(k<1){
    ctx.setTransform(ctx.canvas.width/1920,0,0,ctx.canvas.height/1080,0,0);
    ctx.translate(pivot,1080);ctx.scale(k,k);ctx.translate(-pivot,-1080);
    ctx.scale(1920/ctx.canvas.width,1080/ctx.canvas.height);
    ctx.transform(matrix.a,matrix.b,matrix.c,matrix.d,matrix.e,matrix.f);
  }
  plan.screenRect={x:pivot+(l-pivot)*k,y:1080+(t-1080)*k,w:(r-l)*k,h:(b-t)*k};
  plan.intersectionPx=rectIntersectionArea(plan.screenRect,plan.rect);
}

export function resolveActorCue(member,line,local,options={}){
  const list=value=>Array.isArray(value)?value:value&&typeof value==='object'?[value]:[];
  const allowSilBeat=options.silhouetteBeatMotion!==false;
  const keepBeat=c=>allowSilBeat||!(c.beatKind||c.preset==='silhouette_shock'||c.preset==='silhouette_bow');
  const cue=Object.assign({},member,...list(member.actorCues).filter(c=>c&&(!c.character||c.character===member.character)&&keepBeat(c)),...list(line.actorCues).filter(c=>c&&targets(c,member,line)&&keepBeat(c)));
  const lineDur=Math.max(.001,finite(line.duration||3,3)),preset=cue.preset;
  const defaultDur=preset==='silhouette_shock'?.25:preset==='silhouette_bow'?.45:preset==='fade_in'&&cue.beatKind==='enter'?.35:.55;
  const dur=Math.max(.001,finite(cue.duration,defaultDur));
  const startOffset=Math.max(0,finite(cue.start,0));
  const rel=local-startOffset;
  const enter=smoothstep(local/dur),exit=smoothstep((local-Math.max(0,lineDur-dur))/dur),near=smoothstep(local/Math.min(1.1,lineDur*.75));
  const result={dx:0,dy:0,scaleMult:1,rot:0,alpha:1,targetX:Number(member.x??.5),framing:cue.framing,outfit:cue.outfit};
  if(preset==='enter_left'||preset==='enter_right'){result.dx=(preset==='enter_left'?-220:220)*(1-enter);result.alpha=enter;}
  else if(preset==='fade_in'||preset==='silhouette_enter')result.alpha=smoothstep(rel/dur);
  else if(preset==='exit_left'||preset==='exit_right'){result.dx=(preset==='exit_left'?-240:240)*exit;result.alpha=1-exit;}
  else if(preset==='fade_out')result.alpha=1-exit;
  else if(preset==='approach'){result.scaleMult=1+.14*near;result.dy=24*near;}
  else if(preset==='retreat'){result.scaleMult=1-.12*near;result.dy=-14*near;}
  else if(preset==='silhouette_shock'){
    if(rel>=0&&rel<dur){
      const p=rel/dur,env=Math.sin(p*Math.PI);
      result.dx=Math.sin(p*Math.PI*4)*18*(1-p*.35);
      result.dy=-16*env;
      result.scaleMult=1-.015*env;
    }
  }else if(preset==='silhouette_bow'){
    if(rel>=0&&rel<dur){
      const p=rel/dur,bow=p<.45?smoothstep(p/.45):1-smoothstep((p-.45)/.55);
      result.dy=36*bow;
      result.scaleMult=1+.012*bow;
      result.rot=.015*bow*(member.flip?-1:1);
    }
  }
  const fadeInDur=finite(cue.fadeIn,0);
  if(fadeInDur>0&&local<fadeInDur)result.alpha*=smoothstep(local/fadeInDur);
  const interpolate=(from,to,fallback)=>{const a=finite(cue[from],fallback);return a+(finite(cue[to],a)-a)*enter;};
  if(cue.fromX!==undefined||cue.toX!==undefined){result.targetX=interpolate('fromX','toX',Number(member.x??.5));result.dx=(result.targetX-Number(member.x??.5))*1920;}
  if(cue.fromY!==undefined||cue.toY!==undefined)result.dy=(interpolate('fromY','toY',Number(member.y??0))-Number(member.y??0))*1080;
  if(cue.fromScale!==undefined||cue.toScale!==undefined)result.scaleMult=interpolate('fromScale','toScale',1);
  if(cue.fromAlpha!==undefined||cue.toAlpha!==undefined)result.alpha=interpolate('fromAlpha','toAlpha',1);
  if(cue.hidden===true&&!['enter_left','enter_right','fade_in','silhouette_enter'].includes(preset))result.alpha=0;
  if(member.hidden===true&&Array.isArray(line.activeCast))result.alpha=0;
  result.alpha=Math.max(0,Math.min(1,result.alpha));return result;
}

export function resolveAutoCastSlide(project,scene,current,local,targetCast,catalog,single,inBlank,cgLoaded){
  const cfg=project?.stage?.autoCastSlide;
  if(!cfg||single||inBlank||cgLoaded||!scene||!current||!Array.isArray(targetCast))return null;
  const opt=typeof cfg==='object'?cfg:{};
  const enterDur=Math.max(.05,Number(opt.enterDur??.46));
  const exitDur=Math.max(.05,Number(opt.exitDur??.38));
  const shiftDur=Math.max(.05,Number(opt.shiftDur??.48));
  const dist=Math.max(40,Number(opt.distancePx??185));
  const line=scene.lines?.[current.line];
  if(!line)return null;
  const tLocal=Math.max(0,Number(local)||0);
  const easeOut=t=>{const u=1-Math.max(0,Math.min(1,t));return 1-u*u*u;};
  const easeIn=t=>{const u=Math.max(0,Math.min(1,t));return u*u*u;};
  const easeInOut=t=>{const u=Math.max(0,Math.min(1,t));return u<.5?4*u*u*u:1-Math.pow(-2*u+2,3)/2;};
  const manualChars=new Set(cueList(line.actorCues).map(c=>c.character||line.speaker));
  let prevCast=[];
  let prevWasStage=false;
  if(current.line>0){
    const prevLine=scene.lines[current.line-1];
    const prevBlank=Boolean(prevLine&&(prevLine.hideCast??scene.hideCast))||Boolean(prevLine?.cg&&prevLine.cg.hideCast!==false);
    if(prevLine&&!prevBlank){
      prevWasStage=true;
      const prevNpc=catalog?.silhouettes?.[prevLine.speaker];
      const basePrev=stageCast(scene,prevLine,current.line-1,prevNpc);
      prevCast=isLineShot(prevLine.shot)?resolveShotCast({shot:prevLine.shot},project,scene,prevLine,basePrev,catalog,false,null):basePrev;
    }
  }
  const prevMap=new Map(prevCast.map(m=>[m.character,m]));
  const curIds=new Set(targetCast.map(m=>m.character));
  const motionByChar=new Map();
  for(const m of targetCast){
    if(manualChars.has(m.character))continue;
    const prev=prevMap.get(m.character);
    const curX=Number(m.x??.5);
    if(!prev){
      if(tLocal<enterDur){
        const k=easeOut(tLocal/enterDur);
        const alpha=Math.max(0,Math.min(1,tLocal/(enterDur*.72)));
        const side=curX<.48?-1:(curX>.52?1:0);
        const dScale=prevWasStage?1:.62;
        const dx=side*dist*dScale*(1-k);
        const dy=side===0?26*dScale*(1-k):0;
        motionByChar.set(m.character,{dx,dy,alpha});
      }
    }else{
      const prevX=Number(prev.x??.5);
      if(Math.abs(prevX-curX)>.012&&tLocal<shiftDur){
        const k=easeInOut(tLocal/shiftDur);
        motionByChar.set(m.character,{dx:(prevX-curX)*1920*(1-k),dy:0,alpha:1});
      }
    }
  }
  const exiting=[];
  if(prevWasStage&&tLocal>=0&&tLocal<exitDur){
    const k=easeIn(tLocal/exitDur);
    const alpha=Math.max(0,Math.min(1,1-k));
    if(alpha>.004){
      for(const p of prevCast){
        if(curIds.has(p.character)||manualChars.has(p.character))continue;
        const px=Number(p.x??.5);
        const side=px<=.5?-1:1;
        exiting.push({...p,_exiting:true,_slideDx:side*dist*k,_slideDy:0,_slideAlpha:alpha});
      }
    }
  }
  return {motionByChar,exiting};
}

export function effectList(...values){
  return values.flatMap(v=>Array.isArray(v)?effectList(...v):typeof v==='string'?v.split(/[,，+\s]+/).filter(Boolean).map(type=>({type})):v&&typeof v==='object'?[v]:[]);
}
export function rainSegments(time,count=95){
  const mod=(v,n)=>(v%n+n)%n;
  return Array.from({length:count},(_,i)=>{const speed=650+(i*137%570),x=mod(i*733.31-time*speed*.28,2200)-140,y=mod(i*367.73+time*speed,1220)-100;return [x,y,x-16,y+50+(i%4)*12];});
}
export function coverRect(sw,sh,x=0,y=0,w=1920,h=1080,zoom=1){
  const scale=Math.max(w/sw,h/sh)*zoom;
  return {x:x+(w-sw*scale)/2,y:y+(h-sh*scale)/2,w:sw*scale,h:sh*scale};
}
export function captionRows(text,limit=18){
  const result=[];limit=Math.max(17,Math.min(22,Number(limit)||18));
  for(const paragraph of String(text).split('\n')){
    let chars=Array.from(paragraph);
    while(chars.length>limit){
      let cut=limit;
      for(let i=limit;i>=Math.max(8,limit-5);i--)if(/[，。！？、,.!?\s]/.test(chars[i-1])){cut=i;break;}
      if(/^[，。！？、,.!?」』）]/.test(chars[cut]||''))cut--;
      result.push(chars.splice(0,cut).join(''));
    }
    if(chars.length)result.push(chars.join(''));
  }
  return result.length?result:[''];
}
export function portraitCrop(actor){
  const {canvas,engine}=actor,b=engine.pose.bounds,camera=engine.renderer?.camera;
  const framing={knees:.85,waist:.66,chest:.52,face:SHOT_FACE_FRAMING_HEIGHT}[engine.framing]||1;
  const view=engine.framing==='full'?Math.max(b.height,b.width/(engine.referenceAspect||700/1080))*1.06:engine.framing==='face'?b.height*framing:Math.max(b.height*framing,b.width*.7/(engine.referenceAspect||700/1080));
  const viewHeight=camera?.viewportHeight||view*1.5,viewWidth=camera?.viewportWidth||viewHeight*canvas.width/canvas.height;
  const head=engine.pose.skeleton?.bones?.find(bone=>/^(head|atama|頭)(?:[_\d]|$)/i.test(bone.data?.name||''));
  const cx=camera?.position?.x??b.x+b.width/2,cy=camera?.position?.y??b.y+b.height*1.03-view/2;
  const px=canvas.width*(.5+((head?.worldX??b.x+b.width/2)-cx)/viewWidth),py=canvas.height*(.5-((head?.worldY??b.y+b.height*.85)-cy)/viewHeight);
  const size=Math.min(canvas.width,canvas.height,Math.max(100,b.height*.34/viewHeight*canvas.height));
  return {x:Math.max(0,Math.min(canvas.width-size,px-size/2)),y:Math.max(0,Math.min(canvas.height-size,py-size*.45)),size};
}
function cover(ctx,im,x=0,y=0,w=1920,h=1080,zoom=1){const r=coverRect(im.width,im.height,x,y,w,h,zoom);ctx.drawImage(im,r.x,r.y,r.w,r.h);}

// Only undefined inherits the scene motion. Explicit null/false stop it.
export function resolveBgMotion(scene, line = {}) {
  const m = line.bgMotion === undefined ? scene.bgMotion : line.bgMotion;
  const num = (key, fallback) => nm_finite(m[key], fallback);
  switch (m?.type) {
    case 'train_window':
    case 'scroll_x': {
      const train = m.type === 'train_window';
      const scroll = {
        type: m.type, direction: m.direction === 1 ? 1 : -1,
        speedPxPerSec: Math.max(0, num('speedPxPerSec', train ? 240 : 55)),
      };
      if (!train) return {...scroll, bobAmpY: num('bobAmpY', 0)};
      const period = num('railPeriodSec', 2.4);
      return {
        ...scroll, windowBgUrl: m.windowBgUrl, frameOverlayUrl: m.frameOverlayUrl,
        swayHz: num('swayHz', 1.35), swayAmpY: num('swayAmpY', 2.8),
        railPeriodSec: period > 0 ? period : 2.4, glassGlint: m.glassGlint !== false,
      };
    }
    case 'water_shimmer':
      return {type: m.type, waterTopRatio: clamp(num('waterTopRatio', .56)), ampPx: num('ampPx', 3.2)};
    case 'ambient_drift':
      return {type: m.type, style: ['stage_beams', 'sunbeams'].includes(m.style) ? m.style : 'bokeh'};
    default: return null;
  }
}

function bgMotionUrls({bgMotion: m}) {
  return m?.type === 'train_window' ? [m.windowBgUrl, m.frameOverlayUrl] : [];
}

function trainSway(m, t) {
  const rail = t % m.railPeriodSec;
  const pulse = rail < .18 ? 2.2 * Math.sin(rail / .18 * Math.PI * 4) * Math.exp(-rail * 20) : 0;
  return Math.sin(t * 2 * Math.PI * m.swayHz) * m.swayAmpY + pulse;
}

// Bake the two halves at integer boundaries. A single pattern fill avoids both
// fractional seams and per-tile blur edges. Keep only the current panorama.
function drawPanorama(ctx, im, m, t, zoom, pad, panX, cache) {
  if (cache.image !== im) {
    const tile = document.createElement('canvas');
    tile.width = 2 * im.width;
    tile.height = im.height;
    const g = tile.getContext('2d');
    g.drawImage(im, 0, 0);
    g.translate(tile.width, 0);
    g.scale(-1, 1);
    g.drawImage(im, 0, 0);
    cache.pattern = ctx.createPattern(tile, 'repeat-x');
    cache.image = im;
  }
  const bob = m.bobAmpY || 0;
  const h = (1080 + 2 * (pad + Math.abs(bob))) * Math.max(1, zoom);
  const scale = h / im.height;
  const dx = m.direction * (t * m.speedPxPerSec % (2 * im.width * scale));
  const y = (1080 - h) / 2 + bob * Math.sin(t * 1.4);
  ctx.save();
  ctx.translate(dx, y);
  ctx.scale(scale, scale);
  ctx.fillStyle = cache.pattern;
  // Compensate the camera translation only at the fill edges, never in tile scale.
  ctx.fillRect((-dx - pad - panX) / scale, 0, (1920 + 2 * pad) / scale, im.height);
  ctx.restore();
}

function drawTrainFrame(ctx, m, frame, t, dy, zoom) {
  ctx.save();
  ctx.translate(0, dy);
  if (m.glassGlint) {
    const x = 960 + Math.sin(t * .23) * 1380;
    const light = ctx.createLinearGradient(x - 210, 470, x + 210, 610);
    light.addColorStop(0, 'rgba(255,255,255,0)');
    light.addColorStop(.5, 'rgba(255,255,255,0.06)');
    light.addColorStop(1, 'rgba(255,255,255,0)');
    ctx.fillStyle = light;
    ctx.fillRect(0, -32, 1920, 1144);
  }
  if (frame) cover(ctx, frame, 0, 0, 1920, 1080, Math.max(zoom, 1 + (Math.abs(m.swayAmpY) + 2.2) / 540));
  ctx.restore();
}

const bgHash = i => {
  const n = Math.sin(i * 127.1 + 311.7) * 43758.5453;
  return n - Math.floor(n);
};

function drawLightSpots(ctx, t, top, water) {
  for (let i = 0; i < (water ? 18 : 22); i++) {
    const seed = i * 5;
    const phase = bgHash(seed) * Math.PI * 2;
    const freq = (.6 + bgHash(seed + 1)) * (water ? 2 : .23);
    const wave = .5 + .5 * Math.sin(t * freq + phase);
    const x = bgHash(seed + 2) * 1920 + (water ? 0 : 45 * Math.sin(t * .21 + phase));
    const y = top + bgHash(seed + 3) * (1080 - top) + (water ? 0 : 32 * Math.cos(t * .28 + phase));
    const r = (water ? 8 : 30) + bgHash(seed + 4) * (water ? 22 : 70);
    const alpha = water ? .8 * (.35 + .65 * wave) : .06 + .12 * wave;
    const rgb = i % 2 ? '255,234,246' : '255,218,148';
    ctx.save();
    ctx.translate(x, y);
    if (water) ctx.scale(1, .22);
    const glow = ctx.createRadialGradient(0, 0, 0, 0, 0, r);
    glow.addColorStop(0, `rgba(${rgb},${alpha})`);
    glow.addColorStop(water ? .25 : .68, `rgba(${rgb},${alpha * (water ? .35 : .7)})`);
    glow.addColorStop(1, `rgba(${rgb},0)`);
    ctx.fillStyle = glow;
    ctx.fillRect(-r, -r, r * 2, r * 2);
    ctx.restore();
  }
}

function drawWater(ctx, im, rect, m, t) {
  const top = Math.round(1080 * m.waterTopRatio);
  if (top >= 1080) return;
  ctx.save();
  ctx.beginPath();
  ctx.rect(0, top, 1920, 1080 - top);
  ctx.clip();
  // Sample the original cover, never a previously displaced frame or strip.
  const sy = im.height / rect.h;
  for (let y = top; y < 1080; y += 4) {
    const h = Math.min(4, 1080 - y);
    const dx = Math.sin(y * .09 + t * 2.6) * m.ampPx * (y - top) / (1080 - top);
    ctx.drawImage(im, 0, (y - rect.y) * sy, im.width, h * sy, rect.x + dx, y, rect.w, h);
  }
  drawLightSpots(ctx, t, top, true);
  ctx.restore();
}

function drawAmbient(ctx, style, t) {
  if (style === 'bokeh') return drawLightSpots(ctx, t, 0, false);
  const sun = style === 'sunbeams';
  const colors = ['255,148,217', '119,225,255', '150,255,194', '255,239,211'];
  ctx.save();
  for (let i = 0; i < (sun ? 3 : 4); i++) {
    const phase = t * (.39 + i * .035) + i * 2.3;
    const x = sun ? -180 + i * 310 : 240 + i * 480;
    const end = sun ? x + 840 : 960 + (960 - x) * .42 + 520 * Math.sin(phase);
    const radius = sun ? 205 : 295;
    const alpha = sun ? .085 + .035 * Math.sin(phase) : .12 + .03 * Math.cos(phase);
    const rgb = sun ? '255,244,211' : colors[i];
    const light = ctx.createLinearGradient(0, 0, 0, 1080);
    light.addColorStop(0, `rgba(${rgb},${alpha})`);
    light.addColorStop(1, `rgba(${rgb},0)`);
    ctx.fillStyle = light;
    ctx.beginPath();
    ctx.moveTo(x - 35, 0);
    ctx.lineTo(x + 35, 0);
    ctx.lineTo(end + radius, 1080);
    ctx.lineTo(end - radius, 1080);
    ctx.closePath();
    ctx.fill();
  }
  ctx.restore();
}

function panel(ctx,x,y,w,h,fill='#172139ee',radius=18){ctx.fillStyle=fill;rounded(ctx,x,y,w,h,radius);ctx.fill();}
function labelRows(ctx,text,x,y,width,size=30,color='#fff',maxRows=12){ctx.font=`600 ${size}px "Microsoft YaHei","Yu Gothic",sans-serif`;ctx.fillStyle=color;wrap(ctx,String(text||''),width).slice(0,maxRows).forEach((row,i)=>ctx.fillText(row,x,y+i*size*1.5));}
function crimsonStripes(ctx,local,alpha,count){
  // 帧号与条纹序号构成固定种子，避免随机数及跨帧纹理缓存。
  const frame=Math.floor(local*48),noise=i=>{const n=Math.sin(i*127.1+frame*311.7)*43758.5453;return n-Math.floor(n);};
  for(let i=0;i<count;i++){
    const x=-38+noise(i*4)*300,y=90+noise(i*4+1)*680,w=900+noise(i*4+2)*1000,h=4+noise(i*4+3)*22;
    ctx.fillStyle=`rgba(255, 20, 45, ${alpha*.45})`;ctx.fillRect(x,y,w,h);
    ctx.fillStyle=`rgba(0, 220, 255, ${alpha*.28})`;ctx.fillRect(x+10,y,w,h);
  }
}
/** 2026-12-09 雨：远中近三层雨丝 + 地面溅点 + 冷色薄雾。fx.intensity 0.4–1.6，fx.tint=false 关色调。 */
function drawRainV2(ctx,time,fx={}){
  const k=Math.max(.3,Math.min(1.8,Number(fx.intensity??1))),mod=(v,n)=>(v%n+n)%n,wind=Number(fx.wind??.22);
  if(fx.tint!==false){const g=ctx.createLinearGradient(0,0,0,1080);g.addColorStop(0,`rgba(70,90,125,${.16*k})`);g.addColorStop(1,`rgba(40,52,80,${.10*k})`);ctx.fillStyle=g;ctx.fillRect(0,0,1920,1080);}
  const layers=[{n:150,len:26,speed:1500,w:1,a:.20},{n:95,len:46,speed:2100,w:1.5,a:.30},{n:34,len:92,speed:2900,w:2.4,a:.38}];
  layers.forEach((L,li)=>{
    const n=Math.round(L.n*k);ctx.lineWidth=L.w;ctx.lineCap='round';
    for(let i=0;i<n;i++){
      const seed=i*928.371+li*311.7,sp=L.speed*(.8+(i*37%23)/55),len=L.len*(.75+(i*13%7)/12);
      const y=mod(seed*1.7+time*sp,1080+len*2)-len,x=mod(seed*3.1+time*sp*wind,2120)-100;
      const a=L.a*(.6+(i*7%5)/10);
      ctx.strokeStyle=`rgba(214,226,245,${a})`;ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x-len*wind,y+len);ctx.stroke();
    }
  });
  // 地面溅点：在画面下 18% 闪现的小椭圆
  const splashes=Math.round(26*k);
  for(let i=0;i<splashes;i++){
    const period=.42+(i%5)*.07,ph=mod(time+i*.173,period)/period;if(ph>.55)continue;
    const x=mod(i*487.3+Math.floor((time+i*.173)/period)*211.9,1920),y=900+mod(i*97.1,170),r=3+ph*16;
    ctx.strokeStyle=`rgba(225,234,250,${.38*(1-ph/.55)})`;ctx.lineWidth=1.2;ctx.beginPath();ctx.ellipse(x,y,r,r*.28,0,0,Math.PI*2);ctx.stroke();
  }
  // 近景几滴大雨点（虚焦）
  if(fx.near!==false)for(let i=0;i<5;i++){const sp=3300+i*240,y=mod(i*411+time*sp,1500)-200,x=mod(i*733+time*sp*wind,2100)-90;const g=ctx.createLinearGradient(x,y,x-60*wind,y+170);g.addColorStop(0,'rgba(230,238,255,0)');g.addColorStop(1,'rgba(230,238,255,.22)');ctx.strokeStyle=g;ctx.lineWidth=5;ctx.beginPath();ctx.moveTo(x,y);ctx.lineTo(x-170*wind,y+170);ctx.stroke();}
  const fog=ctx.createLinearGradient(0,760,0,1080);fog.addColorStop(0,'rgba(190,205,230,0)');fog.addColorStop(1,`rgba(190,205,230,${.10*k})`);ctx.fillStyle=fog;ctx.fillRect(0,760,1920,320);
}
/** 2026-12-09 被车撞：t<0 车灯从右侧逼近变亮；t=0 白闪；随后红黑暗角、可选落黑。t 以 fx.at 为零点（秒）。 */
function drawCarImpact(ctx,t,fx={}){
  const side=fx.side==='left'?-1:1,cx=960+side*Number(fx.lightX??520),cy=Number(fx.lightY??610);
  if(t<0&&t>-1.6){
    const p=1+t/1.6,ease=p*p,r=180+1300*ease;
    for(const dx of[-150,150]){const g=ctx.createRadialGradient(cx+dx*ease,cy,8,cx+dx*ease,cy,r);g.addColorStop(0,`rgba(255,252,236,${.92*ease})`);g.addColorStop(.25,`rgba(255,240,205,${.55*ease})`);g.addColorStop(1,'rgba(255,240,205,0)');ctx.fillStyle=g;ctx.fillRect(0,0,1920,1080);}
    ctx.fillStyle=`rgba(255,250,238,${.35*ease*ease})`;ctx.fillRect(0,0,1920,1080);
  }else if(t>=0){
    const flash=t<.10?1:Math.max(0,1-(t-.10)/.55);
    if(flash>0){ctx.fillStyle=`rgba(255,255,255,${flash})`;ctx.fillRect(0,0,1920,1080);}
    if(t>.1){const a=Math.min(.75,(t-.1)*1.4);const g=ctx.createRadialGradient(960,520,160,960,520,1150);g.addColorStop(0,'rgba(60,0,8,0)');g.addColorStop(1,`rgba(40,0,6,${a})`);ctx.fillStyle=g;ctx.fillRect(0,0,1920,1080);}
    const toBlack=Number(fx.toBlack??0);if(toBlack>0&&t>.4){ctx.fillStyle=`rgba(0,0,0,${Math.min(1,(t-.4)/toBlack)})`;ctx.fillRect(0,0,1920,1080);}
  }
}
function clockMinutes(value, defaultMinutes) {
  const match = /^([01]?\d|2[0-3]):([0-5]\d)$/.exec(value);
  return match ? Number(match[1]) * 60 + Number(match[2]) : defaultMinutes;
}

function drawClockFace(ctx, cx, cy, radius, minutes, detailed, customAngles) {
  ctx.save();
  ctx.translate(cx, cy);
  ctx.strokeStyle = customAngles?.ringColor ?? '#f6f5f2';
  ctx.fillStyle = customAngles?.ringColor ?? '#f6f5f2';
  ctx.lineWidth = detailed ? 2.5 : 1.6;
  ctx.lineCap = 'round';
  ctx.beginPath();
  ctx.arc(0, 0, radius, 0, Math.PI * 2);
  if (customAngles?.ringGlow) {
    ctx.shadowColor = customAngles.glowColor;
    ctx.shadowBlur = 9;
  }
  ctx.stroke();
  if (detailed) {
    for (let i = 0; i < 12; i++) {
      const angle = i * Math.PI / 6;
      ctx.beginPath();
      ctx.arc(Math.sin(angle) * (radius - 10), -Math.cos(angle) * (radius - 10),
        i % 3 === 0 ? 2.4 : 1.5, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.shadowColor = customAngles?.glowColor ?? '#efd39899';
    ctx.shadowBlur = 6;
  }
  for (const [period, length, width] of [[720, .47, .047], [60, .74, .033]]) {
    const deg = period === 720 ? customAngles?.hourDeg : customAngles?.minuteDeg;
    const angle = deg == null ? minutes / period * Math.PI * 2 : deg * Math.PI / 180;
    ctx.strokeStyle = period === 720 ? customAngles?.handColor ?? '#f3dcae' : customAngles?.accentColor ?? '#faf9f6';
    ctx.lineWidth = Math.max(1.5, radius * width);
    ctx.beginPath();
    ctx.moveTo(0, 0);
    ctx.lineTo(Math.sin(angle) * radius * length, -Math.cos(angle) * radius * length);
    ctx.stroke();
  }
  ctx.fillStyle = customAngles?.handColor ?? '#f3dcae';
  ctx.beginPath();
  ctx.arc(0, 0, Math.max(2, radius * .036), 0, Math.PI * 2);
  ctx.fill();
  ctx.restore();
}

function drawEyelids(ctx, p) {
  const opening = p < .48 ? .45 * smoothstep((p - .22) / .26)
    : p < .58 ? .45 - .13 * smoothstep((p - .48) / .10)
    : .32 + .68 * smoothstep((p - .58) / .42);
  if (opening === 0) {
    ctx.fillStyle = '#000';
    ctx.fillRect(0, 0, CANVAS_W, CANVAS_H);
    return;
  }
  const edge = CANVAS_H / 2 - opening * (CANVAS_H / 2 + 80);
  for (let side = 0; side < 2; side++) {
    ctx.save();
    if (side === 1) {
      ctx.translate(0, CANVAS_H);
      ctx.scale(1, -1);
    }
    const shade = ctx.createLinearGradient(0, edge, 0, edge + 80);
    shade.addColorStop(0, '#000');
    shade.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = shade;
    ctx.fillRect(0, 0, CANVAS_W, edge + 80);
    ctx.restore();
  }
}

const CLOCK_THEMES = {
  warm_dawn: {
    ringGlow: true, center: '#fff8e9', edge: '#edc29b', halo: '#ffe6ac88', ringColor: '#89542c',
    handColor: '#704223', accentColor: '#b47733', glowColor: '#efb64f99', subtitle: '#774731',
  },
  morning_ivory: {
    ringGlow: true, center: '#fffdf3', edge: '#e9ddca', halo: '#ffe4aa66', ringColor: '#80613e',
    handColor: '#5e4a37', accentColor: '#ab7837', glowColor: '#e8b14a88', subtitle: '#665541',
  },
  warm_afternoon: {
    center: '#2b272c', edge: '#1b191e', halo: 'rgba(255, 224, 186, 0.10)',
    ringColor: '#faf5ec', handColor: '#fff9ef', accentColor: '#f2c98a',
    glowColor: '#f2c98a66', subtitle: '#dcd3c6',
  },
  warm_dusk: {
    center: '#2f2127', edge: '#19141c', halo: 'rgba(255, 168, 122, 0.14)',
    ringColor: '#fff4e8', handColor: '#fff6eb', accentColor: '#f6b478',
    glowColor: '#f6b47866', subtitle: '#e4cfc2',
  },
  soft_ivory: {
    center: '#262532', edge: '#171722', ringColor: '#faf7f0', handColor: '#fffaf2',
    accentColor: '#e0d8f2', glowColor: '#dacff666', subtitle: '#dad5e4',
  },
};

// Angles are unwrapped degrees clockwise from noon. Only the digits track every elapsed minute.
export function computeClockWipeState(trans, p) {
  const start = clockMinutes(trans.fromTime, 0);
  const end = clockMinutes(trans.toTime, start);
  const reverse = trans.direction === 'ccw';
  let deltaMin = reverse ? -((start - end + 1440) % 1440) : (end - start + 1440) % 1440;
  const gentle = reverse || trans.gentle === true || trans.maxRevolutions != null || trans.theme != null
    || trans.holdStart != null || trans.holdEnd != null || trans.dayLabel != null;
  if (!gentle) {
    const eased = smoothstep((p - .15) / .70);
    const displayMinutes = start + deltaMin * eased;
    return { gentle, eased, displayMinutes, minuteDeg: displayMinutes * 6, hourDeg: displayMinutes / 2,
      fadeIn: .2, enter: smoothstep(p / .2), exit: smoothstep((1 - p) / .2),
      faceAlpha: smoothstep((p - .15) / .10) * smoothstep((1 - p) / .20) };
  }

  const fadeIn = Number(trans.fadeIn ?? .16), fadeOut = Number(trans.fadeOut ?? .20);
  const enter = fadeIn > 0 ? smoothstep(p / fadeIn) : 1;
  const exit = fadeOut > 0 ? smoothstep((1 - p) / fadeOut) : 1;
  const holdStart = Number(trans.holdStart ?? .22), holdEnd = Number(trans.holdEnd ?? .24);
  const u = clamp((p - holdStart) / Math.max(.05, 1 - holdStart - holdEnd));
  const eased = u * u * u * (u * (u * 6 - 15) + 10);
  if (deltaMin === 0 && trans.nextDay) deltaMin = reverse ? -1440 : 1440;
  const displayMinutes = start + deltaMin * eased;
  const maxRevolutions = Number(trans.maxRevolutions ?? (reverse || trans.gentle === true ? 2 : Infinity));
  let visualMinSpan = deltaMin, visualHourSpan = deltaMin / 60;
  const startHour = (start % 720) / 60;
  if (reverse) {
    // Drop only complete turns. Both hands must still land on the requested time.
    const span = period => {
      const tail = -deltaMin % period;
      const turns = Math.max(0, Math.floor(maxRevolutions - tail / period));
      return -Math.min(-deltaMin, turns * period + tail);
    };
    visualMinSpan = span(60);
    visualHourSpan = span(720) / 60;
  } else if (deltaMin > maxRevolutions * 60) {
    const extraRevs = Math.max(1, Math.round(maxRevolutions));
    visualMinSpan = extraRevs * 60 + ((end % 60 - start % 60 + 60) % 60);
    const endHour = (end % 720) / 60;
    visualHourSpan = ((endHour - startHour + 12) % 12) || (extraRevs >= 2 ? 12 : 0);
  }
  const minuteDeg = (start % 60 + visualMinSpan * eased) * 6;
  const hourDeg = (startHour + visualHourSpan * eased) * 30;
  const dayLabel = eased < .5 ? trans.fromDayLabel : trans.dayLabel;
  const dayAlpha = smoothstep(Math.abs(eased - .5) / .25);
  return { gentle, eased, displayMinutes, minuteDeg, hourDeg, fadeIn, enter, exit,
    faceAlpha: enter * exit, dayLabel, dayAlpha };
}

function drawClockWipe(ctx, old, trans, p) {
  const state = computeClockWipeState(trans, p);
  const key = trans.direction === 'ccw' && trans.theme === 'soft_ivory' ? 'morning_ivory' : trans.theme;
  const theme = Object.prototype.hasOwnProperty.call(CLOCK_THEMES, key) ? CLOCK_THEMES[key] : null;
  if (p < state.fadeIn && old) ctx.drawImage(old, 0, 0, CANVAS_W, CANVAS_H);
  ctx.save();
  ctx.globalAlpha *= (old ? state.enter : 1) * state.exit;
  if (theme) {
    const bg = ctx.createRadialGradient(960, 500, 0, 960, 500, 1120);
    bg.addColorStop(0, theme.center);
    bg.addColorStop(1, theme.edge);
    ctx.fillStyle = bg;
  } else {
    ctx.fillStyle = '#11131b';
  }
  ctx.fillRect(0, 0, CANVAS_W, CANVAS_H);
  if (theme?.halo) {
    const halo = ctx.createRadialGradient(960, 500, 0, 960, 500, 440);
    halo.addColorStop(0, theme.halo);
    halo.addColorStop(1, 'transparent');
    ctx.fillStyle = halo;
    ctx.fillRect(0, 0, CANVAS_W, CANVAS_H);
  }
  ctx.restore();
  if (state.faceAlpha === 0 || p >= 1) return;
  const minutes = state.displayMinutes;
  const display = (Math.round(minutes) % 1440 + 1440) % 1440;
  const digits = n => String(n).padStart(2, '0');
  ctx.globalAlpha *= state.faceAlpha;
  drawClockFace(ctx, 960, 500, 92, minutes, true, state.gentle
    ? { ...theme, hourDeg: state.hourDeg, minuteDeg: state.minuteDeg } : undefined);
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  if (state.dayLabel) {
    ctx.save();
    ctx.globalAlpha *= state.dayAlpha;
    ctx.textAlign = 'right';
    ctx.font = `400 24px ${FONT_FAMILY}`;
    ctx.fillStyle = theme?.subtitle ?? '#c6c3bf';
    ctx.fillText(state.dayLabel, 880, 650);
    ctx.restore();
  }
  ctx.fillStyle = theme?.ringColor ?? '#faf8f3';
  ctx.font = '500 42px Consolas, monospace';
  ctx.fillText(`${digits(Math.floor(display / 60))}:${digits(display % 60)}`, 960, 650);
  if (trans.label) {
    ctx.font = `400 27px ${FONT_FAMILY}`;
    ctx.fillStyle = theme?.subtitle ?? '#c6c3bf';
    ctx.fillText(trans.label, 960, 708);
  }
}

function drawClockGlassTag(ctx, tag, text, elapsed, hold) {
  const enter = smoothstep(elapsed / .45);
  const x = 32 - 32 * (1 - enter), y = 28, h = 64;
  ctx.save();
  ctx.globalAlpha *= enter * smoothstep((hold + .5 - elapsed) / .5);
  ctx.font = `600 30px ${FONT_FAMILY}`;
  const w = Math.min(CANVAS_W - 64, Math.ceil(ctx.measureText(text).width) + 100);
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, h / 2);
  ctx.save();
  ctx.clip();
  // Sample a padded patch of the stage so the frosted edge never picks up the capsule itself.
  const sx = ctx.canvas.width / CANVAS_W, sy = ctx.canvas.height / CANVAS_H;
  ctx.filter = `blur(${6 * sy}px)`;
  ctx.drawImage(ctx.canvas, (x - 12) * sx, (y - 12) * sy, (w + 24) * sx, (h + 24) * sy,
    x - 12, y - 12, w + 24, h + 24);
  ctx.filter = 'none';
  const glass = ctx.createLinearGradient(x, y, x, y + h);
  glass.addColorStop(0, 'rgba(49,79,100,.86)');
  glass.addColorStop(.48, 'rgba(20,46,69,.86)');
  glass.addColorStop(1, 'rgba(11,30,50,.92)');
  ctx.fillStyle = glass;
  ctx.fillRect(x, y, w, h);
  ctx.fillStyle = tag.color || tag.themeColor || '#f1a8bf';
  ctx.fillRect(x + 10, y, 6, h);
  ctx.restore();
  ctx.strokeStyle = 'rgba(224,242,255,.38)';
  ctx.lineWidth = 1;
  ctx.stroke();
  drawClockFace(ctx, x + 46, y + h / 2, 16, 610 + elapsed * 2, false);
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'left';
  ctx.fillStyle = '#f7fafc';
  ctx.fillText(text, x + 75, y + h / 2, w - 95);
  ctx.restore();
}

/** 地点时间标签（页游/N 佬式左上角深色玻璃条 + 时钟图标）。 */
function drawPlaceTag(ctx,scene,timing,time){
  const raw=scene?.placeTag;if(!raw)return;
  const tag=typeof raw==='string'?{text:raw}:raw,text=String(tag.text||'').trim();if(!text)return;
  const start=timing.start+(timing.transitionDuration||0)+Number(tag.delay??.35),hold=Number(tag.hold??4.2),e=time-start;
  if(e<0||e>hold+.5)return;
  if(tag.style==='clock_glass')return drawClockGlassTag(ctx,tag,text,e,hold);
  const a=Math.max(0,Math.min(1,e/.35,(hold+.5-e)/.5));
  ctx.save();ctx.globalAlpha=a;ctx.translate(-(1-Math.min(1,e/.35))*24,0);
  ctx.font='600 30px "Microsoft YaHei","Yu Gothic",sans-serif';const w=ctx.measureText(text).width+112,x=26,y=24,h=64;
  ctx.fillStyle='rgba(34,36,46,.74)';ctx.beginPath();ctx.roundRect(x,y,w,h,14);ctx.fill();ctx.strokeStyle='rgba(255,255,255,.16)';ctx.lineWidth=1;ctx.stroke();
  const cx=x+38,cy=y+h/2;ctx.strokeStyle='rgba(255,255,255,.92)';ctx.lineWidth=2.4;ctx.beginPath();ctx.arc(cx,cy,15,0,Math.PI*2);ctx.stroke();
  ctx.beginPath();ctx.moveTo(cx,cy);ctx.lineTo(cx,cy-9);ctx.moveTo(cx,cy);ctx.lineTo(cx+7,cy+4);ctx.stroke();
  ctx.fillStyle='#fff';ctx.textBaseline='middle';ctx.fillText(text,x+70,cy+1);ctx.restore();
}
/** 封面卡（N 佬式开场）：CG 之上底部白带 + 自适应防截断大标题（highlight 词标红）+ 角标。 */
function drawCoverCard(ctx,card,local,lineDur){
  const c=typeof card==='string'?{title:card}:card,title=String(c.title||'');if(!title)return;
  const a=Math.max(0,Math.min(1,local/.35));
  ctx.save();ctx.globalAlpha=a;
  const bandH=Number(c.bandHeight||182),by=1080-bandH;
  ctx.fillStyle='rgba(255,255,255,.97)';ctx.fillRect(0,by,1920,bandH);
  const hl=String(c.highlight||''),parts=hl&&title.includes(hl)?[title.slice(0,title.indexOf(hl)),hl,title.slice(title.indexOf(hl)+hl.length)]:[title,'',''];
  // 自适应字号：超长标题自动收缩以保留左右各 >=64px 安全留白，彻底杜绝左右裁切！
  const maxW=Number(c.maxWidth||1792);
  let fontSize=Number(c.fontSize||104);
  ctx.textBaseline='middle';ctx.textAlign='left';
  let total=0;
  while(fontSize>44){
    ctx.font=`900 ${fontSize}px "Microsoft YaHei","Yu Gothic",sans-serif`;
    total=parts.reduce((s,t)=>s+ctx.measureText(t).width,0);
    if(total<=maxW)break;
    fontSize-=2;
  }
  let x=(1920-total)/2;const y=by+bandH/2+4;
  parts.forEach((t,i)=>{if(!t)return;ctx.fillStyle=i===1?'#e2265c':'#1d1b22';ctx.fillText(t,x,y);x+=ctx.measureText(t).width;});
  if(c.tag){ctx.font='700 30px "Microsoft YaHei",sans-serif';const tw=ctx.measureText(c.tag).width+40;ctx.fillStyle='#e2265c';ctx.beginPath();ctx.roundRect(1920-tw-36,by-58,tw,50,6);ctx.fill();ctx.fillStyle='#fff';ctx.textAlign='center';ctx.fillText(c.tag,1920-tw/2-36,by-32);}
  ctx.restore();
}
/** 观前须知卡：人物（舞台上的立绘）身前举一块白板。 */
function drawDisclaimerCard(ctx,card,local){
  const c=card||{},a=Math.max(0,Math.min(1,local/.3)),rise=(1-Math.min(1,local/.45))*40;
  ctx.save();ctx.globalAlpha=a;ctx.translate(0,rise);
  const x=380,y=590,w=1160,h=450;
  ctx.shadowColor='rgba(60,20,40,.22)';ctx.shadowBlur=26;ctx.shadowOffsetY=6;ctx.fillStyle='#ffffff';ctx.beginPath();ctx.roundRect(x,y,w,h,22);ctx.fill();ctx.shadowBlur=0;ctx.shadowOffsetY=0;
  const red=c.color||'#c0244f';ctx.strokeStyle=red;ctx.lineWidth=5;ctx.stroke();
  ctx.textAlign='center';ctx.textBaseline='middle';
  ctx.font='900 62px "Microsoft YaHei",sans-serif';ctx.fillStyle=red;const title=c.title||'观前须知';ctx.fillText(title,960,y+112);
  const tw=ctx.measureText(title).width;ctx.fillStyle=red+'99';ctx.fillRect(960-tw/2-12,y+150,tw+24,4);
  const body=Array.isArray(c.body)?c.body:[c.body||'本篇包含个人理解与角色 OOC 演绎，','还请各位观看时多加留意与包涵。'];
  ctx.font='800 50px "Microsoft YaHei",sans-serif';
  body.forEach((row,i)=>{const yy=y+230+i*70,hl=c.highlight||'OOC';if(row.includes(hl)){const pre=row.slice(0,row.indexOf(hl)),post=row.slice(row.indexOf(hl)+hl.length),wPre=ctx.measureText(pre).width,wH=ctx.measureText(hl).width,wPost=ctx.measureText(post).width,sx=960-(wPre+wH+wPost)/2;ctx.textAlign='left';ctx.fillStyle='#24212b';ctx.fillText(pre,sx,yy);ctx.fillStyle=red;ctx.fillText(hl,sx+wPre,yy);ctx.fillStyle='#24212b';ctx.fillText(post,sx+wPre+wH,yy);ctx.textAlign='center';}else{ctx.fillStyle='#24212b';ctx.fillText(row,960,yy);}});
  if(c.credits){ctx.font='500 36px "Microsoft YaHei",sans-serif';ctx.fillStyle='#6d6873';ctx.fillText(c.credits,960,y+h-70);}
  ctx.restore();
}
/** 无声旁白卡：画面压暗，中间一段白字，上下细线。 */
function drawNarrationCard(ctx,card,local,lineDur){
  const c=typeof card==='string'?{text:card}:card,rows=String(c.text||'').split('\n');
  const a=Math.max(0,Math.min(1,local/.6,(lineDur-local)/.6));
  ctx.save();ctx.globalAlpha=a;ctx.fillStyle=`rgba(10,12,20,${Number(c.dim??.55)})`;ctx.fillRect(0,0,1920,1080);
  ctx.font='600 50px "Microsoft YaHei","Yu Gothic",sans-serif';ctx.textAlign='center';ctx.textBaseline='middle';
  const lh=78,h=rows.length*lh,y0=540-h/2+lh/2,maxW=Math.max(...rows.map(r=>ctx.measureText(r).width));
  ctx.strokeStyle='rgba(255,255,255,.55)';ctx.lineWidth=1.5;ctx.beginPath();ctx.moveTo(960-maxW/2-40,540-h/2-34);ctx.lineTo(960+maxW/2+40,540-h/2-34);ctx.moveTo(960-maxW/2-40,540+h/2+34);ctx.lineTo(960+maxW/2+40,540+h/2+34);ctx.stroke();
  ctx.shadowColor='rgba(0,0,0,.6)';ctx.shadowBlur=10;ctx.fillStyle='#f4f2f8';
  const shown=Math.floor(Math.max(0,local-.3)*Number(c.cps??14));let budget=c.typewriter===false?Infinity:shown;
  rows.forEach((r,i)=>{const ch=Array.from(r),d=ch.slice(0,Math.max(0,budget)).join('');budget-=ch.length;ctx.fillText(d,960,y0+i*lh);});
  ctx.restore();
}
// Fold every line's offset into scene seconds, including pre-gaps. Never infer a
// freeze anchor from the first rendered frame (exports can begin mid-scene).
function sceneTimedFx(scene,timingData,timing,sceneTime){
  const events=[],overlays=[];
  function collect(fx,offset,scopeEnd){
    if(!fx)return;
    for(const f of effectList(fx)){
      if(f.type==='timestop_in'||f.type==='timestop_frozen'||f.type==='timestop_out')
        events.push({...f,at:offset+finite(f.at,0)});
      else if(isSteinsFx(f.type)||isHeistFx(f.type))
        overlays.push({...f,at:offset+finite(f.at,0),scopeEnd});
    }
  }
  collect(scene.fx,0,timing.end-timing.start);
  for(const item of timingData.items)if(item.scene===timing.scene)
    collect(item.data.fx,item.start-timing.start,item.end-timing.start);
  return {stop:events.length?resolveTimeStop(sceneTime,events):null,overlays};
}

// WebGL can discard the drawing buffer after presentation. Keep the last
// rendered pose in a separate canvas only while a freeze is pending/active.
function savePose(actor){
  const copy=actor.stopFrame??=document.createElement('canvas');
  const {width,height}=actor.canvas;
  if(copy.width!==width||copy.height!==height){copy.width=width;copy.height=height;}
  const pen=copy.getContext('2d');
  pen.globalCompositeOperation='copy';
  pen.drawImage(actor.canvas,0,0);
  actor.stopPose=actor.engine.pose;
}

function drawAtmosphere(ctx,effects,time,local,camera,particleTime){
  for(const fx of effects){
    ctx.save();
    if(fx.type==='rain_v2'){drawRainV2(ctx,time,fx);}
    else if(fx.type==='car_impact'){drawCarImpact(ctx,local-Number(fx.at??0),fx);}
    else if(fx.type==='rain'){
      ctx.strokeStyle='rgba(202,220,249,.35)';ctx.lineWidth=2;ctx.beginPath();for(const [x,y,x2,y2] of rainSegments(time)){ctx.moveTo(x,y);ctx.lineTo(x2,y2);}ctx.stroke();
    }else if(fx.type==='lightning'){
      const alpha=local<.08?.82:local>.15&&local<.22?.65:local>.3&&local<.45?.35*(.45-local)/.15:0;
      ctx.fillStyle=`rgba(241,247,255,${alpha})`;ctx.fillRect(0,0,1920,1080);
    }else if(fx.type==='blackout'||fx.type==='spotlight'){
      if(fx.type==='blackout'&&effects.some(e=>e.type==='spotlight')){ctx.restore();continue;}
      const gradient=fx.type==='spotlight'?ctx.createRadialGradient(Number(fx.x??960),Number(fx.y??430),20,Number(fx.x??960),Number(fx.y??430),Number(fx.radius??370)):null;
      const alpha=Math.max(0.2,Math.min(0.92,Number(fx.alpha??(gradient?0.65:0.60))));
      if(gradient){gradient.addColorStop(0,'rgba(8,10,18,0)');gradient.addColorStop(.62,'rgba(8,10,18,.2)');gradient.addColorStop(1,`rgba(8,10,18,${alpha})`);}
      ctx.fillStyle=gradient||`rgba(8,10,18,${alpha})`;ctx.fillRect(0,0,1920,1080);
    }else if(fx.type==='whiteout'){
      const a=local<.16?.88:Math.max(.12,.88*Math.exp(-(local-.16)*2.2));
      ctx.fillStyle=`rgba(255,255,255,${a})`;ctx.fillRect(0,0,1920,1080);
    }else if(fx.type==='vignette'){
      const g=ctx.createRadialGradient(960,460,180,960,460,1100);g.addColorStop(0,'rgba(4,7,16,0)');g.addColorStop(1,'rgba(4,7,16,0.58)');
      ctx.fillStyle=g;ctx.fillRect(0,0,1920,1080);
    }else if(fx.type==='crimson_impact'){
      const p=crimsonImpactProfile(local);
      if(p.redAlpha>0){
        ctx.fillStyle=`rgba(148, 6, 18, ${p.redAlpha})`;ctx.fillRect(0,0,1920,1080);
        const glow=ctx.createRadialGradient(960,470,30,960,470,1100);glow.addColorStop(0,`rgba(220, 24, 38, ${p.redAlpha*.45})`);glow.addColorStop(1,'rgba(220, 24, 38, 0)');ctx.fillStyle=glow;ctx.fillRect(0,0,1920,1080);
      }
      if(p.blackAlpha>0){ctx.fillStyle=`rgba(16, 2, 4, ${p.blackAlpha})`;ctx.fillRect(0,0,1920,1080);}
      if(p.whiteAlpha>0){ctx.fillStyle=`rgba(255, 255, 255, ${p.whiteAlpha})`;ctx.fillRect(0,0,1920,1080);}
      if(p.slashAlpha>0){
        ctx.beginPath();ctx.moveTo(220,120);ctx.lineTo(1700,940);
        ctx.strokeStyle=`rgba(255,32,48,${p.slashAlpha*.85})`;ctx.lineWidth=26;ctx.shadowColor=ctx.strokeStyle;ctx.shadowBlur=30;ctx.stroke();
        ctx.shadowBlur=0;ctx.strokeStyle=`rgba(255,250,250,${p.slashAlpha})`;ctx.lineWidth=7;ctx.stroke();
      }
      if(p.glitchAlpha>0)crimsonStripes(ctx,local,p.glitchAlpha,6);
      if(p.vignetteAlpha>0){const g=ctx.createRadialGradient(960,460,230,960,460,1100);g.addColorStop(0,'rgba(128, 4, 14, 0)');g.addColorStop(1,`rgba(128, 4, 14, ${p.vignetteAlpha})`);ctx.fillStyle=g;ctx.fillRect(0,0,1920,1080);}
    }else if(fx.type==='crimson_shock'){
      const p=crimsonShockProfile(local);
      if(p.flashAlpha>0){ctx.fillStyle=`rgba(175, 14, 26, ${p.flashAlpha})`;ctx.fillRect(0,0,1920,1080);}
      if(p.glitchAlpha>0)crimsonStripes(ctx,local,p.glitchAlpha,3);
      if(p.vignetteAlpha>0){const g=ctx.createRadialGradient(960,460,250,960,460,1100);g.addColorStop(0,'rgba(135, 8, 22, 0)');g.addColorStop(1,`rgba(135, 8, 22, ${p.vignetteAlpha})`);ctx.fillStyle=g;ctx.fillRect(0,0,1920,1080);}
    }else if(fx.type==='warm_lamp'||fx.type==='flashback'){
      const g=ctx.createRadialGradient(960,460,80,960,510,1100);
      if(fx.type==='warm_lamp'){g.addColorStop(0,'rgba(255,181,74,.24)');g.addColorStop(.55,'rgba(185,111,47,.08)');g.addColorStop(1,'rgba(16,10,22,.7)');}
      else{g.addColorStop(0,'rgba(226,211,179,.12)');g.addColorStop(.65,'rgba(74,63,67,.1)');g.addColorStop(1,'rgba(24,24,36,.65)');}
      ctx.fillStyle=g;ctx.fillRect(0,0,1920,1080);
    }else if(fx.type==='heart_magic'){
      // 女仆萌萌魔法专属：粉彩柔光光晕 + 脉冲爱心波纹 + 漂浮发光爱心粒子 + 四角星闪
      const t=particleTime??Math.max(0,local);
      const env=Math.min(1,t/0.45)*Number(fx.strength??1.0);
      const cx=Number(fx.x??960),cy=Number(fx.y??470);
      // 1) 粉桃色柔和魔法暖光晕（边缘柔亮，不遮字幕区）
      const bgGlow=ctx.createRadialGradient(cx,cy,40,cx,cy,760);
      bgGlow.addColorStop(0,`rgba(255,182,216,${0.26*env})`);
      bgGlow.addColorStop(0.55,`rgba(255,212,232,${0.12*env})`);
      bgGlow.addColorStop(1,'rgba(255,182,216,0)');
      ctx.fillStyle=bgGlow;ctx.fillRect(0,0,1920,900);
      // 2) 中心脉冲柔和爱心光圈（每 1.8s 绽放一次）
      const drawHeartPath=(hx,hy,hs,rot)=>{
        ctx.save();ctx.translate(hx,hy);ctx.rotate(rot);
        ctx.beginPath();
        ctx.moveTo(0,hs*0.32);
        ctx.bezierCurveTo(-hs*0.06,-hs*0.18,-hs*0.72,-hs*0.24,-hs*0.72,hs*0.20);
        ctx.bezierCurveTo(-hs*0.72,hs*0.58,-hs*0.22,hs*0.82,0,hs*1.04);
        ctx.bezierCurveTo(hs*0.22,hs*0.82,hs*0.72,hs*0.58,hs*0.72,hs*0.20);
        ctx.bezierCurveTo(hs*0.72,-hs*0.24,hs*0.06,-hs*0.18,0,hs*0.32);
        ctx.closePath();
      };
      for(let ring=0;ring<2;ring++){
        const ph=((t+ring*0.9)%1.8)/1.8;
        const rAlpha=(1-ph)*(1-ph)*0.48*env;
        if(rAlpha>0.01){
          const rs=90+ph*340;
          drawHeartPath(cx,cy-rs*0.45,rs,0);
          ctx.strokeStyle=`rgba(255,148,198,${rAlpha})`;
          ctx.lineWidth=4.5*(1-ph*0.5);
          ctx.shadowColor='rgba(255,120,185,.65)';ctx.shadowBlur=18;
          ctx.stroke();ctx.restore();
        }
      }
      // 3) 22 颗确定性物理漂浮粉彩爱心（粉红/樱粉/薰衣草/暖金，避开底部字幕带）
      const palette=['#ff6ea8','#ff92c2','#ffb7d5','#d8a2ff','#ffd87a'];
      const count=Number(fx.count??22);
      for(let i=0;i<count;i++){
        const s1=Math.sin(i*12.9898+78.233)*43758.5453;const r1=s1-Math.floor(s1);
        const s2=Math.sin(i*93.989+19.19)*24634.6345;const r2=s2-Math.floor(s2);
        const s3=Math.sin(i*41.13+7.77)*18273.123;const r3=s3-Math.floor(s3);
        const speed=0.22+r2*0.26;
        const life=(t*speed+r1)%1.0;
        const fade=Math.sin(life*Math.PI);
        const px=160+r1*1600+Math.sin(time*1.8+i*1.7)*(32+r3*28);
        const py=820-life*720;
        const sz=(18+r3*26)*(0.75+0.35*Math.sin(time*3.2+i));
        const rot=Math.sin(time*2.0+i*1.3)*0.28;
        const alpha=fade*0.86*env;
        if(alpha<=0.02)continue;
        drawHeartPath(px,py,sz,rot);
        ctx.fillStyle=palette[i%palette.length];
        ctx.globalAlpha=alpha;
        ctx.shadowColor=palette[i%palette.length];ctx.shadowBlur=16;
        ctx.fill();
        // 高光小白点增添通透动漫质感
        ctx.shadowBlur=0;ctx.fillStyle='rgba(255,255,255,.72)';
        ctx.beginPath();ctx.ellipse(-sz*0.26,sz*0.18,sz*0.15,sz*0.09,-0.55,0,Math.PI*2);ctx.fill();
        ctx.restore();
      }
      // 4) 18 颗四芒星闪烁微粒（✦）
      for(let k=0;k<18;k++){
        const a1=Math.sin(k*51.7+3.1)*12345.67;const u1=a1-Math.floor(a1);
        const a2=Math.sin(k*29.3+11.9)*54321.12;const u2=a2-Math.floor(a2);
        const tw=0.5+0.5*Math.sin(time*(3.6+u1*3.0)+k*2.1);
        const sa=tw*tw*0.92*env;
        if(sa<0.05)continue;
        const sx=180+u1*1560,sy=100+u2*680,sr=8+u2*14*(0.6+0.5*tw);
        ctx.save();ctx.translate(sx,sy);ctx.globalAlpha=sa;
        ctx.fillStyle=k%3===0?'#fff3b0':'#ffffff';
        ctx.shadowColor='#ff9ad0';ctx.shadowBlur=14;
        ctx.beginPath();
        ctx.moveTo(0,-sr);ctx.quadraticCurveTo(0,0,sr,0);ctx.quadraticCurveTo(0,0,0,sr);
        ctx.quadraticCurveTo(0,0,-sr,0);ctx.quadraticCurveTo(0,0,0,-sr);ctx.closePath();ctx.fill();
        ctx.restore();
      }
    }else if(fx.type==='blush_sparkle'){
      // 害羞心动/温柔高光氛围：暖樱柔光虚化圆斑 + 细腻星点微光
      const env=Math.min(1,(particleTime??Math.max(0,local))/0.5)*Number(fx.strength??0.85);
      const g=ctx.createRadialGradient(960,460,120,960,480,980);
      g.addColorStop(0,`rgba(255,216,228,${0.14*env})`);
      g.addColorStop(0.7,`rgba(255,192,208,${0.08*env})`);
      g.addColorStop(1,'rgba(255,192,208,0)');
      ctx.fillStyle=g;ctx.fillRect(0,0,1920,920);
      for(let k=0;k<14;k++){
        const s1=Math.sin(k*73.1+4.2)*31415.9;const u1=s1-Math.floor(s1);
        const s2=Math.sin(k*37.7+9.8)*27182.8;const u2=s2-Math.floor(s2);
        const life=(time*(0.08+u2*0.07)+u1)%1.0;
        const al=Math.sin(life*Math.PI)*0.45*env;
        if(al<0.02)continue;
        const bx=120+u1*1680+Math.sin(time*0.9+k)*24;
        const by=780-life*660;
        const br=12+u2*28;
        ctx.save();ctx.globalAlpha=al;
        const bg=ctx.createRadialGradient(bx,by,2,bx,by,br);
        bg.addColorStop(0,'rgba(255,250,242,.95)');
        bg.addColorStop(0.5,k%2===0?'rgba(255,186,214,.55)':'rgba(255,224,168,.55)');
        bg.addColorStop(1,'rgba(255,210,225,0)');
        ctx.fillStyle=bg;ctx.beginPath();ctx.arc(bx,by,br,0,Math.PI*2);ctx.fill();
        ctx.restore();
      }
    }else if(fx.type==='comic_shock'){
      // 喜剧震惊/反差吐嘈：外框轻盈动漫集中线（0.75s 柔和淡出，绝不挡脸）
      const t=Math.max(0,local);
      if(t<0.85){
        const al=Math.max(0,1-t/0.85)*0.42;
        ctx.save();ctx.strokeStyle=`rgba(255,255,255,${al})`;ctx.lineWidth=3.5;
        for(let i=0;i<28;i++){
          const ang=(i/28)*Math.PI*2+0.07;
          const rIn=620+((i*37)%110),rOut=1150;
          ctx.beginPath();ctx.moveTo(960+Math.cos(ang)*rIn,480+Math.sin(ang)*rIn*0.65);
          ctx.lineTo(960+Math.cos(ang)*rOut,480+Math.sin(ang)*rOut*0.65);ctx.stroke();
        }
        ctx.restore();
      }
    }else drawParticles(ctx,fx,particleTime??time,camera);
    ctx.restore();
  }
}

export class Stage {
  constructor(canvas,catalog,{manual=false,onWarning=()=>{}}={}) {
    this.canvas=canvas;this.ctx=canvas.getContext('2d',{alpha:false});this.catalog=catalog;this.actors=new Map();this.manual=manual;this.onWarning=onWarning;
    this.sources=document.createElement('div');this.sources.className='actor-sources';this.sources.style.cssText='position:fixed;left:-20000px;top:0;pointer-events:none;';document.body.append(this.sources);
    this.lastTime=0;
    this.lastScene=null;this.previousFrame=null;
    this.shotStageCanvas=null;this.shotDissolveCanvas=null;this.shotDissolveState=null;this.lastShotSegmentKey=null;
    this.phoneImages=new WeakMap();
    this.performance=new PerformanceLink();
  }
  dispose(){for(const a of this.actors.values())a.engine?.dispose();this.sources.remove();}
  async actor(cast) {
    const outfit=this.catalog.outfits.find(o=>o.id===cast.outfit&&o.available);
    const key=cast.character;
    let a=this.actors.get(key);
    if(a&&a.outfit===cast.outfit)return a;
    if(a?.engine&&outfit) {
      try{await a.engine.load(outfit);a.outfit=cast.outfit;a.lastOverrides='';return a;}
      catch(error){this.onWarning(error.message);}
    }
    if(a){a.engine?.dispose();a.canvas.remove();}
    // Full-scene overscan preserves wide gestures outside the former portrait box.
    const canvas=document.createElement('canvas');canvas.style.cssText='width:1920px;height:1620px;';this.sources.append(canvas);
    a={outfit:cast.outfit,canvas,engine:null,error:null,lastTime:null};this.actors.set(key,a);
    try {
      if(!outfit)throw new Error('衣装未在本地下载：'+cast.outfit);
      if(!window.spine)throw new Error('Spine runtime 尚未载入');
      a.engine=new StandEngine(canvas,window.spine,'knees',1);
      a.engine.referenceAspect=700/1080;
      a.engine.referenceHeight=1080;
      // 新增景别 face（取景高度 0.36）：按目标景别由 Spine 重新渲染，不走画布整体缩放
      const baseAim=a.engine.aim.bind(a.engine);
      a.engine.aim=function(pose,aspect){
        if(this.framing==='face'){
          const {bounds}=pose;
          const camera=this.renderer.camera;
          const overscanScale=this.referenceHeight?this.canvas.clientHeight/this.referenceHeight:1;
          const viewHeight=bounds.height*SHOT_FACE_FRAMING_HEIGHT;
          const top=bounds.y+bounds.height*(1+0.03);
          camera.position.x=bounds.x+bounds.width/2;
          camera.position.y=top-viewHeight/2;
          camera.setViewport(viewHeight*overscanScale*aspect,viewHeight*overscanScale);
          return;
        }
        return baseAim(pose,aspect);
      };
      a.engine.setPaused(true);
      await a.engine.load(outfit);
    } catch(error) {
      a.error=error.message;this.onWarning(error.message);
      a.engine?.dispose();a.engine=null;
      if(outfit?.thumbnail)try{a.fallback=await image(outfit.thumbnail);}catch{}
    }
    return a;
  }
  async preload(project) {
    for(const scene of project.scenes) {
      await this.preloadSceneAssets(scene);
      if(singleActorScene(project,scene))continue; // Create Spine contexts only as speakers appear.
      for(const cast of scene.cast||[])if(cast.type!=='silhouette'&&cast.silhouette!==true&&!cast.spriteUrl&&!this.catalog.silhouettes?.[cast.character])await this.actor(cast);
    }
  }
  async ensurePhoneImages(phone,fallbackBg=null){
    if(!phone||typeof phone!=='object')return {avatars:{},background:fallbackBg};
    let images=this.phoneImages.get(phone);
    if(!images){
      images=await preloadChain(phone,image);
      this.phoneImages.set(phone,images);
    }
    return (!images.background&&fallbackBg)?{...images,background:fallbackBg}:images;
  }
  async preloadSceneAssets(scene){
    // 出场角色和说话人的头像一起预载；直接跳帧也共用图片缓存。
    const speakers=[...(scene.cast||[]).map(c=>c.character),...(scene.lines||[]).map(l=>l.speaker)];
    const urls=[scene.background,scene.cg,scene.edRoll?.url,scene.edRoll?.illustration,
      ...bgMotionUrls(scene), ...(scene.lines||[]).flatMap(bgMotionUrls),
      ...(scene.cast||[]).map(c=>c?.spriteUrl),
      ...(scene.edSequence?.items||[]).map(it=>it?.url),
      ...(scene.itemEvents||[]).filter(it=>it.mode!=='cinematic_cg').map(it=>it.url),
      ...(scene.lines||[]).flatMap(l=>[l.background,l.afterBackground,l.cg,l.itemPopup?.url,l.prop,l.prop?.afterBackground,l.noticeCard?.url,l.card?.url,l.speakerAvatarUrl,...(l.activeCast||[]).map(c=>c?.spriteUrl)]),
      ...speakers.flatMap(id=>[this.catalog.characters.find(c=>c.id===id)?.avatar,this.catalog.silhouettes?.[id]?.url])];
    await Promise.all([...new Set(urls.map(value=>typeof value==='string'?value:value?.url).filter(Boolean))].map(async url=>{
      try{await image(url);}catch(error){this.onWarning(error.message);}
    }));
    const phones=[scene.phone,...(scene.lines||[]).map(l=>l.phone)].filter(p=>p&&typeof p==='object');
    if(phones.length)await Promise.all([...new Set(phones)].map(p=>this.ensurePhoneImages(p)));
  }
  async draw(project,time,{width=1920,height=1080,sceneIndex=null,lineIndex=null,stillText=false,speaking=false}={}) {
    const timingData=timeline(project),current=sceneIndex===null?locate(project,time,timingData):timingData.items.find(e=>e.scene===sceneIndex&&e.line===(lineIndex??0));
    const scene=project.scenes[current.scene];if(!scene)return;
    if(this.lastScene!==current.scene)await this.preloadSceneAssets(scene);
    const timing=timingData.scenes[current.scene];
    const isNarcissuu=isNarcissuuTheme(project),narcCfg=isNarcissuu?resolveNarcissuuConfig(project):null;
    const narcTrans=isNarcissuu?normalizeNarcissuuTransition(scene,project):null;
    const line=current.data||{},rawLocal=time-current.start,local=Math.max(0,rawLocal),isMonologue=isNarcissuu?isNarcissuuMonologue(line,narcCfg):Boolean(line.monologue||line.voiceReverb);
    this.frameState={phone:line.phone===undefined?scene.phone:line.phone};
    const requireImage=async(url,field)=>{
      try{
        if(typeof url!=='string'||!url.trim())throw new Error('空图片路径');
        return await image(url);
      }catch(error){
        this.previousFrame=null;
        this.ctx.clearRect(0,0,this.canvas.width,this.canvas.height);
        if(field==='background'||field==='afterBackground'){
          this.canvas.width=width;this.canvas.height=height;
          this.ctx.fillStyle='#000';this.ctx.fillRect(0,0,width,height);
          console.error('STAGE_BG_MISSING '+String(url||line.backgroundName||scene.backgroundName||'<empty>'));
        }
        this.renderError=new Error('场 '+scene.id+' 句 '+line.id+' '+field+': '+error.message);
        throw this.renderError;
      }
    };
    if(scene.edSequence&&Array.isArray(scene.edSequence.items)){
      await this.drawEdSequence(project,scene,timingData,timing,time,width,height,requireImage);
      this.lastTime=time;
      return current;
    }
    const bg=await requireImage(line.background===undefined?scene.background:line.background,'background');
    const motion=resolveBgMotion(scene,line);
    const sceneTime=Math.max(0,time-timing.start);
    const {stop,overlays}=sceneTimedFx(scene,timingData,timing,sceneTime);
    if(stop)this.frameState.timeStop=stop;
    const motionTime=stop?.particleTime??sceneTime;
    const lockEntry=stop?.frozen?locate(project,timing.start+stop.lockedSince,timingData):null;
    const panorama=motion?.windowBgUrl?await requireImage(motion.windowBgUrl,'windowBgUrl'):bg;
    const frame=motion?.frameOverlayUrl?await requireImage(motion.frameOverlayUrl,'frameOverlayUrl'):null;
    const afterUrl=line.afterBackground!==undefined?line.afterBackground:line.prop?.afterBackground;
    const after=afterUrl===undefined?null:await requireImage(afterUrl,'afterBackground');
    const cg=cgOf(scene,line);
    const cgImage=cg?await requireImage(cg.url,'cg'):null;
    const sceneChanged=this.lastScene!==null&&this.lastScene!==current.scene;
    const sequentialSceneChange=sceneChanged&&this.lastScene===current.scene-1&&this.lastTime!==null&&Math.abs(time-this.lastTime)<=1.0;
    if(sequentialSceneChange&&this.canvas.width){this.previousFrame=document.createElement('canvas');this.previousFrame.width=this.canvas.width;this.previousFrame.height=this.canvas.height;this.previousFrame.getContext('2d').drawImage(this.canvas,0,0);}
    else if(sceneChanged){this.previousFrame=null;}
    if(sceneChanged){this.shotDissolveState=null;this.lastShotSegmentKey=null;}
    this.lastScene=current.scene;
    if(this.canvas.width!==width||this.canvas.height!==height){this.canvas.width=width;this.canvas.height=height;}
    const ctx=this.ctx;ctx.save();ctx.scale(width/1920,height/1080);
    ctx.fillStyle='#252a42';ctx.fillRect(0,0,1920,1080);
    const shotSeg=resolveShotSegment(scene,timingData,current,timing);
    const rawEffects=effectList(project.bgFilter,scene.bgFilter,line.bgFilter,scene.fx,line.fx);
    const effects=isNarcissuu?filterNarcissuuEffects(project,scene,line,rawEffects):rawEffects;
    ctx.save();
    if(stop?.type==='timestop_in'&&!stop.holdingPerformance&&stop.elapsed<.08){
      const d=12*Math.exp(-14*stop.elapsed);
      ctx.translate(d*Math.sin(143*stop.elapsed),d*Math.cos(143*stop.elapsed));
    }
    if(effects.some(f=>f.type==='crimson_impact')){
      const decay=Math.exp(-local*2.4),dx=Math.sin(local*68)*26*decay,dy=Math.cos(local*53)*18*decay,rot=Math.sin(local*41)*.014*Math.exp(-local*2.8);
      ctx.translate(dx,dy);ctx.translate(960,540);ctx.rotate(rot);ctx.translate(-960,-540);
    }else if(effects.some(f=>f.type==='crimson_shock')){
      const decay=Math.exp(-local*3.2),dx=Math.sin(local*58)*14*decay,dy=Math.cos(local*47)*10*decay;ctx.translate(dx,dy);
    }else if(effects.some(f=>f.type==='car_impact')){const f=effects.find(f=>f.type==='car_impact'),t=local-Number(f.at??0);if(t>=0){const d=Math.exp(-t*3.2)*30;ctx.translate(Math.sin(t*71)*d,Math.cos(t*57)*d*.7);ctx.translate(960,540);ctx.scale(1+.04*Math.exp(-t*4),1+.04*Math.exp(-t*4));ctx.translate(-960,-540);}
    }else if(effects.some(f=>f.type==='shake')){const amount=Math.exp(-local*3)*8;ctx.translate(Math.sin(local*45)*amount,Math.sin(local*51)*amount*.6);}
    if(effects.some(f=>f.type==='flashback'))ctx.filter='saturate(.45) sepia(.2)';
    const steinsHold=overlays.find(f=>f.holdPerformance===true&&sceneTime>=f.at-1e-12&&sceneTime<f.at+finite(f.dur,f.type==='time_leap'?2.8:2.4)-1e-12);
    const cameraTime=stop?.holdingPerformance?time-stop.elapsed:(steinsHold?time-(sceneTime-steinsHold.at):time);
    const shotCam=shotSeg?resolveShotCamera(shotSeg,cameraTime,local,isNarcissuu,project,scene,line):null;
    const camera=shotCam||(isNarcissuu?resolveNarcissuuCamera(project,scene,line,local):resolveCamera(scene,line,cameraTime,local,timing));
    const npc=this.catalog.silhouettes?.[line.speaker];
    const strictLipSync=project.performancePlugin?.strictLipSync===true;
    const entranceStart=timing.start+timing.backgroundPause,inPreGap=time<current.start,inBlank=time<entranceStart||(line.hideCast??scene.hideCast)||(cgImage&&cg.hideCast!==false);
    const single=singleActorScene(project,scene);
    const baseTargetCast=single?(inBlank?[]:singleActorCast(scene,line)):stageCast(scene,line,current.line,npc);
    const prePhone=isNarcissuu?resolvePhoneState(scene,timingData,current,timing,time):null;
    const prePhoneLayout=isNarcissuu&&prePhone?resolveNarcissuuPhoneLayout(project,prePhone.phone,!inBlank&&baseTargetCast.length>0):null;
    const targetCast=single?baseTargetCast:shotSeg
      ?resolveShotCast(shotSeg,project,scene,line,baseTargetCast,this.catalog,isNarcissuu,narcCfg,prePhoneLayout)
      :(isNarcissuu?resolveNarcissuuCast(project,scene,line,current.line,time,timing,baseTargetCast,this.catalog,prePhoneLayout):baseTargetCast);
    const cast=inBlank?[]:targetCast;
    const autoSlide=resolveAutoCastSlide(project,scene,current,local,cast,this.catalog,single,inBlank,Boolean(cgImage));
    const renderCast=autoSlide?.exiting?.length?[...autoSlide.exiting,...cast]:cast;
    const silentReactionEnabled=isNarcissuu ? project.performancePlugin?.silentLineReaction!==false
      : project.performancePlugin?.silentLineReaction===true;
    // PerformanceLink recognizes ellipsis reactions. Normalize the performance
    // input only; never rewrite dialogue, subtitles or motion-plan entries.
    const silent=project.dialogueStyle?.box==='enza'&&silentReactionEnabled&&
      (line.silentLine===true||isSilentEllipsisText(line.translation)||isSilentEllipsisText(line.text));
    const actingLine=silent?{...line,translation:'……',envelope:[]}:line;
    if(silent)speaking=false;
    const v2=project.stage?.itemLayoutVersion===2 || scene.itemEvents?.length>0 || !!line.itemPopup?.mode;
    const hasItemWindow=v2 || scene.lines.some(l=>l.itemPopup?.mode);
    const pending=hasItemWindow ? resolveItemPlan(project,scene,timingData,time,cast,camera,{ctx,catalog:this.catalog}) : null;
    const itemImage=pending&&!pending.cgOnly ? await requireImage(pending.url,'itemEvents') : null;
    const itemPlan=itemImage ? sizeItemPlan(pending,itemImage,camera) : pending;
    if(itemPlan) this.frameState.itemPlan=itemPlan;
    const camPivotY=camera.pivotY??480;
    const applyCamera=()=>{ctx.translate(960+camera.panX,camPivotY+camera.panY);ctx.scale(camera.zoom,camera.zoom);ctx.translate(-960,-camPivotY);};
    ctx.save();applyCamera();
    if(stop?.freezeMix)ctx.filter=timeStopFilter(ctx.filter,stop,'background');
    const bgBlurPx=isNarcissuu?Math.max(0,Number(line.bgBlurPx??scene.bgBlurPx??narcCfg.defaultBgBlurPx??0)):0;
    const narcBgZoom=isNarcissuu?narcCfg.stage.bgZoom:1;
    const effBgZoom=narcBgZoom*(shotCam?shotCam.bgZoomMult:1);
    const bgPanX=shotCam?shotCam.bgPanX:0;
    if(bgPanX)ctx.translate(bgPanX,0);
    const sway=motion?.type==='train_window'?trainSway(motion,motionTime):0;
    {
      const pad=bgBlurPx>0?Math.ceil(bgBlurPx*2):0;
      if(bgBlurPx>0){ctx.save();ctx.filter=timeStopFilter(`blur(${bgBlurPx}px)`,stop,'background');}
      if(motion?.type==='train_window'||motion?.type==='scroll_x'){
        drawPanorama(ctx,panorama,motion,motionTime,effBgZoom,pad,bgPanX,this.panoramaCache ??= {});
      }else cover(ctx,bg,-pad,-pad,1920+pad*2,1080+pad*2,effBgZoom);
      if(bgBlurPx>0)ctx.restore();
      if(motion?.type==='train_window')drawTrainFrame(ctx,motion,frame,motionTime,sway,effBgZoom);
      if(motion?.type==='water_shimmer'){
        const rect=coverRect(bg.width,bg.height,-pad,-pad,1920+pad*2,1080+pad*2,effBgZoom);
        drawWater(ctx,bg,rect,motion,motionTime);
      }
      if(motion?.type==='ambient_drift')drawAmbient(ctx,motion.style,motionTime);
    }
    if(after){
      const p=line.prop||{},start=Math.max(0,Number(p.start??.15)),lineDur=Math.max(1.2,Number(line.duration||4)),duration=Number(p.duration??2.8);
      const activeDur=p.persist===true?lineDur-start:Math.min(Math.max(.8,duration),Math.max(.8,lineDur-start-.12));
      const fadeOut=Math.max(.05,Number(p.fadeOut??.35)),swapStart=start+activeDur-fadeOut;
      if(local>=swapStart){
        const blend=Math.max(0,Math.min(1,(local-swapStart)/Math.max(.2,fadeOut)));
        ctx.save();ctx.globalAlpha*=blend;cover(ctx,after);ctx.restore();
      }
    }
    ctx.restore();
    if(itemPlan?.mode==='focus'){
      // Snapshot the already composed background, including panorama/afterBackground.
      ctx.save();ctx.setTransform(width/1920,0,0,height/1080,0,0);
      drawItemBackdrop(ctx,itemPlan,this.canvas);
      ctx.restore();
      itemPlan.backdropDrawn=true;
    }
    const cgLoaded=Boolean(cgImage);
    // The time stop still drives the scene clock and cast behind the illustration.
    const keepCgColor=cgLoaded&&project.stage?.preserveCgColor===true;
    if(cgImage){
      const span=this.frameState.cg=cgSpan(project,timingData.items,current,time,isNarcissuu);
      const {first,elapsed,progress,x,y,zoom,alpha}=span;
      const cgFx=first.fx?.length?await loadCinemaFx():null;
      ctx.save();ctx.globalAlpha=alpha;
      if(keepCgColor)ctx.filter='none';
      else if(stop?.freezeMix)ctx.filter=timeStopFilter(ctx.filter,stop,'background');
      // Optional CG-to-CG dissolve: hold the preceding still underneath while this one fades in.
      if(first.xfadeFrom?.url&&alpha<1&&elapsed<(Number(first.fadeIn)||0)){
        const under=await requireImage(first.xfadeFrom.url,'cg.xfadeFrom');
        ctx.globalAlpha=1;cover(ctx,under,0,0,1920,1080,Number(first.xfadeFrom.zoom)||1);ctx.globalAlpha=alpha;
      }
      if(cgFx)cgFx.drawCinemaCg(ctx,cgImage,first,cover,elapsed,progress,x,y,zoom,stop?.particleTime);
      else cover(ctx,cgImage,x,y,1920,1080,zoom);
      ctx.restore();
    }
    if(shotSeg?.shot?.type==='insert'&&!cgLoaded&&!itemPlan){
      // insert 镜头显示道具卡时压暗背景，突出前景道具
      ctx.save();ctx.filter='none';ctx.fillStyle='rgba(8, 12, 24, 0.48)';ctx.fillRect(0,0,1920,1080);ctx.restore();
    }
    if(!keepCgColor)drawStopWatermark(ctx,stop);
    const active=new Set(renderCast.map(c=>c.character));
    if(!single&&(shotSeg||scene?.lines?.some(l=>isLineShot(l?.shot)))){
      // 同场切镜时保留本场角色 Spine 实例，避免反复 dispose/重建造成闪烁或上下文耗尽
      for(const m of (scene.cast||[]))if(m?.character)active.add(m.character);
      for(const l of (scene.lines||[])){
        if(Array.isArray(l?.shot?.subjects))for(const s of l.shot.subjects){const sid=shotSubjectId(s);if(sid)active.add(sid);}
        if(l?.shot?.fg)active.add(l.shot.fg);
      }
    }
    for(const [key,a] of this.actors)if(!active.has(key)){a.engine?.dispose();a.canvas.remove();this.actors.delete(key);}
    if(inBlank)for(const original of targetCast)if(!isTimeFrozenActor(stop,original.character)&&original.type!=='silhouette'&&original.silhouette!==true&&!this.catalog.silhouettes?.[original.character]){const cue=resolveActorCue(original,line,local),member={...original,framing:cue.framing||original.framing,outfit:cue.outfit??original.outfit},actor=await this.actor(member);if(actor.engine?.pose){
      if(project.dialogueStyle?.theme==='gal_pill'&&member.character===line.speaker){actor.engine.framing=member.framing||'knees';const actorPresets=project.performancePlugin?.actingPresets?await this.performance.loadPresets(member.character,project.performancePlugin.actingPresets):null;this.performance.apply(actor.engine,actingLine,local,{speaker:true,enabled:project.performancePlugin?.enabled!==false,intensity:project.performancePlugin?.intensity??.65,strictLipSync,inPreGap,rawLocal,forcedSpeaking:strictLipSync&&inPreGap?false:speaking,timelineTime:time,sceneId:scene.id,sceneEntries:timingData.items.filter(e=>e.scene===current.scene),actorId:member.character,microEnabled:project.performancePlugin?.microActing===true,motionPolicy:project.performancePlugin?.bodyPolicy,mirror:!!member.flip,silentLineReaction:silentReactionEnabled,listenerPersist:project.performancePlugin?.listenerPersist===true,actingPresets:actorPresets});actor.engine.draw(actor.engine.pose,0);}
      else if(actor.lastTime===null)actor.engine.draw(actor.engine.pose,0);
    }}
    ctx.save();applyCamera();
    const transActorAlpha=isNarcissuu&&timing.transitionDuration>0&&time>=timing.start&&time<timing.start+timing.transitionDuration?resolveActorFadeAlpha(narcTrans,time-timing.start):1;
    const actorAlpha=(timing.actorFade&&time<entranceStart+timing.actorFade?Math.max(0,(time-entranceStart)/timing.actorFade):1)*transActorAlpha;
    const drawMember=async(original,dim=false)=>{
      const frozen=isTimeFrozenActor(stop,original.character);
      const exempt=stop?.active&&stop.exemptSet.has(original.character);
      const keepLock=frozen&&!exempt;
      const cueTime=keepLock?Math.max(0,timing.start+stop.lockedSince-lockEntry.start):local;
      const cue=resolveActorCue(original,keepLock?lockEntry.data:line,cueTime,{silhouetteBeatMotion:isNarcissuu?narcCfg.stage.silhouetteBeatMotion:project.stage?.silhouetteStill!==true}),member={...original,framing:cue.framing||original.framing,outfit:cue.outfit??original.outfit};
      if(original._exiting){cue.dx+=Number(original._slideDx||0);cue.dy+=Number(original._slideDy||0);cue.alpha*=Number(original._slideAlpha??1);}
      else if(autoSlide?.motionByChar?.has(original.character)){const sm=autoSlide.motionByChar.get(original.character);cue.dx+=sm.dx;cue.dy+=sm.dy;cue.alpha*=sm.alpha;}
      if(cue.alpha<=0||actorAlpha<=0)return;
      if(single)cue.dx=0; // Keep legacy fromX/toX and entrance cues out of the other slot.
      if(isNarcissuu||exempt)dim=false;
      ctx.save();ctx.globalAlpha*=actorAlpha*cue.alpha;
      if(exempt)ctx.filter='none';
      // Do not skip performance.apply or engine.draw while the actor is invisible.
      if(itemPlan?.mode==='focus')ctx.globalAlpha*=itemPlan.castAlpha;
      if(itemPlan?.mode==='split'){
        const {lead,mix,castX,target}=itemPlan;
        if(member.character!==lead)ctx.globalAlpha*=1-mix;
        else{
          const x=member.x??.5;
          member.x=x+(castX-x)*mix;
          cue.dx*=1-mix;
          const k=1+mix*(target.scale/camera.zoom-1);
          ctx.translate(member.x*1920,1080);ctx.scale(k,k);ctx.translate(-member.x*1920,-1080);
        }
      }
      if(sway&&!frozen)ctx.translate(0,sway);
      const ax=Number(member.x??.5)*1920,rawAy=Number(member.y??0)*1080+1080*Number(member.scale||1)*.9,ay=cue.rot?Math.min(1180,rawAy):rawAy;
      ctx.translate(ax+cue.dx,ay+cue.dy);if(cue.rot)ctx.rotate(cue.rot);ctx.scale(cue.scaleMult,cue.scaleMult);ctx.translate(-ax,-ay);
      if(dim&&!member._otsFg)ctx.filter='brightness(0.56) saturate(0.85)';
      if(member.spriteUrl){
        // 自定义全彩透明 PNG 立绘（如玩偶化制作人）：保留原色、随暗化与音包微跳，不走纯黑剪影滤镜
        const sprite=await image(member.spriteUrl);
        if(sprite){
          const r=actorRect(member,sprite.width,sprite.height);
          const isSpk=member.character===line.speaker;
          const env=!frozen&&!silent&&isSpk&&!inPreGap&&!member._otsFg?(line.audio?Number(line.envelope?.[Math.floor(local/0.04)]||0):(speaking?0.32:0)):0;
          ctx.save();
          if(member._otsFg)ctx.filter=SHOT_OTS_FILTER;
          if(frozen)ctx.filter=timeStopFilter(ctx.filter,stop,'actor');
          if(!member.staticSprite && env>0.06){
            const sx=1+Math.min(0.024,env*0.035),sy=1-Math.min(0.020,env*0.028),hop=-Math.min(10,env*14);
            const bx=r.x+r.w/2,by=r.y+r.h;
            ctx.translate(bx,by+hop);ctx.scale(sx,sy);ctx.translate(-bx,-by);
          }
          guardSplitActor(ctx,itemPlan,member,sprite,r);
          if(member.flip){ctx.translate(r.x+r.w,r.y);ctx.scale(-1,1);ctx.drawImage(sprite,0,0,r.w,r.h);}
          else{ctx.drawImage(sprite,r.x,r.y,r.w,r.h);}
          ctx.restore();
        }
        ctx.restore();return;
      }
      const silhouette=this.catalog.silhouettes?.[member.character];
      const wantsSilhouette=member.type==='silhouette'||member.silhouette===true||Boolean(silhouette);
      if(wantsSilhouette){
        if(silhouette){
          const sprite=await image(silhouette.url);
          let r=actorRect(member,sprite.width,sprite.height);
          if(member._otsFg){
            // ots 前景剪影严格按 1.35×、blur(6px)、亮度 0.35、底部超出画面绘制
          }else if(member._fromShot){
            const z={waist:1.15,chest:1.32,face:1.75}[member.framing]||1;
            if(z>1){
              const cx=r.x+r.w/2,w=r.w*z,h=r.h*z;
              const topMargin=(isNarcissuu?narcCfg.stage.headTopMarginPct:0.04)*CANVAS_H;
              r={x:cx-w/2,y:topMargin,w,h};
            }
          }else if(isNarcissuu&&(member.framing||narcCfg.stage.defaultFraming)==='waist'){
            const z=narcCfg.stage.waistScaleMult,cx=r.x+r.w/2,w=r.w*z,h=r.h*z,y=Math.max(narcCfg.stage.headTopMarginPct*CANVAS_H,CANVAS_H-(CANVAS_H-r.y)*z);
            r={x:cx-w/2,y,w,h};
          }
          ctx.save();
          ctx.filter=member._otsFg?SHOT_OTS_FILTER:(dim?'brightness(0) brightness(0.56) saturate(0.85)':'brightness(0)');
          if(frozen)ctx.filter=timeStopFilter(ctx.filter,stop,'silhouette');
          if(!frozen&&!member._otsFg&&project.performancePlugin?.stageMotion&&project.stage?.silhouetteStill!==true){const p=presence(line,local,time,{speaking:!silent&&member.character===line.speaker}),ax=r.x+r.w/2,ay=r.y+r.h*.95;ctx.translate(ax+p.dx,ay+p.dy);ctx.scale(p.scale,p.scale);ctx.translate(-ax,-ay);}
          guardSplitActor(ctx,itemPlan,member,sprite,r);
          if(member.flip){ctx.translate(r.x+r.w,r.y);ctx.scale(-1,1);ctx.drawImage(sprite,0,0,r.w,r.h);}
          else ctx.drawImage(sprite,r.x,r.y,r.w,r.h);
          if(member.accessories?.length){
            const fx=member.accessories.some?.(acc=>acc?.kind==='scarf')?await loadCinemaFx():null;
            const inactive=!isNarcissuu&&member.character!==line.speaker&&
              (line.dimInactiveActors??scene.dimInactiveActors??project.dimInactiveActors);
            drawSilhouetteAccessories(ctx,member.flip?{x:0,y:0,w:r.w,h:r.h}:r,member.accessories,
              dim||inactive?{...member,dim:true}:member,fx);
          }
          ctx.restore();ctx.restore();return;
        }
        const hasOutfit=member.outfit&&this.catalog.outfits.some(o=>o.id===member.outfit&&o.available);
        if(!isNarcissuu||!hasOutfit){
          if(frozen)ctx.filter=timeStopFilter(ctx.filter,stop,'silhouette');
          if(member._otsFg){
            ctx.save();ctx.filter=SHOT_OTS_FILTER;drawFallbackSilhouette(ctx,member,Number(member.y??SHOT_OTS_Y),1);ctx.restore();
          }else if(isNarcissuu){
            drawFallbackSilhouette(ctx,member,narcCfg.stage.headTopMarginPct,narcCfg.stage.waistScaleMult);
          }else if(single){
            drawFallbackSilhouette(ctx,member);
          }
          ctx.restore();return;
        }
      }
      const isSpeaker=!member._exiting&&member.character===line.speaker;
      const a=await this.actor(member);
      const emotion=isSpeaker?(line.emotion||'calm'):'calm';
      const open=!silent&&!strictLipSync&&isSpeaker&&!inPreGap&&(speaking||(line.audio?Number(line.envelope?.[Math.floor(local/0.04)]||0)>0.06:!stillText&&local<(Number(line.duration||3)-0.4)));
      if(a.engine?.pose) {
        const engine=a.engine;
        engine.framing=member.framing||(isNarcissuu?narcCfg.stage.defaultFraming:'knees');
        let control;
        if(frozen){
          // Neither direct/seekBody nor state.update may run while locked.
          if(!a.stopFrame||a.stopPose!==engine.pose){
            engine.draw(engine.pose,0);
            savePose(a);
          }
          if(isSpeaker)this.performanceState={speaking:false,amplitude:0,frozen:true};
        }else{
          const partner=cast.find(c=>c.character===line.speaker);
          const listenerTarget=!isSpeaker?(partner?(Number(partner.x??.5)>Number(member.x??.5)?'right':'left'):(member._shotLook||null)):null;
          const actorPresets=project.performancePlugin?.actingPresets?await this.performance.loadPresets(member.character,project.performancePlugin.actingPresets):null;
          control=this.performance.apply(engine,actingLine,local,{speaker:isSpeaker,enabled:project.performancePlugin?.enabled!==false,intensity:project.performancePlugin?.intensity??.65,strictLipSync,inPreGap,rawLocal,forcedSpeaking:speaking&&!inPreGap,timelineTime:time,sceneId:scene.id,sceneEntries:timingData.items.filter(e=>e.scene===current.scene),actorId:member.character,microEnabled:project.performancePlugin?.microActing===true,motionPolicy:project.performancePlugin?.bodyPolicy,listenerTarget,mirror:!!member.flip,silentLineReaction:silentReactionEnabled,listenerPersist:project.performancePlugin?.listenerPersist===true,actingPresets:actorPresets});
          this.performanceState=control;
          const dt=(a.lastTime===null||steinsHold)?0:time>=a.lastTime?Math.min(.1,time-a.lastTime):0;
          engine.draw(engine.pose,dt);
          if(Number.isFinite(stop?.nextStop))savePose(a);
          else if(a.stopFrame){a.stopFrame=null;a.stopPose=null;}
        }
        // Advance the wall-clock reference even when the Spine step is zero.
        a.lastTime=time;
        const source=frozen?a.stopFrame:a.canvas;
        const baseRect=actorRect(member,source.width,source.height,{top:270});
        const rect=member._otsFg?baseRect:(isNarcissuu?resolveNarcissuuActorRect(engine,member,baseRect,narcCfg.stage.headTopMarginPct,narcCfg.stage.waistScaleMult):baseRect);
        const x=rect.x,y=rect.y,w=rect.w,h=rect.h;
        ctx.save();
        if(member._otsFg)ctx.filter=SHOT_OTS_FILTER;
        else if(isNarcissuu&&wantsSilhouette)ctx.filter='brightness(0)';
        else if(!exempt&&!isNarcissuu&&!dim){
          const lightingLine=frozen?lockEntry.data:line;
          if((lightingLine.dimInactiveActors??scene.dimInactiveActors??project.dimInactiveActors)&&member.character!==lightingLine.speaker)
            ctx.filter='brightness(0.84)';
        }
        if(frozen&&!exempt)ctx.filter=timeStopFilter(ctx.filter,stop,wantsSilhouette?'silhouette':'actor');
        if(!frozen&&!steinsHold&&!member._otsFg&&isSpeaker&&project.performancePlugin?.stageMotion){
         // Whole-sprite move around the actor's lower centre (stage-motion.js).
         const m=stageMotion(line,local,control?.mood||emotion,{strength:Number(project.performancePlugin.stageMotionStrength??1)}),p=presence(line,local,time,{speaking:strictLipSync?!!control?.speaking:!!open,bob:false}),ax=x+w/2,ay=y+h*.9;
         ctx.translate(ax+m.dx+p.dx,ay+m.dy+p.dy);ctx.rotate(m.rot);ctx.scale(m.scale*p.scale,m.scale*p.scale);ctx.translate(-ax,-ay);
        }
        guardSplitActor(ctx,itemPlan,member,source,rect,engine);
        if(member.flip){ctx.translate(x+w,y);ctx.scale(-1,1);ctx.drawImage(source,0,0,w,h);}else ctx.drawImage(source,x,y,w,h);
        const tearLv=(frozen?lockEntry.data:line).tears?.[member.character];
        if(tearLv&&!wantsSilhouette){  // 泪痕：眼球骨骼 → 角色画布像素 → 舞台（同一变换内，跟着位移/翻转走）
          const cam=engine.renderer?.camera,sk=engine.pose?.skeleton,eyes=['eyeball_L','eyeball_R'].map(n=>sk?.bones?.find(bn=>bn.data?.name===n)).filter(Boolean);
          if(cam&&eyes.length===2){const vw=cam.viewportWidth,vh=cam.viewportHeight,ox=member.flip?0:x,oy=member.flip?0:y;
            drawTears(ctx,eyes.map(bn=>({x:ox+(.5+(bn.worldX-cam.position.x)/vw)*w,y:oy+(.5-(bn.worldY-cam.position.y)/vh)*h})),tearLv,time);}
        }
        ctx.restore();
      } else if(a.fallback) {
        const r=actorRect(member,a.fallback.width,a.fallback.height);
        ctx.save();guardSplitActor(ctx,itemPlan,member,a.fallback,r);
        if(member._otsFg)ctx.filter=SHOT_OTS_FILTER;else if(isNarcissuu&&wantsSilhouette)ctx.filter='brightness(0)';
        if(frozen&&!exempt)ctx.filter=timeStopFilter(ctx.filter,stop,wantsSilhouette?'silhouette':'actor');
        ctx.drawImage(a.fallback,r.x,r.y,r.w,r.h);ctx.restore();
      } else if(member._otsFg) {
        ctx.save();ctx.filter=SHOT_OTS_FILTER;drawFallbackSilhouette(ctx,member,Number(member.y??SHOT_OTS_Y),1);ctx.restore();
      } else if(isNarcissuu&&wantsSilhouette) {
        drawFallbackSilhouette(ctx,member,narcCfg.stage.headTopMarginPct,narcCfg.stage.waistScaleMult);
      } else {
        ctx.fillStyle='#f4d9ff';ctx.font='26px sans-serif';ctx.fillText('立绘未就绪',Number(member.x??.5)*1920-100,500);
      }
      ctx.restore();
    };
    const atmosphere=()=>{
      ctx.filter='none';
      drawAtmosphere(ctx,effects,stop?motionTime:time,local,camera,stop?.particleTime);
    };
    if(stop?.active){
      for(const member of cast)if(!stop.exemptSet.has(member.character))await drawMember(member);
      ctx.restore();
      atmosphere();
      if(!keepCgColor)drawStopVignette(ctx,stop);
      ctx.save();applyCamera();
      for(const member of cast)if(stop.exemptSet.has(member.character))await drawMember(member);
      ctx.restore();
      drawTimeStop(ctx,stop);
    }else if(isNarcissuu){
      // Narcissuu 主题（C-01/C-02）：全员 100% 亮度，严禁压暗非说话人与全屏压暗罩
      for(const member of cast)await drawMember(member,false);
      ctx.restore();
      if(!cgLoaded)drawNarcissuuMonologueVignette(ctx,project,scene,timingData,current,time,local);
    }else{
      const focused=isMonologue&&!cgLoaded&&!inBlank&&cast.some(m=>m.character===line.speaker);
      if(focused){
        for(const member of renderCast.filter(m=>m._exiting||m.character!==line.speaker))await drawMember(member,true);
        // 暗罩只盖底景与听众；独白者在罩子之后绘制，保留原本亮度。
        ctx.restore();ctx.save();ctx.filter='none';ctx.fillStyle='rgba(7, 11, 24, 0.52)';ctx.fillRect(0,0,1920,1080);
        const speaker=cast.find(m=>m.character===line.speaker),cue=resolveActorCue(speaker,line,local),speakerPixelX=960+camera.panX+(Number(speaker.x??.5)*1920+cue.dx-960)*camera.zoom;
        const g=ctx.createRadialGradient(speakerPixelX,460,160,speakerPixelX,460,980);g.addColorStop(0,'rgba(4,7,16,0.0)');g.addColorStop(1,'rgba(4,7,16,0.48)');ctx.fillStyle=g;ctx.fillRect(0,0,1920,1080);ctx.restore();ctx.save();applyCamera();
        for(const member of cast.filter(m=>m.character===line.speaker))await drawMember(member);
      }else for(const member of renderCast)await drawMember(member,member._exiting||(isMonologue&&member.character!==line.speaker));
      ctx.restore();
      if(isMonologue&&!focused){
        ctx.save();ctx.filter='none';const g=ctx.createRadialGradient(960,460,160,960,460,1100);g.addColorStop(0,'rgba(6, 10, 22, 0.22)');g.addColorStop(1,'rgba(4, 7, 16, 0.72)');ctx.fillStyle=g;ctx.fillRect(0,0,1920,1080);ctx.restore();
      }
    }
    if(!stop?.active)atmosphere();
    ctx.restore();
    if(shotSeg&&!itemPlan?.active){
      // 逐句镜头切换：cut=hard 0 帧硬切；cut=dissolve 0.25 s 纯舞台交叉淡化（不携旧字幕）
      if(!sceneChanged&&!stillText&&sceneIndex===null&&this.lastShotSegmentKey!==null&&this.lastShotSegmentKey!==shotSeg.segmentKey){
        if(shotSeg.entryCut==='dissolve'&&this.shotStageCanvas){
          if(!this.shotDissolveCanvas)this.shotDissolveCanvas=document.createElement('canvas');
          if(this.shotDissolveCanvas.width!==width||this.shotDissolveCanvas.height!==height){
            this.shotDissolveCanvas.width=width;this.shotDissolveCanvas.height=height;
          }
          this.shotDissolveCanvas.getContext('2d').drawImage(this.shotStageCanvas,0,0);
          this.shotDissolveState={fromKey:this.lastShotSegmentKey,toKey:shotSeg.segmentKey,startTime:shotSeg.cutStart,duration:SHOT_DISSOLVE_SEC};
        }else{
          this.shotDissolveState=null;
        }
      }
      if(this.shotDissolveState&&this.shotDissolveState.toKey===shotSeg.segmentKey&&!stillText&&sceneIndex===null){
        const dElapsed=time-this.shotDissolveState.startTime;
        if(dElapsed>=0&&dElapsed<this.shotDissolveState.duration&&this.shotDissolveCanvas){
          const p=clamp(dElapsed/this.shotDissolveState.duration,0,1);
          ctx.save();ctx.globalAlpha=1-p;ctx.drawImage(this.shotDissolveCanvas,0,0,1920,1080);ctx.restore();
        }else{
          this.shotDissolveState=null;
        }
      }
      if(!this.shotStageCanvas)this.shotStageCanvas=document.createElement('canvas');
      if(this.shotStageCanvas.width!==width||this.shotStageCanvas.height!==height){
        this.shotStageCanvas.width=width;this.shotStageCanvas.height=height;
      }
      this.shotStageCanvas.getContext('2d').drawImage(this.canvas,0,0);
      this.lastShotSegmentKey=shotSeg.segmentKey;
    }else{
      this.shotDissolveState=null;
      this.lastShotSegmentKey=null;
    }
    const toastEvents=[...timingData.scenes.filter(s=>project.scenes[s.scene].bgmToast).map(s=>({start:s.start+Number(project.scenes[s.scene].bgmToast.offset||0),value:project.scenes[s.scene].bgmToast})),...timingData.items.filter(e=>e.data.bgmToast).map(e=>({start:e.start+Number(e.data.bgmToast.offset||0),value:e.data.bgmToast}))];
    const toastEvent=toastEvents.filter(e=>e.start<=time&&time<e.start+4).sort((a,b)=>b.start-a.start)[0];
    // Sample the finished stage before any HUD, place tag or dialogue pixels.
    if(overlays.length)drawSteinsFx(ctx,sceneTime,overlays,{canvas:this.canvas,placeTag:scene.placeTag});
    if(overlays.some(f=>isHeistFx(f.type)))await drawHeistFx(ctx,sceneTime,overlays,{canvas:this.canvas,load:url=>requireImage(url,'heist_fx')});
    // Optional colour drain of the finished stage (line.desat={from,to,dur}); dialogue and cards keep their colour.
    if(line.desat){
      const ds=line.desat,k=smoothstep((time-(current.start-Number(line.preGap||0)))/Math.max(.001,Number(ds.dur)||.001));
      const amount=clamp(Number(ds.from||0)+(Number(ds.to||0)-Number(ds.from||0))*k,0,1);
      if(amount>0){ctx.save();ctx.filter='none';ctx.globalAlpha=amount;ctx.globalCompositeOperation='saturation';ctx.fillStyle='#808080';ctx.fillRect(0,0,1920,1080);ctx.restore();}
    }
    // Optional phone screen (line.phoneUi); off unless a line declares it. Time runs from the line's pre-gap.
    if(line.stageTint){ctx.save();ctx.globalCompositeOperation='multiply';ctx.fillStyle=line.stageTint;ctx.fillRect(0,0,1920,1080);ctx.restore();}  // optional whole-stage multiply (lamp off)
    if(line.phoneUi){const pre=Number(line.preGap||0);drawPhoneUi(ctx,line.phoneUi,time-(current.start-pre),pre+current.end-current.start);}
    const cinemaActive=await this.drawCards(scene,line,time,local,timing,toastEvent,project,{cast,bgPanX,itemPlan});
    const activePhone=cinemaActive?null:resolvePhoneState(scene,timingData,current,timing,time);
    if(activePhone){
      this.frameState.phone=activePhone.phone;
      const phoneImages=await this.ensurePhoneImages(activePhone.phone,bg);
      const hasSubtitle=project.showDialogue!==false&&!line.hideDialogue;
      if(isNarcissuu){
        const layout=resolveNarcissuuPhoneLayout(project,activePhone.phone,!inBlank&&cast.length>0);
        if(layout){ctx.save();drawNarcissuuPhone(ctx,bg,activePhone.phone,activePhone.elapsed,phoneImages,layout,hasSubtitle);ctx.restore();}
      }else{
        const phoneState=hasSubtitle&&activePhone.phone.bottomSafe===undefined?{...activePhone.phone,bottomSafe:120}:activePhone.phone;
        ctx.save();drawChainPhone(ctx,phoneState,activePhone.elapsed,phoneImages);ctx.restore();
      }
    }
    if(!cinemaActive&&itemPlan?.active&&!itemPlan.cgOnly){
      drawPlannedItem(ctx,itemImage,itemPlan);
    }else if(!v2&&!cinemaActive&&line.itemPopup?.url&&time>=current.start&&time<current.end){
      const fx=await loadCinemaFx();
      const itemImage=await requireImage(line.itemPopup.url,'itemPopup');
      fx.drawItemPopup(ctx,itemImage,line.itemPopup,local,current.end-current.start);
    }
    // The stage is composed once; exported frames use this exact canvas.
    const enza=!isNarcissuu&&project.dialogueStyle?.theme==='gal_pill'&&project.dialogueStyle?.box==='enza';
    if(!cinemaActive&&!fxCovers(overlays,sceneTime)&&project.showDialogue!==false&&!line.hideDialogue&&time>=timing.dialogueStart&&enza){
      // During a short intra-utterance pause hold the preceding page and
      // nameplate. Do not reveal the incoming line until its audio starts.
      const prev=scene.lines[current.line-1];
      const carry=inPreGap&&sameUtterance(prev,line)&&line.preGap<=.6&&current.start-time<=Number(line.preGap)+1e-6;
      if((!inPreGap||carry)&&!steinsHold){
        const idx=current.line-(carry?1:0);
        const caption=project.film_kit?.mode==='split'?enzaSplitLine(scene.lines,idx):scene.lines[idx];
        const character=this.catalog.characters.find(c=>c.id===caption.speaker);
        this.drawEnzaCaption(project,caption,character?.color||'#c3b3f8',character,
          carry?Number(prev.duration):local,carry?false:stillText,scene);
      }
    }else if(!cinemaActive&&!fxCovers(overlays,sceneTime)&&project.showDialogue!==false&&!line.hideDialogue&&time>=timing.dialogueStart&&time>=current.start) {
      const character=this.catalog.characters.find(c=>c.id===line.speaker);
      const color=character?.color||'#c3b3f8';
      if(isNarcissuu){
        if(!shouldHideNarcissuuCaption(project,scene,timingData,current,timing,time,local,stillText,narcTrans)){
          const pageLimit=narcCfg.caption.pageMaxChars;
          const pageOpts={sentenceMode:true};
          const pageInfo=captionPageInfo(line,local,stillText,narcCfg.caption.mode==='original'?'original':'zh',pageLimit,pageOpts);
          if(pageInfo.pageIndex===0&&!pageInfo.prevText&&current.line>0){
            const prevItem=timingData.items.find(e=>e.scene===current.scene&&e.line===current.line-1);
            if(prevItem&&current.start-prevItem.end<=0.15){
              const prevInfo=captionPageInfo(prevItem.data,Number(prevItem.data?.duration||3),false,narcCfg.caption.mode==='original'?'original':'zh',pageLimit,pageOpts);
              pageInfo.prevText=prevInfo.pages.at(-1)||prevInfo.text||null;
              pageInfo.prevMonologue=isNarcissuuMonologue(prevItem.data,narcCfg);
            }
          }
          drawNarcissuuCaption(ctx,project,line,this.catalog,local,stillText,pageInfo);
        }
      }else if(!project.dialogueStyle?.theme){
        this.drawReferenceCaption(project,line,color,character?.nameZh||(line.speaker==='producer'?'制作人':line.speaker==='president'?'天井努':'旁白'),local,stillText);
      }else if(project.dialogueStyle?.theme==='gal_pill'){
        await this.drawGalCaption(project,line,color,character,local,stillText,scene);
      }else{
      const style=project.dialogueStyle||{},mode=style.mode||'zh';
      const size=Math.max(32,Math.min(100,Number(style.fontSize||64))),lineHeight=size*Number(style.lineHeight||1.35),padding=34;
      const zh=line.translation||line.text||'';
      const source=captionAt(line,local,stillText,mode==='original'?'original':'zh');
      ctx.font=`500 ${size}px "Microsoft YaHei", "Yu Gothic", sans-serif`;
      const rows=wrap(ctx,source,1650),maxRows=Math.max(1,Math.floor((Number(style.boxHeight||340)-padding*2)/lineHeight));
      const pages=Math.max(1,Math.ceil(rows.length/maxRows)),page=stillText?Math.min(pages-1,Number(line.subtitlePage||0)):Math.min(pages-1,Math.floor(local/Math.max(.1,Number(line.duration||3))*pages));
      const shown=rows.slice(page*maxRows,(page+1)*maxRows);
      const extra=mode==='bilingual'?76:0;
      const boxHeight=Math.max(230,Math.min(530,Number(style.boxHeight||340)+extra));const top=1040-boxHeight;
      ctx.shadowColor='#17203844';ctx.shadowBlur=24;ctx.fillStyle=`rgba(255,255,255,${Number(style.opacity??.96)})`;rounded(ctx,76,top,1768,boxHeight,16);ctx.fill();ctx.shadowBlur=0;
      ctx.fillStyle=color;rounded(ctx,76,top-43,340,65,10);ctx.fill();
      const rgb=color.replace('#','');const light=(parseInt(rgb.slice(0,2),16)*.299+parseInt(rgb.slice(2,4),16)*.587+parseInt(rgb.slice(4,6),16)*.114)>160;
      ctx.fillStyle=light?'#27213d':'#ffffff';ctx.font='600 34px "Yu Gothic", "Microsoft YaHei", sans-serif';ctx.fillText(character?.nameZh||(line.speaker==='producer'?'制作人':line.speaker==='president'?'天井努':line.speaker==='narrator'?'旁白':''),105,top+1);
      ctx.fillStyle=style.textColor||'#302b3d';ctx.font=`500 ${size}px "Microsoft YaHei", "Yu Gothic", sans-serif`;
      let budget=project.typewriter&&!stillText?Math.floor(local*20):Infinity;
      shown.forEach((row,i)=>{const display=row.slice(0,Math.max(0,budget));budget-=row.length;ctx.fillText(display,115,top+padding+size+i*lineHeight);});
      if(pages>1){ctx.fillStyle='#9989a8';ctx.font='22px sans-serif';ctx.fillText(`${page+1}/${pages}`,1745,1015);}
      ctx.fillStyle=color;ctx.beginPath();ctx.moveTo(1790,1000);ctx.lineTo(1810,1000);ctx.lineTo(1800,1016);ctx.fill();
      }
    }
    if(project.progressBar&&sceneIndex===null&&!scene.hideProgressBar)drawHeistBar(ctx,project.progressBar,time,timingData.scenes,timingData.total);
    ctx.restore();
    if(project.comparisonLabel){ctx.save();ctx.fillStyle='#151b32dd';ctx.fillRect(18,16,Math.min(width-36,1020*width/1920),54*height/1080);ctx.fillStyle='white';ctx.font=`${Math.round(25*width/1920)}px "Microsoft YaHei",sans-serif`;ctx.fillText(project.comparisonLabel,32*width/1920,50*height/1080);ctx.restore();}
    // 群像场的空镜与转场可并存；旧字幕主题保留原来的触发条件。
    if (cinemaDurations.has(scene.transition?.type) ||
        scene.transition?.type === 'eyelid_open' || scene.transition?.type === 'clock_wipe') {
      if (!stillText && (sceneIndex === null || lineIndex === null || lineIndex === 0)
          && time >= timing.start && time < timing.start + timing.transitionDuration) {
        const paint = this.transition(scene.transition.type, (time - timing.start) / timing.transitionDuration, scene.transition);
        if (paint) await paint;
      }
    }else if(isNarcissuu){
      if(!cinemaActive&&!stillText&&(sceneIndex===null||lineIndex===null||lineIndex===0)&&timing.transitionDuration>0&&time>=timing.start&&time<timing.start+timing.transitionDuration){
        drawNarcissuuTransition(ctx,this.canvas,this.previousFrame,narcTrans,Math.max(0,(time-timing.start)/timing.transitionDuration));
      }
    }else if(!cinemaActive&&sceneIndex===null&&(!timing.backgroundPause||project.dialogueStyle?.theme==='gal_pill')&&timing.transitionDuration>0&&time>=timing.start&&time<timing.start+timing.transitionDuration){
      this.transition(scene.transition?.type||'fade',Math.max(0,(time-timing.start)/timing.transitionDuration));
    }
    this.lastTime=time;
    return current;
  }
  animations(character) {return [...(this.actors.get(character)?.engine?.pose?.animations.keys()||[])];}
  drawEdSequenceEase(name,t){
    const p=clamp(t,0,1);
    if(name==='linear')return p;
    if(name==='outCubic')return easeOutCubic(p);
    if(name==='inOutQuad')return easeInOutQuad(p);
    return easeInOutSine(p);
  }
  drawEdSequenceFont(weight,size){
    const map={light:300,regular:400,normal:400,medium:500,semibold:600,bold:700};
    const w=typeof weight==='number'&&Number.isFinite(weight)?Math.round(weight):(map[String(weight||'regular').toLowerCase()]||400);
    return `${w} ${size}px "Noto Serif SC","Yu Mincho","Source Han Serif SC","SimSun",serif`;
  }
  drawEdSequenceTrackedText(ctx,text,x,y,fontSize,tracking=0,maxWidth=0){
    const s=String(text??'');
    if(!s)return;
    const tr=Number(tracking||0);
    if(!tr){
      if(maxWidth>0)ctx.fillText(s,x,y,maxWidth);
      else ctx.fillText(s,x,y);
      return;
    }
    const chars=Array.from(s),extra=(tr/1000)*fontSize;
    const widths=chars.map(ch=>ctx.measureText(ch).width);
    const totalW=widths.reduce((a,b)=>a+b,0)+extra*Math.max(0,chars.length-1);
    const scaleX=maxWidth>0&&totalW>maxWidth?maxWidth/totalW:1;
    const align=ctx.textAlign;
    let cursor=align==='center'?-totalW/2:(align==='right'?-totalW:0);
    ctx.save();
    ctx.translate(x,y);
    if(scaleX<1)ctx.scale(scaleX,1);
    ctx.textAlign='left';
    for(let i=0;i<chars.length;i++){
      ctx.fillText(chars[i],cursor,0);
      cursor+=widths[i]+extra;
    }
    ctx.restore();
  }
  drawEdSequenceStyledText(ctx,text,x,y,fontSize,color,opts={}){
    const tracking=Number(opts.tracking||0),maxWidth=Number(opts.maxWidth||0);
    if(opts.glow){
      ctx.save();
      ctx.globalAlpha*=0.35;
      ctx.shadowColor='#ffffff';ctx.shadowBlur=18;ctx.shadowOffsetX=0;ctx.shadowOffsetY=0;
      ctx.fillStyle=color;
      this.drawEdSequenceTrackedText(ctx,text,x,y,fontSize,tracking,maxWidth);
      ctx.restore();
    }
    if(opts.shadow){
      ctx.save();
      ctx.shadowColor=opts.shadowColor||'rgba(13,28,23,.85)';ctx.shadowBlur=Number(opts.shadowBlur??10);ctx.shadowOffsetX=0;ctx.shadowOffsetY=3;
      ctx.fillStyle=color;
      this.drawEdSequenceTrackedText(ctx,text,x,y,fontSize,tracking,maxWidth);
      ctx.restore();
      ctx.save();
      ctx.shadowColor='rgba(13,28,23,.85)';ctx.shadowBlur=2;ctx.shadowOffsetX=0;ctx.shadowOffsetY=1;
      ctx.fillStyle=color;
      this.drawEdSequenceTrackedText(ctx,text,x,y,fontSize,tracking,maxWidth);
      ctx.restore();
      return;
    }
    ctx.fillStyle=color;
    this.drawEdSequenceTrackedText(ctx,text,x,y,fontSize,tracking,maxWidth);
  }
  drawEdSequencePlane(ctx,im,move,p,base=1,frame=null,bar=0){
    const m=move||{};
    const kind=m.kind||'static';
    const amount=Number(m.amount||0);
    let zoom=1,tx=0,ty=0;
    if(kind==='keys'){
      const e=this.drawEdSequenceEase(m.ease||'inOutSine',p);
      const sc=Array.isArray(m.scale)&&m.scale.length>=2?m.scale:[100,100];
      const s0=Number(sc[0]??100),s1=Number(sc[1]??s0);
      zoom=(s0+(s1-s0)*e)/100;
      if(Array.isArray(m.pos)&&m.pos.length>=2){
        const p0=m.pos[0]||[CANVAS_W/2,CANVAS_H/2],p1=m.pos[1]||p0;
        const px=Number(p0[0]??CANVAS_W/2)+(Number(p1[0]??CANVAS_W/2)-Number(p0[0]??CANVAS_W/2))*e;
        const py=Number(p0[1]??CANVAS_H/2)+(Number(p1[1]??CANVAS_H/2)-Number(p0[1]??CANVAS_H/2))*e;
        tx=px-CANVAS_W/2;ty=py-CANVAS_H/2;
      }
    }else if(kind==='push'){
      const e=easeInOutSine(p);
      zoom=amount>=0?(1+amount*e):(1+Math.abs(amount)*(1-e));
    }else if(kind==='pull'){
      zoom=1+Math.abs(amount)*(1-easeInOutSine(p));
    }else if(kind==='drift'){
      const shiftPx=amount*CANVAS_W;
      const baseW=coverRect(im.width,im.height,0,0,CANVAS_W,CANVAS_H,base).w;
      zoom=Math.max(1,(CANVAS_W+Math.abs(shiftPx))/Math.max(1,baseW));
      tx=(p-0.5)*shiftPx;
    }else if(kind==='tilt'){
      const shiftPx=amount*CANVAS_H;
      const baseH=coverRect(im.width,im.height,0,0,CANVAS_W,CANVAS_H,base).h;
      zoom=Math.max(1,(CANVAS_H+Math.abs(shiftPx))/Math.max(1,baseH));
      ty=(p-0.5)*shiftPx;
    }
    const r=coverRect(im.width,im.height,0,0,CANVAS_W,CANVAS_H,zoom*base);
    if(frame){
      // frame.x / frame.y 是取景中心在原图里的比例；夹住边缘，不露底（有黑边时以黑边之间为准，图边可以藏到黑边后面）。
      const fx=clamp(Number(frame.x??.5),0,1),fy=clamp(Number(frame.y??.5),0,1);
      r.x=clamp(CANVAS_W/2-fx*r.w+tx,CANVAS_W-r.w,0);r.y=clamp(CANVAS_H/2-fy*r.h+ty,CANVAS_H-bar-r.h,bar);
    }else{r.x+=tx;r.y+=ty;}
    ctx.drawImage(im,r.x,r.y,r.w,r.h);
  }
  async drawEdSequenceLoadItemAssets(item,fieldPrefix,requireImage){
    if(!item)return null;
    const hasLayers=Array.isArray(item.layers)&&item.layers.length>0;
    const hasRows=item.kind==='filmstrip'&&Array.isArray(item.rows)&&item.rows.length>0;
    const hasMotes=item.motes&&Array.isArray(item.motes.sprites)&&item.motes.sprites.length>0;
    if(!hasLayers&&!hasRows&&!hasMotes)return null;
    const extras={};
    if(hasLayers){
      extras.layers=await Promise.all(item.layers.map((layer,i)=>requireImage(layer.url,`${fieldPrefix}.layers[${i}]`)));
    }
    if(hasRows){
      extras.rows=await Promise.all(item.rows.map((row,i)=>requireImage(row.url,`${fieldPrefix}.rows[${i}]`)));
    }
    if(hasMotes){
      extras.motes=await Promise.all(item.motes.sprites.map((url,i)=>requireImage(url,`${fieldPrefix}.motes.sprites[${i}]`)));
    }
    return extras;
  }
  drawEdSequenceFilmstrip(ctx,item,rowImages,elapsed,alpha=1){
    if(!item||!Array.isArray(item.rows)||!rowImages?.length||alpha<=0)return;
    const itemStart=Number(item.start||0),itemDur=Math.max(0.001,Number(item.dur||1));
    item.rows.forEach((row,i)=>{
      const rowIm=rowImages[i];
      if(!rowIm)return;
      const rStart=Number(row.start??itemStart);
      const rEnd=Number(row.end??(itemStart+itemDur));
      const rp=clamp((elapsed-rStart)/Math.max(0.001,rEnd-rStart),0,1);
      const re=easeInOutSine(rp);
      const fromX=Number(row.fromX??CANVAS_W/2),toX=Number(row.toX??CANVAS_W/2);
      const cx=fromX+(toX-fromX)*re;
      const scRaw=Number(row.scale??100);
      const sc=scRaw>3?scRaw/100:scRaw;
      const drawW=rowIm.width*sc,drawH=rowIm.height*sc;
      const pitchW=Math.max(1,(rowIm.width-20)*sc);
      const topY=Number(row.y??CANVAS_H/2)-drawH/2;
      ctx.save();
      if(alpha<1)ctx.globalAlpha*=alpha;
      ctx.shadowColor=row.shadow||item.shadow||'rgba(242,204,143,.35)';
      ctx.shadowBlur=22;ctx.shadowOffsetX=5;ctx.shadowOffsetY=5;
      for(let j=-1;j<=1;j++){
        const tileX=cx+j*pitchW-drawW/2;
        if(tileX+drawW>-60&&tileX<CANVAS_W+60){
          ctx.drawImage(rowIm,tileX,topY,drawW,drawH);
        }
      }
      ctx.restore();
    });
    if(item.label?.text){
      const lbl=item.label;
      const outFade=clamp((itemStart+itemDur-elapsed)/0.6,0,1);
      const la=clamp(alpha*outFade*Number(lbl.opacity??1),0,1);
      if(la>0){
        const size=Number(lbl.size||20);
        ctx.save();
        ctx.globalAlpha*=la;
        ctx.textAlign=lbl.align||'center';ctx.textBaseline='alphabetic';
        ctx.font=this.drawEdSequenceFont(lbl.weight||'regular',size);
        this.drawEdSequenceStyledText(ctx,lbl.text,Number(lbl.x??CANVAS_W/2),Number(lbl.y??132),size,lbl.color||'#f2cc8f',{tracking:lbl.tracking||0,shadow:true});
        ctx.restore();
      }
    }
  }
  drawEdSequenceMotes(ctx,cfg,sprites,elapsed,alpha=1,seedOffset=0){
    if(!cfg||!sprites?.length||alpha<=0)return;
    const count=clamp(Math.round(Number(cfg.count??9)),1,100);
    const szPair=Array.isArray(cfg.size)?cfg.size:[Number(cfg.size||40),Number(cfg.size||90)];
    const opPair=Array.isArray(cfg.opacity)?cfg.opacity:[Number(cfg.opacity??.35),Number(cfg.opacity??.55)];
    const risePair=Array.isArray(cfg.rise)?cfg.rise:[Number(cfg.rise??14),Number(cfg.rise??34)];
    const minSz=Number(szPair[0]??40),maxSz=Number(szPair[1]??minSz);
    const minOp=Number(opPair[0]??.35),maxOp=Number(opPair[1]??minOp);
    const minRise=Number(risePair[0]??14),maxRise=Number(risePair[1]??minRise);
    const sway=Number(cfg.sway??12);
    const blend=cfg.blend||'screen';
    const h=n=>{const v=Math.sin(n*127.1+311.7+seedOffset*73.1)*43758.5453;return v-Math.floor(v);};
    ctx.save();
    if(blend&&blend!=='normal')ctx.globalCompositeOperation=blend;
    for(let i=0;i<count;i++){
      const im=sprites[i%sprites.length];
      if(!im)continue;
      const depth=h(i+1),phase=h(i+31)*Math.PI*2;
      const sz=minSz+depth*(maxSz-minSz);
      const baseX=60+((i+h(i+51))/count)*(CANVAS_W-120);
      const x=baseX+sway*(0.6+0.8*depth)*Math.sin(phase+elapsed*(0.25+0.35*h(i+71)));
      const spanY=CANVAS_H+sz*2;
      const speed=minRise+depth*(maxRise-minRise);
      const rawY=((h(i+101)*spanY+elapsed*speed)%spanY+spanY)%spanY;
      const y=CANVAS_H+sz-rawY;
      const twinkle=0.75+0.25*Math.sin(elapsed*(0.6+h(i+151)*0.6)+phase);
      const op=clamp(alpha*(minOp+depth*(maxOp-minOp))*twinkle,0,1);
      if(op<=0)continue;
      const rot=phase+elapsed*(i%2?-0.1:0.1);
      ctx.save();
      ctx.globalAlpha*=op;
      ctx.translate(x,y);
      ctx.rotate(rot);
      ctx.drawImage(im,-sz/2,-sz/2,sz,sz);
      ctx.restore();
    }
    ctx.restore();
  }
  drawEdSequenceStaffDim(ctx,dim,elapsed){
    if(!dim)return;
    const from=Number(dim.from??0);
    if(elapsed<from)return;
    const fadeIn=Number(dim.fadeIn??1.0);
    const target=clamp(Number(dim.to??.58),0,1);
    const k=fadeIn>0?easeInOutSine(clamp((elapsed-from)/fadeIn,0,1)):1;
    const a=target*k;
    if(a<=0)return;
    ctx.save();
    ctx.globalAlpha*=a;
    ctx.fillStyle=dim.color||'#1c1410';
    ctx.fillRect(0,0,CANVAS_W,CANVAS_H);
    ctx.restore();
  }
  drawEdSequenceItem(ctx,im,item,elapsed,alpha=1,extras=null,seedOffset=0,particleTime=elapsed){
    if(!im||!item||alpha<=0)return;
    const dur=Math.max(0.001,Number(item.dur||1));
    const p=clamp((elapsed-Number(item.start||0))/dur,0,1);
    const bar=this.edBar||0,frame=item.frame||null,base=Math.max(1,Number(frame?.zoom||1));
    ctx.save();
    if(alpha<1)ctx.globalAlpha*=alpha;
    if(item.tone==='mono')ctx.filter='saturate(0.1) sepia(0.06)';
    else if(item.grade==='memory')ctx.filter='saturate(0.72) sepia(0.2) brightness(1.05)';
    else if(item.grade==='night')ctx.filter='saturate(0.85) brightness(0.8) hue-rotate(-8deg)';
    this.drawEdSequencePlane(ctx,im,item.move,p,base,frame,bar);
    ctx.restore();
    if(extras?.layers?.length&&Array.isArray(item.layers)){
      item.layers.forEach((layer,i)=>{
        const lim=extras.layers[i];
        if(!lim)return;
        const la=clamp(alpha*Number(layer.opacity??1),0,1);
        if(la<=0)return;
        ctx.save();
        if(la<1)ctx.globalAlpha*=la;
        if(layer.blend&&layer.blend!=='normal')ctx.globalCompositeOperation=layer.blend;
        this.drawEdSequencePlane(ctx,lim,layer.move,p,1,null,0);
        ctx.restore();
      });
    }
    if(item.kind==='filmstrip'&&extras?.rows?.length){
      this.drawEdSequenceFilmstrip(ctx,item,extras.rows,elapsed,alpha);
    }
    if(item.motes&&extras?.motes?.length){
      this.drawEdSequenceMotes(ctx,item.motes,extras.motes,particleTime,alpha,seedOffset);
    }
  }
  drawEdSequenceDust(ctx,elapsed,strength=1){
    // 光尘：位置只由序号和时间决定，逐帧渲染可复现。
    const h=n=>{const v=Math.sin(n*127.1+311.7)*43758.5453;return v-Math.floor(v);};
    ctx.save();ctx.globalCompositeOperation='lighter';
    for(let i=0;i<34;i++){
      const depth=.35+h(i+1)*.65,x=(h(i+51)*2100+elapsed*(6+14*depth))%2100-90,y=1140-((h(i+101)*1240+elapsed*(9+17*depth))%1240);
      const a=strength*(.1+.22*depth)*(.55+.45*Math.sin(elapsed*(.5+h(i+151))+i)),r=3+9*depth*h(i+201);
      const g=ctx.createRadialGradient(x,y,0,x,y,r*2.4);g.addColorStop(0,`rgba(255,236,200,${a})`);g.addColorStop(1,'rgba(255,220,170,0)');
      ctx.fillStyle=g;ctx.fillRect(x-r*2.4,y-r*2.4,r*4.8,r*4.8);
    }
    ctx.restore();
  }
  drawEdSequenceTitle(ctx,card,elapsed){
    if(!card)return;
    const start=Number(card.start||0),end=Number(card.end||0);
    if(elapsed<start||elapsed>end)return;
    if(card.style==='masthead'){
      const fadeIn=Math.max(0.001,Number(card.fadeIn??1.0));
      const fadeOut=Math.max(0.001,Number(card.fadeOut??0.9));
      const a=easeInOutSine(clamp(Math.min((elapsed-start)/fadeIn,(end-elapsed)/fadeOut),0,1));
      if(a<=0)return;
      ctx.save();
      if(Array.isArray(card.rules)){
        for(const rule of card.rules){
          if(!rule)continue;
          const rw=Number(rule.width||752),rh=Number(rule.height||2);
          const ra=a*clamp(Number(rule.opacity??1),0,1);
          if(ra<=0)continue;
          ctx.save();
          ctx.globalAlpha*=ra;
          ctx.fillStyle=rule.color||'#70c7a3';
          ctx.fillRect(CANVAS_W/2-rw/2,Number(rule.y||0)-rh/2,rw,rh);
          ctx.restore();
        }
      }
      const liftP=easeOutCubic(clamp((elapsed-start)/fadeIn,0,1));
      for(const key of ['eyebrow','title','subtitle','credit']){
        const row=card[key];
        if(!row||!row.text)continue;
        const size=Number(row.size||32);
        const ra=a*clamp(Number(row.opacity??1),0,1);
        if(ra<=0)continue;
        const lift=Number(row.lift||0);
        const y=Number(row.y||540)+(lift?lift*(1-liftP):0);
        ctx.save();
        ctx.globalAlpha*=ra;
        ctx.textAlign='center';ctx.textBaseline='alphabetic';
        ctx.font=this.drawEdSequenceFont(row.weight||'regular',size);
        this.drawEdSequenceStyledText(ctx,row.text,CANVAS_W/2,y,size,row.color||'#293d36',{tracking:row.tracking||0,maxWidth:Number(row.maxWidth||1760)});
        ctx.restore();
      }
      ctx.restore();
      return;
    }
    if(!card.title)return;
    const a=clamp(Math.min((elapsed-start)/1.2,(end-elapsed)/1.2)),x=Number(card.x??.14)*CANVAS_W,y=Number(card.y??.47)*CANVAS_H;
    ctx.save();ctx.globalAlpha*=a;ctx.textAlign='left';ctx.textBaseline='alphabetic';
    ctx.shadowColor='rgba(20,12,24,.55)';ctx.shadowBlur=18;ctx.fillStyle='#fff';
    ctx.font='500 76px "Yu Mincho","Noto Serif SC","SimSun",serif';ctx.fillText(card.title,x,y,900);
    ctx.fillRect(x+4,y+26,180*easeOutCubic((elapsed-start)/1.6),1.5);
    ctx.font='400 27px "Yu Mincho","Noto Serif SC","SimSun",serif';if(card.sub)ctx.fillText(card.sub,x+4,y+70,900);
    ctx.restore();
  }
  drawEdSequenceStaff(ctx,staff,elapsed,edDuration){
    if(!staff||!Array.isArray(staff.lines)||!staff.lines.length)return;
    const start=Number(staff.start??0),end=Number(staff.end??edDuration);
    if(!(end>start)||elapsed<start||elapsed>end)return;
    if(staff.style==='center'){
      const fadeIn=Math.max(0.001,Number(staff.fadeIn??0.9));
      const fadeOut=Math.max(0.001,Number(staff.fadeOut??1.1));
      const a=easeInOutSine(clamp(Math.min((elapsed-start)/fadeIn,(end-elapsed)/fadeOut),0,1));
      if(a<=0)return;
      ctx.save();
      ctx.textAlign='center';ctx.textBaseline='alphabetic';
      staff.lines.forEach((entry,i)=>{
        const row=typeof entry==='string'?{text:entry,y:340+i*56}:entry;
        if(!row||!row.text)return;
        const size=Number(row.size||28);
        const ra=a*clamp(Number(row.opacity??1),0,1);
        if(ra<=0)return;
        ctx.save();
        ctx.globalAlpha*=ra;
        ctx.font=this.drawEdSequenceFont(row.weight||'regular',size);
        this.drawEdSequenceStyledText(ctx,row.text,CANVAS_W/2,Number(row.y??(340+i*56)),size,row.color||'#fbfefb',{tracking:row.tracking||0,maxWidth:1760,shadow:true});
        ctx.restore();
      });
      ctx.restore();
      return;
    }
    if(staff.style==='minimal'){
      const a=clamp(Math.min((elapsed-start)/1,(end-elapsed)/1)),right=staff.align!=='left';
      const lines=staff.lines.flatMap(v=>String(v).split('\n')),step=46,x=right?1760:160,top=540-(lines.length-1)*step/2;
      ctx.save();ctx.globalAlpha*=a;ctx.textAlign=right?'right':'left';ctx.textBaseline='middle';
      ctx.font='400 27px "Yu Mincho","Noto Serif SC","SimSun",serif';ctx.shadowColor='rgba(10,8,20,.85)';ctx.shadowBlur=12;ctx.fillStyle='#fff';
      lines.forEach((t,i)=>{if(t)for(let n=0;n<2;n++)ctx.fillText(t,x,top+i*step,1000);});
      ctx.restore();return;
    }
    const fadeAlpha=Math.min(1,(elapsed-start)/0.35);
    ctx.save();
    if(fadeAlpha<1)ctx.globalAlpha*=fadeAlpha;
    panel(ctx,960,50,900,970,'#10192ed9',20);
    ctx.save();
    ctx.beginPath();ctx.rect(1000,90,820,890);ctx.clip();
    ctx.font='500 32px "Microsoft YaHei","Yu Gothic",sans-serif';
    ctx.textAlign='left';ctx.textBaseline='alphabetic';
    const rawLines=staff.lines.flatMap(v=>typeof v==='string'?v.split('\n'):[v?.role&&v?.name?`${v.role} · ${v.name}`:String(v??'')]);
    const rows=rawLines.flatMap(v=>wrap(ctx,String(v),760));
    const distance=890+rows.length*56;
    const progress=clamp((elapsed-start)/Math.max(0.001,end-start),0,1);
    const y=980-progress*distance;
    ctx.fillStyle='#f0f3ff';
    rows.forEach((text,i)=>{if(text)ctx.fillText(text,1030,y+i*56);});
    ctx.restore();
    ctx.restore();
  }
  drawEdSequenceLyrics(ctx,lyrics,elapsed,bar=0,items=null,curIdx=-1,zhAt=null){
    if(!Array.isArray(lyrics)||!lyrics.length)return;
    const lyric=lyrics.find(l=>l&&elapsed>=Number(l.start??0)&&elapsed<Number(l.end??0));
    if(!lyric)return;
    const ja=String(lyric.ja||'').trim(),zh=String(lyric.zh||'').trim();
    if(!ja&&!zh)return;
    const lStart=Number(lyric.start??0),lEnd=Number(lyric.end??lStart);
    let box=null;
    if(Array.isArray(items)&&items.length){
      const refT=(lStart+lEnd)/2;
      let owner=null;
      for(let i=items.length-1;i>=0;i--){
        const it=items[i];
        const s=Number(it?.start||0),e=s+Number(it?.dur||0);
        if(refT>=s&&refT<=e){owner=it;break;}
      }
      if(!owner&&curIdx>=0)owner=items[curIdx];
      box=owner?.lyricBox||null;
    }
    if(box){
      const fadeIn=Math.max(0.001,Math.min(0.25,(lEnd-lStart)*0.45));
      const fadeOut=Math.max(0.001,Math.min(0.25,(lEnd-lStart)*0.45));
      const alpha=clamp(Math.min((elapsed-lStart)/fadeIn,(lEnd-elapsed)/fadeOut),0,1);
      if(alpha<=0)return;
      const liftY=12*(1-easeOutCubic(clamp((elapsed-lStart)/fadeIn,0,1)));
      const splitLines=s=>String(s||'').replace(/\r\n/g,'\n').replace(/\r/g,'\n').split('\n').map(v=>v.trim()).filter(Boolean);
      const jaLines=splitLines(ja),zhLines=splitLines(zh);
      const x=Number(box.x??CANVAS_W/2),y=Number(box.y??430);
      const align=box.align||'left';
      const size=Number(box.size||44),weight=box.weight||'bold',color=box.color||'#fbfefb';
      const maxWidth=Number(box.maxWidth||0);
      const jaLead=Math.round(size*1.42);
      const zhSize=Math.round(size*0.72),zhLead=Math.round(zhSize*1.42);
      ctx.save();
      ctx.globalAlpha*=alpha;
      ctx.textAlign=align;ctx.textBaseline='alphabetic';
      if(jaLines.length){
        ctx.font=this.drawEdSequenceFont(weight,size);
        jaLines.forEach((lineText,i)=>{
          this.drawEdSequenceStyledText(ctx,lineText,x,y+liftY+i*jaLead,size,color,{maxWidth,glow:true,shadow:true,shadowBlur:box.shadowBlur??10,shadowColor:box.shadowColor});
        });
      }
      if(zhLines.length&&(box.zh||zhAt)==='bottom'){
        ctx.save();
        ctx.globalAlpha*=0.92;ctx.textAlign='center';
        const bSize=Number(box.zhSize||28);
        ctx.font=this.drawEdSequenceFont('regular',bSize);
        const bLines=[zhLines.join('　')];
        bLines.forEach((lineText,i)=>{
          this.drawEdSequenceStyledText(ctx,lineText,CANVAS_W/2,CANVAS_H-Math.max(0,Number(bar)||0)-Number(box.zhBottom??26)-(bLines.length-1-i)*Math.round(bSize*1.4),bSize,color,{maxWidth:1600,shadow:true,shadowBlur:8});
        });
        ctx.restore();
      }else if(zhLines.length){
        const zhStartY=jaLines.length?(y+liftY+(jaLines.length-1)*jaLead+Math.round(size*1.18)):(y+liftY);
        ctx.save();
        ctx.globalAlpha*=0.88;
        ctx.font=this.drawEdSequenceFont('regular',zhSize);
        zhLines.forEach((lineText,i)=>{
          this.drawEdSequenceStyledText(ctx,lineText,x,zhStartY+i*zhLead,zhSize,color,{maxWidth,glow:true,shadow:true});
        });
        ctx.restore();
      }
      ctx.restore();
      return;
    }
    const fade=Math.max(0.001,Math.min(0.25,(lEnd-lStart)*0.35));
    const alpha=clamp(Math.min((elapsed-lStart)/fade,(lEnd-elapsed)/fade),0,1);
    if(alpha<=0)return;
    const normJa=ja.replace(/\r\n/g,'\n').replace(/\r/g,'\n');
    const normZh=zh.replace(/\r\n/g,'\n').replace(/\r/g,'\n');
    ctx.save();
    ctx.globalAlpha*=alpha;
    ctx.textAlign='center';ctx.textBaseline='middle';
    ctx.lineJoin='round';ctx.miterLimit=2;
    const drawLine=(text,y,font,fill)=>{
      ctx.font=font;
      ctx.shadowColor='rgba(0, 0, 0, 0.72)';ctx.shadowBlur=14;ctx.shadowOffsetX=0;ctx.shadowOffsetY=2;
      ctx.strokeStyle='rgba(0, 0, 0, 0.45)';ctx.lineWidth=3.2;
      ctx.strokeText(text,CANVAS_W/2,y,1760);
      ctx.fillStyle=fill;
      ctx.fillText(text,CANVAS_W/2,y,1760);
    };
    if(bar>=90){
      // 宽银幕：歌词放进下方黑边，不压画面。
      const mid=CANVAS_H-bar/2;ctx.fillStyle='#fff';
      const put=(text,y,font,alpha2)=>{ctx.font=font;ctx.fillStyle=`rgba(255,255,255,${alpha2})`;ctx.fillText(text,CANVAS_W/2,y,1760);};
      if(normJa&&normZh){put(normJa.replace(/\n/g,' '),mid-30,'400 30px "Yu Mincho","Noto Serif SC",serif',.86);put(normZh.replace(/\n/g,' '),mid+18,`500 37px ${FONT_FAMILY}`,.97);}
      else put((normZh||normJa).replace(/\n/g,' '),mid,`400 31px ${FONT_FAMILY}`,.95);
    }else if(normJa.includes('\n')||normZh.includes('\n')){
      const jRows=normJa?normJa.split('\n').map(v=>v.trim()).filter(Boolean):[];
      const zRows=normZh?normZh.split('\n').map(v=>v.trim()).filter(Boolean):[];
      const blocks=[...jRows.map(t=>({t,f:`600 34px ${FONT_FAMILY}`,c:'rgba(255, 255, 255, 0.92)',h:44})),...zRows.map(t=>({t,f:`700 44px ${FONT_FAMILY}`,c:'#FFFFFF',h:54}))];
      const totalH=blocks.reduce((a,b)=>a+b.h,0);
      let cy=1030-totalH;
      for(const b of blocks){cy+=b.h/2;drawLine(b.t,cy,b.f,b.c);cy+=b.h/2;}
    }else if(normJa&&normZh){
      drawLine(normJa,954,`600 34px ${FONT_FAMILY}`,'rgba(255, 255, 255, 0.92)');
      drawLine(normZh,1012,`700 44px ${FONT_FAMILY}`,'#FFFFFF');
    }else{
      drawLine(normZh||normJa,988,`700 44px ${FONT_FAMILY}`,'#FFFFFF');
    }
    ctx.restore();
  }
  async drawEdSequence(project,scene,timingData,timing,time,width,height,requireImage){
    // ED 场不保留常规场景立绘实例，避免占用 WebGL 上下文
    for(const [key,a] of this.actors){a.engine?.dispose();a.canvas.remove();this.actors.delete(key);}
    const sceneChanged=this.lastScene!==null&&this.lastScene!==timing.scene;
    if(sceneChanged&&this.canvas.width){
      this.previousFrame=document.createElement('canvas');
      this.previousFrame.width=this.canvas.width;this.previousFrame.height=this.canvas.height;
      this.previousFrame.getContext('2d').drawImage(this.canvas,0,0);
    }
    if(sceneChanged){this.shotDissolveState=null;this.lastShotSegmentKey=null;}
    this.lastScene=timing.scene;
    if(this.canvas.width!==width||this.canvas.height!==height){this.canvas.width=width;this.canvas.height=height;}
    const ctx=this.ctx;
    ctx.save();
    ctx.scale(width/CANVAS_W,height/CANVAS_H);
    ctx.fillStyle='#000000';
    ctx.fillRect(0,0,CANVAS_W,CANVAS_H);

    const seq=scene.edSequence;
    this.edBar=clamp(Number(seq.letterbox||0),0,.2)*CANVAS_H;
    const edDuration=Math.max(0.001,Number(seq.duration||(timing.end-timing.start)||1));
    const elapsed=Math.max(0,time-timing.start);
    const {stop,overlays}=sceneTimedFx(scene,timingData,timing,elapsed);
    const particleTime=stop?.particleTime??elapsed;
    const items=Array.isArray(seq.items)?seq.items:[];
    let curIdx=-1;
    for(let i=0;i<items.length;i++){
      if(elapsed>=Number(items[i]?.start||0))curIdx=i;
    }
    if(curIdx>=0){
      const cur=items[curIdx];
      const prev=curIdx>0?items[curIdx-1]:null;
      const localIn=elapsed-Number(cur.start||0);
      const inType=cur.in||'cut';
      const TRANS_DUR=Number(cur.inDur||0.8);
      if(inType==='dissolve'&&localIn>=0&&localIn<TRANS_DUR){
        if(prev){
          const prevIm=await requireImage(prev.url,`edSequence.items[${curIdx-1}]`);
          const prevExtras=await this.drawEdSequenceLoadItemAssets(prev,`edSequence.items[${curIdx-1}]`,requireImage);
          this.drawEdSequenceItem(ctx,prevIm,prev,elapsed,1,prevExtras,curIdx,particleTime);
        }
        const curIm=await requireImage(cur.url,`edSequence.items[${curIdx}]`);
        const curExtras=await this.drawEdSequenceLoadItemAssets(cur,`edSequence.items[${curIdx}]`,requireImage);
        this.drawEdSequenceItem(ctx,curIm,cur,elapsed,clamp(localIn/TRANS_DUR,0,1),curExtras,curIdx+1,particleTime);
      }else if(inType==='flashwhite'&&localIn>=0&&localIn<TRANS_DUR){
        const half=TRANS_DUR/2;
        if(localIn<half){
          if(prev){
            const prevIm=await requireImage(prev.url,`edSequence.items[${curIdx-1}]`);
            const prevExtras=await this.drawEdSequenceLoadItemAssets(prev,`edSequence.items[${curIdx-1}]`,requireImage);
            this.drawEdSequenceItem(ctx,prevIm,prev,elapsed,1,prevExtras,curIdx,particleTime);
          }
        }else{
          const curIm=await requireImage(cur.url,`edSequence.items[${curIdx}]`);
          const curExtras=await this.drawEdSequenceLoadItemAssets(cur,`edSequence.items[${curIdx}]`,requireImage);
          this.drawEdSequenceItem(ctx,curIm,cur,elapsed,1,curExtras,curIdx+1,particleTime);
        }
        const whiteAlpha=Math.sin(Math.PI*clamp(localIn/TRANS_DUR,0,1));
        ctx.save();
        ctx.fillStyle=`rgba(255, 255, 255, ${whiteAlpha})`;
        ctx.fillRect(0,0,CANVAS_W,CANVAS_H);
        ctx.restore();
      }else if(inType==='fadeblack'&&localIn>=0&&localIn<TRANS_DUR){
        const half=TRANS_DUR/2,show=localIn<half?prev:cur,index=localIn<half?curIdx-1:curIdx;
        if(show){
          const showIm=await requireImage(show.url,`edSequence.items[${index}]`);
          const showExtras=await this.drawEdSequenceLoadItemAssets(show,`edSequence.items[${index}]`,requireImage);
          this.drawEdSequenceItem(ctx,showIm,show,elapsed,1,showExtras,index+1,particleTime);
        }
        ctx.fillStyle=`rgba(0, 0, 0, ${localIn<half?localIn/half:1-(localIn-half)/half})`;
        ctx.fillRect(0,0,CANVAS_W,CANVAS_H);
      }else{
        const curIm=await requireImage(cur.url,`edSequence.items[${curIdx}]`);
        const curExtras=await this.drawEdSequenceLoadItemAssets(cur,`edSequence.items[${curIdx}]`,requireImage);
        this.drawEdSequenceItem(ctx,curIm,cur,elapsed,1,curExtras,curIdx+1,particleTime);
      }
    }
    if(seq.particles==='dust')this.drawEdSequenceDust(ctx,particleTime,items[curIdx]?.dust??1);
    if(seq.motes&&Array.isArray(seq.motes.sprites)&&seq.motes.sprites.length){
      const globalSprites=await Promise.all(seq.motes.sprites.map((url,i)=>requireImage(url,`edSequence.motes.sprites[${i}]`)));
      this.drawEdSequenceMotes(ctx,seq.motes,globalSprites,particleTime,1,707);
    }
    if(seq.staff?.dim)this.drawEdSequenceStaffDim(ctx,seq.staff.dim,elapsed);
    if(seq.camellia){
      const {drawCamellia}=await import('./camellia-ed.js');
      await drawCamellia(ctx,elapsed,seq,requireImage);
    }
    if(overlays.length)drawSteinsFx(ctx,elapsed,overlays,{canvas:this.canvas});
    const fadeOut=Number(seq.fadeOut||0);
    if(fadeOut>0&&elapsed>edDuration-fadeOut){ctx.fillStyle=`rgba(0, 0, 0, ${clamp((elapsed-edDuration+fadeOut)/fadeOut)})`;ctx.fillRect(0,0,CANVAS_W,CANVAS_H);}
    const bar=clamp(Number(seq.letterbox||0),0,.2)*CANVAS_H;
    if(bar>0){
      const h=bar*easeInOutSine(clamp(elapsed/1.2));  // 黑边从正片画幅缓缓合上
      ctx.fillStyle='#000';ctx.fillRect(0,0,CANVAS_W,h);ctx.fillRect(0,CANVAS_H-h,CANVAS_W,h+1);
    }
    this.drawEdSequenceTitle(ctx,seq.titleCard,elapsed);

    this.drawEdSequenceStaff(ctx,seq.staff,elapsed,edDuration);
    this.drawEdSequenceLyrics(ctx,seq.lyrics,elapsed,bar,items,curIdx,seq.lyricZh||null);

    if(scene.bgmToast){
      const toastStart=timing.start+Number(scene.bgmToast.offset||0),tElapsed=time-toastStart;
      if(tElapsed>=0&&tElapsed<4){
        const p=typeof scene.bgmToast==='string'?{title:scene.bgmToast}:scene.bgmToast;
        const alpha=Math.min(1,tElapsed/.4,(4-tElapsed)/.6);
        ctx.save();ctx.globalAlpha=Math.max(0,alpha);ctx.translate((1-alpha)*100,0);
        panel(ctx,1160,35,710,76,'#edf2f9ed',14);
        labelRows(ctx,'♪ '+(p.title||p.name||'')+(p.work?' — '+p.work:''),1190,85,650,27,'#303c56',1);
        ctx.restore();
      }
    }
    ctx.restore();
    if(project.comparisonLabel){
      ctx.save();ctx.fillStyle='#151b32dd';ctx.fillRect(18,16,Math.min(width-36,1020*width/1920),54*height/1080);
      ctx.fillStyle='white';ctx.font=`${Math.round(25*width/1920)}px "Microsoft YaHei",sans-serif`;
      ctx.fillText(project.comparisonLabel,32*width/1920,50*height/1080);ctx.restore();
    }
  }
  /** 2026-12-09 页游式对话框（ENZA 风格的原创代码绘制，不使用游戏 UI 贴图）：白色半透明框 + 阶梯名牌 + 星芒 + 点线。 */
  drawEnzaCaption(project,line,color,character,local,stillText,scene=null){
    const ctx=this.ctx,style=project.dialogueStyle||{},mode=style.mode||'zh';
    const isP=line.speaker==='producer',isMono=line.monologue===true||line.voiceReverb===true,isYami=line.dialogueTone==='yami';
    const npcName={believer:'信徒',nurse:'护士',anchor:'主播',narrator:'旁白'}[line.speaker];
    const baseName=line.speakerNameZh||character?.nameZh||(isP?'制作人':line.speaker==='president'?'天井努':npcName||line.speaker);
    const name=baseName+(isMono&&line.speaker!=='narrator'&&!/心声|回忆/.test(baseName)?'（心声）':'');
    const accent=isP?'#7fa8d8':(color||'#c3b3f8');
    const {showName,full,left,W,maxTextW,cues,rows,size,lh,bodyH,bottom,top,tabTop}=
      measureEnzaLayout(ctx,project,line,local,stillText,scene,false);
    ctx.save();
    ctx.font='700 33px "Microsoft YaHei","Yu Gothic",sans-serif';
    const nameW=showName?ctx.measureText(name).width:0,tabR=left+Math.max(330,nameW+118),slope=52,R=18;
    // 外形：名牌与正文框一体的路径
    const shape=()=>{ctx.beginPath();
      if(showName){ctx.moveTo(left+R,tabTop);ctx.lineTo(tabR-8,tabTop);ctx.quadraticCurveTo(tabR,tabTop,tabR+6,tabTop+6);ctx.lineTo(tabR+slope-6,top-6);ctx.quadraticCurveTo(tabR+slope,top,tabR+slope+10,top);}
      else{ctx.moveTo(left+R,top);}
      ctx.lineTo(left+W-R,top);ctx.quadraticCurveTo(left+W,top,left+W,top+R);ctx.lineTo(left+W,bottom-R);ctx.quadraticCurveTo(left+W,bottom,left+W-R,bottom);
      ctx.lineTo(left+R,bottom);ctx.quadraticCurveTo(left,bottom,left,bottom-R);
      const y0=showName?tabTop:top;ctx.lineTo(left,y0+R);ctx.quadraticCurveTo(left,y0,left+R,y0);ctx.closePath();};
    const alpha=Number(style.opacity??.9);
    const g=ctx.createLinearGradient(0,tabTop,0,bottom);
    if(isYami){g.addColorStop(0,`rgba(26,8,13,${alpha})`);g.addColorStop(1,`rgba(10,4,7,${alpha})`);}
    else if(isMono){g.addColorStop(0,`rgba(234,239,255,${alpha*.92})`);g.addColorStop(1,`rgba(214,222,247,${alpha*.9})`);}
    else if(isP){g.addColorStop(0,`rgba(242,248,255,${alpha})`);g.addColorStop(1,`rgba(222,235,250,${alpha})`);}
    else{g.addColorStop(0,`rgba(255,255,255,${alpha})`);g.addColorStop(1,`rgba(250,245,251,${alpha})`);}
    const testimony=resolveCardOverlayTestimony(line,local);
    if(testimony?.shakeX)ctx.translate(testimony.shakeX,0);
    ctx.save();shape();ctx.shadowColor='rgba(36,28,64,.28)';ctx.shadowBlur=22;ctx.shadowOffsetY=4;ctx.fillStyle=g;ctx.fill();ctx.restore();
    // 左缘一条细色带（角色色；证词模式加深底色 10% 并换为 6 px 金色竖线）
    ctx.save();shape();ctx.clip();
    if(testimony){ctx.fillStyle='rgba(0,0,0,0.10)';ctx.fillRect(left,tabTop,W,bottom-tabTop);ctx.fillStyle=CARD_UI.gold;ctx.fillRect(left,tabTop,6,bottom-tabTop);}
    else{ctx.fillStyle=accent;ctx.globalAlpha=.85;ctx.fillRect(left,tabTop,7,bottom-tabTop);}
    ctx.restore();
    ctx.save();shape();ctx.lineWidth=2;ctx.strokeStyle=isYami?'rgba(190,24,48,.85)':'rgba(255,255,255,.95)';ctx.stroke();ctx.lineWidth=1;ctx.strokeStyle=accent+'66';ctx.stroke();ctx.restore();
    const star=(cx,cy,r,fill)=>{ctx.beginPath();for(let i=0;i<8;i++){const a=i*Math.PI/4-Math.PI/2,rr=i%2?r*.32:r;ctx.lineTo(cx+Math.cos(a)*rr,cy+Math.sin(a)*rr);}ctx.closePath();ctx.fillStyle=fill;ctx.fill();};
    if(showName){
      star(left+38,tabTop+29,15,accent);star(left+54,tabTop+15,6,accent+'aa');
      ctx.fillStyle=isYami?'#f1e6e4':isMono?'#4b4f7a':'#3a3450';ctx.textBaseline='middle';ctx.fillText(name,left+66,tabTop+31);
      ctx.fillStyle=accent;for(let x=left+24;x<tabR+slope-4;x+=10){ctx.beginPath();ctx.arc(x,top+6,1.9,0,Math.PI*2);ctx.fill();}
    }
    ctx.textBaseline='middle';ctx.textAlign='left';ctx.font=isYami?`800 ${size}px "Noto Serif SC","SimSun",serif`:`600 ${size}px "Microsoft YaHei","Yu Gothic",sans-serif`;ctx.fillStyle=isYami?'#f6ebe7':isMono?'#4a4e78':'#36304a';
    let budget=!full&&project.typewriter&&!stillText&&local<cues.at(-1).end?Math.floor(local*20):Infinity;
    const y0=top+(bodyH-rows.length*lh)/2+lh/2+(showName?4:0);
    const hlTerms=testimony?(mode==='original'?testimony.hlJa:testimony.hlZh):null;
    rows.forEach((row,i)=>{const chars=Array.from(row),display=chars.slice(0,Math.max(0,budget)).join('');budget-=chars.length;if(testimony&&hlTerms?.length)drawCardOverlayTestimonyRow(ctx,display,left+64,y0+i*lh,'left',size,hlTerms,{fillColor:isMono?'#4a4e78':'#36304a',maxWidth:maxTextW});else ctx.fillText(display,left+64,y0+i*lh,maxTextW);});
    // 右下角“下一句”三角，轻微上下浮动
    const bob=stillText?0:Math.sin(local*4.2)*3;ctx.fillStyle=accent;ctx.beginPath();ctx.moveTo(left+W-56,bottom-34+bob);ctx.lineTo(left+W-34,bottom-34+bob);ctx.lineTo(left+W-45,bottom-21+bob);ctx.closePath();ctx.fill();
    if(testimony&&testimony.strikeProgress>=0)drawCardOverlayTestimonyStrike(ctx,left,top,W,bodyH,testimony.strikeProgress);
    ctx.restore();
  }
  async drawGalCaption(project,line,color,character,local,stillText,scene=null){
    const ctx=this.ctx,style=project.dialogueStyle||{},size=Math.max(32,Math.min(100,Number(style.fontSize||64))),lh=size*1.24,mode=style.mode||'zh';
    const showBadge=style.showSpeakerBadge!==false&&scene?.hideSpeakerBadge!==true&&!line.hideSpeaker&&(line.speaker!=='narrator'||!!line.speakerNameZh);
    const isMonologue=line.monologue===true||line.voiceReverb===true,boxAlpha=isMonologue?Math.max(.55,Number(style.opacity??.88)*.90):Number(style.opacity??.88);
    const source=captionAt(line,local,stillText,mode==='original'?'original':'zh'),rows=captionRows(source,style.maxChars),small=Math.round(size*.54);
    ctx.save();ctx.font=`700 ${size}px "Microsoft YaHei","Yu Gothic",sans-serif`;
    const jp=mode==='bilingual'?captionRows(captionAt(line,local,stillText,'original'),20):[],w=Math.min(1768,Math.max(420,...rows.map(r=>ctx.measureText(r).width+64),...jp.map(r=>Array.from(r).length*small+64))),h=rows.length*lh+36+jp.length*small*1.35,left=(1920-w)/2,top=1080-Number(style.bottomMargin??24)-h;
    const testimony=resolveCardOverlayTestimony(line,local);
    if(testimony?.shakeX)ctx.translate(testimony.shakeX,0);
    const g=ctx.createLinearGradient(0,top,0,top+h);g.addColorStop(0,captionColor(color,line.speaker));g.addColorStop(1,'#182136');
    ctx.globalAlpha=boxAlpha;panel(ctx,left,top,w,h,g,22);if(testimony)drawCardOverlayTestimonyBoxDecor(ctx,left,top,w,h,22);ctx.strokeStyle=!showBadge||isMonologue?'#b8d4ff':color;ctx.lineWidth=isMonologue?2.4:2;ctx.stroke();ctx.globalAlpha=1;
    if(showBadge){
      const x=Math.max(76,left),y=top-82,portrait=76,npcName={believer:'信徒',nurse:'护士',anchor:'主播',narrator:'旁白'}[line.speaker],name=(character?.nameZh||line.speakerNameZh||(line.speaker==='producer'?'制作人':line.speaker==='president'?'天井努':npcName||line.speaker))+(line.monologue&&line.monologue!=='False'&&line.speaker!=='narrator'?'（心声）':''),group=character?.group||(npcName||line.speakerNameZh?'':'283 事务所');/* 2026-11-22 路人名牌中文、无事务所组别 */
      ctx.font='700 24px "Microsoft YaHei","Yu Gothic",sans-serif';const nameWidth=ctx.measureText('✦ '+name).width;
      ctx.font='500 15px "Microsoft YaHei","Yu Gothic",sans-serif';const nw=Math.min(400,Math.max(185,nameWidth+52,ctx.measureText(group).width+36));
      ctx.save();panel(ctx,x,y,portrait,portrait,'#24304a',8);ctx.clip();
      const a=this.actors.get(line.speaker);
      let im=null;
      if(line.speakerAvatarUrl)try{
        im=await image(line.speakerAvatarUrl);
        if(im){
          const backing=ctx.createLinearGradient(x,y,x+portrait,y+portrait);backing.addColorStop(0,'#2a2240');backing.addColorStop(1,'#3e325c');
          ctx.fillStyle=backing;ctx.fillRect(x,y,portrait,portrait);
          const pad=4,box=portrait-pad*2,s=Math.min(box/im.width,box/im.height),dw=im.width*s,dh=im.height*s;
          ctx.drawImage(im,x+(portrait-dw)/2,y+(portrait-dh)/2,dw,dh);
        }
      }catch(error){this.onWarning(error.message);}
      if(!im&&character?.avatar)try{im=await image(character.avatar);}catch(error){this.onWarning(error.message);}
      if(im&&!line.speakerAvatarUrl)cover(ctx,im,x,y,portrait,portrait);
      else if(!im){
        const silhouette=this.catalog.silhouettes?.[line.speaker];
        if(silhouette)try{
          im=await image(silhouette.url);
          const backing=ctx.createLinearGradient(x,y,x+portrait,y+portrait);backing.addColorStop(0,'#1e2942');backing.addColorStop(1,'#314264');
          ctx.fillStyle=backing;ctx.fillRect(x,y,portrait,portrait);
          const crop=Math.min(im.width,im.height*.48);ctx.filter='brightness(.45) contrast(.8)';
          ctx.drawImage(im,(im.width-crop)/2,0,crop,crop,x,y,portrait,portrait);
        }catch(error){this.onWarning(error.message);}
        if(!im&&a?.engine?.pose){const r=portraitCrop(a);ctx.drawImage(a.stopFrame??a.canvas,r.x,r.y,r.size,r.size,x,y,portrait,portrait);}
      }
      ctx.restore();
      // 内缩细边和柔光使静态卡面与深色字幕框分离。
      ctx.save();rounded(ctx,x+.75,y+.75,portrait-1.5,portrait-1.5,7.25);ctx.strokeStyle=color||'rgba(255,255,255,.65)';ctx.lineWidth=1.5;ctx.shadowColor='rgba(255,255,255,.35)';ctx.shadowBlur=3;ctx.stroke();ctx.restore();
      panel(ctx,x+82,y+10,nw,62,'rgba(18, 26, 44, 0.62)',8);ctx.strokeStyle='rgba(255, 255, 255, 0.22)';ctx.lineWidth=1;ctx.stroke();
      ctx.fillStyle=color;ctx.beginPath();ctx.moveTo(x+82,y+10);ctx.lineTo(x+92,y+10);ctx.lineTo(x+87,y+72);ctx.lineTo(x+82,y+72);ctx.fill();
      ctx.fillStyle='rgba(255, 255, 255, 0.96)';ctx.font='700 24px "Microsoft YaHei","Yu Gothic",sans-serif';ctx.fillText('✦ '+name,x+102,y+36);
      ctx.font='500 15px "Microsoft YaHei","Yu Gothic",sans-serif';ctx.fillStyle='rgba(220, 230, 248, 0.85)';ctx.fillText(group,x+104,y+58);
    }
    ctx.textAlign='center';ctx.textBaseline='middle';ctx.lineJoin='round';ctx.lineWidth=Math.max(4,size*.095);ctx.strokeStyle='#17151e';ctx.fillStyle='#fff';ctx.font=`700 ${size}px "Microsoft YaHei","Yu Gothic",sans-serif`;
    let budget=project.typewriter&&!stillText?Math.floor(local*20):Infinity;
    const mainTerms=testimony?(mode==='original'?testimony.hlJa:testimony.hlZh):null;
    rows.forEach((row,i)=>{const display=Array.from(row).slice(0,Math.max(0,budget)).join('');budget-=Array.from(row).length;const y=top+18+lh*(i+.5);if(testimony&&mainTerms?.length)drawCardOverlayTestimonyRow(ctx,display,960,y,'center',size,mainTerms,{strokeWidth:Math.max(4,size*.095),strokeColor:'#17151e',fillColor:'#fff'});else{ctx.strokeText(display,960,y);ctx.fillText(display,960,y);}});
    ctx.font=`600 ${small}px "Yu Gothic",sans-serif`;ctx.lineWidth=4;jp.forEach((row,i)=>{const y=top+18+rows.length*lh+small*1.35*(i+.5);if(testimony&&testimony.hlJa.length)drawCardOverlayTestimonyRow(ctx,row,960,y,'center',small,testimony.hlJa,{strokeWidth:4,strokeColor:'#17151e',fillColor:'#fff'});else{ctx.strokeText(row,960,y);ctx.fillText(row,960,y);}});
    if(testimony&&testimony.strikeProgress>=0)drawCardOverlayTestimonyStrike(ctx,left,top,w,h,testimony.strikeProgress);
    ctx.restore();
  }
  async drawCards(scene,line,time,local,timing,toastEvent=null,project=null,extra=null){
    const ctx=this.ctx;let cinemaActive=false;ctx.save();ctx.textBaseline='alphabetic';
    const isNarcissuu=isNarcissuuTheme(project),narcCfg=isNarcissuu?resolveNarcissuuConfig(project):null;
    const cardLineDur=Math.max(0.4,Number(line?.duration||3));
    const cardDim=computeCardOverlayDimAlpha(line,local,cardLineDur);
    if(cardDim>0.001){
      ctx.save();ctx.globalAlpha*=cardDim;ctx.fillStyle=CARD_UI.dim;ctx.fillRect(0,0,CANVAS_W,CANVAS_H);ctx.restore();
    }
    if(line?.card&&typeof line.card==='object'&&line.card.url){
      try{
        const im=await image(line.card.url);
        if(im)drawOverlayCard(ctx,line.card,im,local,cardLineDur,scene,line,extra?.cast||null,extra?.bgPanX||0);
      }catch(error){this.onWarning(error.message);}
    }
    if(line?.trialTitle&&typeof line.trialTitle==='object'){
      drawCardOverlayTrialTitle(ctx,line.trialTitle,local);
    }
    if(line.prop&&!extra?.itemPlan?.active&&(!isNarcissuu||narcCfg.stage.propOverlayEnabled||line.shot?.type==='insert')){
      const p=typeof line.prop==='string'?{url:line.prop}:line.prop;
      const start=Math.max(0,Number(p.start??.15)),lineDur=Math.max(1.2,Number(line.duration||4)),duration=Number(p.duration??2.8);
      const activeDur=p.persist===true?lineDur-start:Math.min(Math.max(.8,duration),Math.max(.8,lineDur-start-.12));
      if(local>=start&&local<start+activeDur){
        const fadeIn=Math.max(.05,Number(p.fadeIn??.28)),fadeOut=Math.max(.05,Number(p.fadeOut??.35));
        const alpha=Math.max(0,Math.min(1,(local-start)/fadeIn,(start+activeDur-local)/fadeOut)),zoomEase=.94+.06*Math.min(1,(local-start)/fadeIn);
        try{const im=await image(p.url),scale=Math.max(.2,Math.min(1.5,Number(p.scale??.66))),w=Math.min(900,620*scale),h=Math.min(560,450*scale),anchor=p.anchor||'auto';
          const cast=scene?.cast||[],left=anchor==='top-left'||anchor==='auto'&&cast.some(c=>Number(c.x??.5)>=.58)&&!cast.some(c=>Number(c.x??.5)<=.42);
          const autoX=anchor==='top-center'?(1920-w)/2:left?56:1920-w-56,autoY=anchor==='top-center'?72:78;
          const x=Math.max(24,Math.min(1896-w,Number(p.x??autoX))),y=Math.max(24,Math.min(700-h,Number(p.y??autoY)));
          ctx.save();ctx.globalAlpha*=alpha;ctx.translate(x+w/2,y+h/2);ctx.scale(zoomEase,zoomEase);ctx.translate(-x-w/2,-y-h/2);
          ctx.save();ctx.shadowColor='#080e22aa';ctx.shadowBlur=24;panel(ctx,x,y,w,h,'#f3f0ec');ctx.shadowBlur=0;rounded(ctx,x+12,y+12,w-24,h-24,12);ctx.clip();const s=Math.min((w-24)/im.width,(h-65)/im.height);ctx.drawImage(im,x+(w-im.width*s)/2,y+12,im.width*s,im.height*s);ctx.restore();if(p.label)labelRows(ctx,p.label,x+24,y+h-20,w-48,26,'#30394d',1);ctx.restore();
        }catch(error){this.onWarning(error.message);}
      }
    }
    if(line.coverCard){drawCoverCard(ctx,line.coverCard,local,Number(line.duration||3));cinemaActive=true;}
    if(line.disclaimerCard){drawDisclaimerCard(ctx,line.disclaimerCard,local);cinemaActive=true;}
    if(line.narrationCard){drawNarrationCard(ctx,line.narrationCard,local,Number(line.duration||3));cinemaActive=true;}
    if(scene.placeTag&&(!isNarcissuu||scene.placeTag.style==='clock_glass')){
      drawPlaceTag(ctx,scene,timing,time);
    }
    if(line.noticeCard){const c=typeof line.noticeCard==='string'?{text:line.noticeCard}:line.noticeCard;panel(ctx,310,100,1300,560,'rgba(241,245,252,.96)',22);labelRows(ctx,c.title||'观前提醒',370,175,1180,44,'#30374e',1);if(c.url)try{const im=await image(c.url);ctx.save();rounded(ctx,370,210,400,390,12);ctx.clip();cover(ctx,im,370,210,400,390);ctx.restore();}catch(error){this.onWarning(error.message);}labelRows(ctx,c.text,c.url?810:370,255,c.url?730:1180,32,'#39435e',8);}
    if(line.phoneChat){const p=typeof line.phoneChat==='string'?{messages:[line.phoneChat]}:Array.isArray(line.phoneChat)?{messages:line.phoneChat}:line.phoneChat;panel(ctx,1170,60,650,620,'#eaf0f9f5',28);labelRows(ctx,p.title||'消息',1210,118,570,30,'#35445d',1);let y=160;for(const m of (p.messages||[]).slice(-5)){const msg=typeof m==='string'?{text:m}:m,rows=wrap(ctx,msg.text||'',420),h=Math.min(3,rows.length)*38+36;if(y+h>650)break;const x=msg.side==='right'?1310:1200;panel(ctx,x,y,470,h,msg.side==='right'?'#b8dec9':'#fff',16);labelRows(ctx,(msg.name?msg.name+'：':'')+(msg.text||''),x+18,y+35,434,25,'#2e3b50',3);y+=h+16;}}
    const toast=toastEvent?.value,elapsed=toastEvent?time-toastEvent.start:0;
    if(toast&&elapsed>=0&&elapsed<4){const p=typeof toast==='string'?{title:toast}:toast,alpha=Math.min(1,elapsed/.4,(4-elapsed)/.6);ctx.save();ctx.globalAlpha=Math.max(0,alpha);ctx.translate((1-alpha)*100,0);panel(ctx,1160,35,710,76,'#edf2f9ed',14);labelRows(ctx,'♪ '+(p.title||p.name||'')+(p.work?' — '+p.work:''),1190,85,650,27,'#303c56',1);ctx.restore();}
    if(scene.edRoll){const ed=scene.edRoll,elapsed=Math.max(0,time-timing.start),url=ed.url||ed.illustration;if(url)try{const im=await image(url);ctx.save();rounded(ctx,60,70,850,940,20);ctx.clip();cover(ctx,im,60,70,850,940);ctx.restore();}catch(error){this.onWarning(error.message);}panel(ctx,960,50,900,970,'#10192ed9',20);ctx.save();ctx.beginPath();ctx.rect(1000,90,820,890);ctx.clip();ctx.font='500 32px "Microsoft YaHei","Yu Gothic",sans-serif';const credits=[...(ed.credits||[]),...(ed.bgm||[]),...(ed.materials||[])].flatMap(v=>typeof v==='string'?v.split('\n'):[v.role&&v.name?v.role+' · '+v.name:JSON.stringify(v)]),rows=credits.flatMap(v=>wrap(ctx,String(v),760)),distance=890+rows.length*56,duration=Number(ed.duration||timing.end-timing.start||30),y=980-elapsed/Math.max(1,duration)*distance;ctx.fillStyle='#f0f3ff';rows.forEach((text,i)=>ctx.fillText(text,1030,y+i*56));ctx.restore();}
    if(isNarcissuu){
      drawNarcissuuLocationBadge(ctx,project,scene,timing,time);
      ctx.restore();
      return false;
    }
    // 行卡仅在本句时间内显示；它生效时优先于同一时刻的场景卡。
    const active=(value,elapsed,limit)=>{
      if(!value)return null;
      const card=typeof value==='string'?{title:value}:value;
      const isCinema = card.style === 'cinema' || (card.style !== 'card' && project?.dialogueStyle?.cinemaChapterCard === true);
      const duration=isCinema?Math.min(Number(card.duration??(timing.backgroundPause||2.7)),limit):Math.min(Number(card.duration??2.4),limit);
      if(!card.title||!Number.isFinite(duration)||elapsed<=0||elapsed>=duration)return null;
      return {card,elapsed,limit,alpha:Math.max(0,Math.min(1,elapsed/.35,(duration-elapsed)/.45))};
    };
    const chapter=active(line.chapterCard,local,Number(line.duration||3))||active(scene.chapterCard,time-timing.start,timing.end-timing.start);
    if(chapter){
      const {card,elapsed,limit}=chapter;
      const isCinema = card.style === 'cinema' || (card.style !== 'card' && project?.dialogueStyle?.cinemaChapterCard === true);
      if(isCinema){
        const duration=Math.min(Number(card.duration??(timing.backgroundPause||2.7)),limit);
        if(elapsed>0&&elapsed<duration){
          cinemaActive=true;
          const bgAlpha=elapsed<.42?smoothstep(elapsed/.42):elapsed>duration-.26?smoothstep((duration-elapsed)/.26):1;
          const textIn=smoothstep((elapsed-.42)/.36),textOut=smoothstep((duration-.26-elapsed)/.26),textAlpha=Math.max(0,Math.min(textIn,textOut));
          const textScale=1+.024*smoothstep(Math.max(0,elapsed-.42)/Math.max(.5,duration-.7));
          ctx.save();ctx.globalAlpha=bgAlpha;ctx.fillStyle='#000000';ctx.fillRect(0,0,1920,1080);
          if(elapsed<.42){const barH=540*smoothstep(elapsed/.34);ctx.fillRect(0,0,1920,barH);ctx.fillRect(0,1080-barH,1920,barH);}
          ctx.globalAlpha=textAlpha;ctx.translate(960,540);ctx.scale(textScale,textScale);ctx.translate(-960,-540);
          if(card.subtitle){
            ctx.font='500 24px "Noto Serif SC","Songti SC","STSong","Yu Mincho",serif';ctx.fillStyle='#aeb8cc';drawSpacedText(ctx,card.subtitle,960,468,10);
            ctx.fillStyle='rgba(255,255,255,0.30)';ctx.fillRect(905,502,110,1);
          }
          ctx.font='600 54px "Noto Serif SC","Songti SC","STSong","Yu Mincho",serif';ctx.fillStyle='#f7f8fc';drawSpacedText(ctx,card.title,960,card.subtitle?556:540,14);ctx.restore();
        }
      }else{
      const {card,alpha}=chapter,coverStage=card.coverStage===true||time<timing.start+timing.backgroundPause;
      const x=230,y=coverStage?390:240,w=1460,h=230;
      ctx.save();ctx.globalAlpha*=alpha;
      if(coverStage){ctx.fillStyle='#0d1526';ctx.fillRect(0,0,1920,1080);}
      const ink=ctx.createLinearGradient(x,y,x+w,y+h);ink.addColorStop(0,'#0d1526e8');ink.addColorStop(1,'#202e46e8');panel(ctx,x,y,w,h,ink,12);
      ctx.strokeStyle='#e2d5aeaa';ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(x+36,y+7);ctx.lineTo(x+w-36,y+7);ctx.moveTo(x+36,y+h-7);ctx.lineTo(x+w-36,y+h-7);ctx.stroke();
      ctx.textAlign='center';ctx.textBaseline='middle';ctx.fillStyle='#dfd5b9';ctx.font='500 25px "Microsoft YaHei","Yu Gothic",sans-serif';ctx.fillText(card.subtitle||'SCENE / TIME',960,y+49);
      ctx.fillStyle='#f6f4ef';ctx.font='700 58px "Microsoft YaHei","Yu Gothic",sans-serif';
      const rows=wrap(ctx,String(card.title),w-120).slice(0,2);rows.forEach((row,i)=>ctx.fillText(row,960,y+126+(i-(rows.length-1)/2)*72));
      ctx.restore();
      }
    }
    ctx.restore();
    return cinemaActive;
  }
  drawReferenceCaption(project,line,color,name,local,stillText){
    const ctx=this.ctx,style=project.dialogueStyle||{},mode=style.mode||'zh',size=Math.max(32,Math.min(100,Number(style.fontSize||64))),lineHeight=size*1.24,paddingX=32,paddingY=18;
    const source=captionAt(line,local,stillText,mode==='original'?'original':'zh');
    const testimony=resolveCardOverlayTestimony(line,local);
    ctx.save();
    if(testimony?.shakeX)ctx.translate(testimony.shakeX,0);
    ctx.font=`700 ${size}px "Microsoft YaHei", "Yu Gothic", sans-serif`;
    const shown=[source],jpShown=[];let measured=ctx.measureText(source).width;
    const smallSize=Math.max(26,Math.round(size*.54));
    const w=Math.min(1768,Math.max(160,measured+paddingX*2)),h=shown.length*lineHeight+jpShown.length*(smallSize*1.3)+paddingY*2,left=(1920-w)/2,top=1080-Number(style.bottomMargin??24)-h;
    ctx.save();ctx.globalAlpha=Number(style.opacity??.95);ctx.fillStyle=/^#[a-f0-9]{6}$/i.test(style.boxColor||'')?style.boxColor:captionColor(color,line.speaker);rounded(ctx,left,top,w,h,20);ctx.fill();if(testimony)drawCardOverlayTestimonyBoxDecor(ctx,left,top,w,h,20);ctx.restore();
    ctx.textAlign='center';ctx.textBaseline='middle';ctx.lineJoin='round';ctx.lineWidth=Math.max(4,size*.095);ctx.strokeStyle='#17151e';ctx.fillStyle='#ffffff';ctx.font=`700 ${size}px "Microsoft YaHei", "Yu Gothic", sans-serif`;
    let budget=project.typewriter&&!stillText?Math.floor(local*20):Infinity;
    const hlTerms=testimony?(mode==='original'?testimony.hlJa:testimony.hlZh):null;
    shown.forEach((row,i)=>{const s=row.slice(0,Math.max(0,budget));budget-=row.length;const y=top+paddingY+lineHeight*(i+.5);if(testimony&&hlTerms?.length)drawCardOverlayTestimonyRow(ctx,s,960,y,'center',size,hlTerms,{strokeWidth:Math.max(4,size*.095),strokeColor:'#17151e',fillColor:'#ffffff'});else{ctx.strokeText(s,960,y);ctx.fillText(s,960,y);}});
    ctx.font=`600 ${smallSize}px "Yu Gothic", sans-serif`;ctx.lineWidth=4;
    jpShown.forEach((row,i)=>{const y=top+paddingY+shown.length*lineHeight+(smallSize*1.3)*(i+.5);if(testimony&&testimony.hlJa.length)drawCardOverlayTestimonyRow(ctx,row,960,y,'center',smallSize,testimony.hlJa,{strokeWidth:4,strokeColor:'#17151e',fillColor:'#ffffff'});else{ctx.strokeText(row,960,y);ctx.fillText(row,960,y);}});
    if(testimony&&testimony.strikeProgress>=0)drawCardOverlayTestimonyStrike(ctx,left,top,w,h,testimony.strikeProgress);
    ctx.restore();
    ctx.textAlign='left';ctx.textBaseline='alphabetic';
  }
  transition(type,progress,options={}){
    const ctx=this.ctx,w=this.canvas.width,h=this.canvas.height,p=Math.min(1,progress),old=this.previousFrame;
    if (cinemaDurations.has(type)) {
      return loadCinemaFx().then(fx => {
        ctx.save();
        ctx.scale(w / CANVAS_W, h / CANVAS_H);
        fx.drawCinemaTransition(ctx, old, type, p);
        ctx.restore();
      });
    }
    ctx.save();
    if(type==='eyelid_open'||type==='clock_wipe'){
      ctx.scale(w/CANVAS_W,h/CANVAS_H);
      if(type==='eyelid_open')drawEyelids(ctx,p);
      else drawClockWipe(ctx,old,options,p);
    }
    else if(type==='dissolve'&&old){ctx.globalAlpha=1-p;ctx.drawImage(old,0,0,w,h);}
    else if(type==='wipe'&&old){ctx.beginPath();ctx.rect(w*p,0,w*(1-p),h);ctx.clip();ctx.drawImage(old,0,0,w,h);}
    else if(type==='slide'&&old){const incoming=document.createElement('canvas');incoming.width=w;incoming.height=h;incoming.getContext('2d').drawImage(this.canvas,0,0);ctx.fillStyle='#17121e';ctx.fillRect(0,0,w,h);ctx.drawImage(old,-w*p,0,w,h);ctx.drawImage(incoming,w*(1-p),0,w,h);}
    else if(type==='pastel_wipe'){
     // N 佬式：圆头粉彩斜带从左上滑入盖满，再向右下滑出揭开新场景
     const cols=['#e7a3b6','#f4d6de','#f5e7a2','#cfe5bf','#c3d9ee','#dcc7e9'],bw=230,ang=-Math.PI*.2;
     if(p<.5&&old)ctx.drawImage(old,0,0,w,h);
     ctx.save();ctx.scale(w/1920,h/1080);ctx.translate(960,540);ctx.rotate(ang);
     const L=3000,n=cols.length,span=(n+2)*bw;
     cols.concat(cols).forEach((c,j)=>{const i=j%n,row=j-n+0.5,yy=row*bw*0.98;const st=(j*0.035);
       const k=Math.max(0,Math.min(1,(p-st*.6)/(1-st)));const e=k<.5?2*k*k:1-Math.pow(-2*k+2,2)/2;
       const x0=-L/2-L+e*2*L,x1=x0+L;ctx.fillStyle=c;ctx.beginPath();ctx.roundRect(Math.max(-L,x0),yy-bw/2,Math.min(L,x1)-Math.max(-L,x0),bw,bw/2);ctx.fill();});
     ctx.restore();
    }
    else if(type==='stripes'){
     // Diagonal pastel bands sweep across: first half covers the old frame, second half
     // uncovers the new one (the reference videos' scene wipe).
     const colors=['#f4c4d4','#fbe2a6','#cfe9c8','#c6dbf3','#e3cff1'],slant=h*.58,span=w+slant,band=span/colors.length*.9;
     if(p<.5&&old)ctx.drawImage(old,0,0,w,h);
     colors.forEach((c,i)=>{
      const k=Math.min(1,Math.max(0,(p<.5?p/.5:(p-.5)/.5)*1.25-i*.06));
      const from=p<.5?-slant:k*span-slant,to=p<.5?k*span-slant+band*(colors.length-i)*.2:span;
      ctx.fillStyle=c;ctx.beginPath();ctx.moveTo(from+slant,0);ctx.lineTo(to+slant,0);ctx.lineTo(to,h);ctx.lineTo(from,h);ctx.closePath();ctx.fill();
     });
    }
    else if(type==='white'){ctx.globalAlpha=1-p;ctx.fillStyle='#fff';ctx.fillRect(0,0,w,h);}
    else{ctx.globalAlpha=1-p;ctx.fillStyle='#17121e';ctx.fillRect(0,0,w,h);}
    ctx.restore();
  }
  async transparentStand(cast) {
    const silhouette=this.catalog.silhouettes?.[cast.character];
    if(silhouette){const im=await image(silhouette.url),canvas=document.createElement('canvas');canvas.width=im.width;canvas.height=im.height;canvas.getContext('2d').drawImage(im,0,0);return canvas.toDataURL('image/png');}
    const actor=await this.actor(cast);
    if(!actor.engine?.pose)throw new Error('立绘尚未加载完成');
    const old=actor.engine.framing;
    try{actor.engine.framing='full';actor.engine.draw(actor.engine.pose,0);return actor.canvas.toDataURL('image/png');}
    finally{actor.engine.framing=old;}
  }
}
