// Narcissuu 主题视觉渲染模块（1920×1080 画布坐标）
import { CHAIN, drawChainPhone } from './chain/chain-phone.js';

const CANVAS_W = 1920;
const CANVAS_H = 1080;
const FONT_FAMILY = '"Noto Sans SC", "Source Han Sans SC", "PingFang SC", "Microsoft YaHei", "Yu Gothic", sans-serif';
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
const smoothstep = (t) => {
  const s = clamp(t);
  return s * s * (3 - 2 * s);
};
const finite = (v, fallback) => (v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v)) ? Number(v) : fallback);

/** 判断当前工程是否启用新 Narcissuu 主题。旧主题（gal_pill/classic/未指定）一律返回 false。 */
export function isNarcissuuTheme(project) {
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

  return {
    format,
    isEnsemble,
    isStory: !isEnsemble,
    caption: {
      mode: style.mode || 'zh',
      showSpeakerBadge: false, // 本主题恒为 false
      fitContent: style.fitContent !== false,
      minWidthPct: finite(style.minWidthPct, isEnsemble ? 0.07 : 0.12),
      maxWidthPct: finite(style.maxWidthPct, isEnsemble ? 0.88 : 0.86),
      bottomMarginPct: finite(style.bottomMarginPct, isEnsemble ? 0.022 : 0.017),
      borderRadiusPx: finite(style.borderRadiusPx, 12),
      bgAlpha: finite(style.bgAlpha, isEnsemble ? 0.80 : 0.84),
      fontSize: clamp(finite(style.fontSize, 46), 28, 72),
      lineHeightRatio: finite(style.lineHeight, 1.35),
      maxLines: Math.max(1, Math.min(3, Math.round(finite(style.maxLines, 2)))),
      maxChars: Math.max(12, Math.min(34, Math.round(finite(style.maxChars, 25)))),
      paddingX: 36,
      producerColor: style.producerColor || (isEnsemble ? '#3A3F47' : '#253664'),
      monologueColor: isEnsemble ? null : (style.monologueColor === null ? null : (style.monologueColor || '#333244')),
      neutralColor: style.neutralColor || (isEnsemble ? '#3A3F47' : '#545158'),
      widthTransitionSec: 0.12,
    },
    monologue: {
      vignetteEnabled: isEnsemble ? mono.vignetteEnabled === true : mono.vignetteEnabled !== false,
      vignetteFadeSec: Math.max(0, finite(mono.vignetteFadeSec, 0.35)),
      fullScreenDimOpacity: 0, // C-01 禁止全屏压暗罩
    },
    stage: {
      defaultFraming: stage.defaultFraming || 'waist',
      headTopMarginPct: clamp(finite(stage.headTopMarginPct, 0.06), 0.02, 0.16),
      maxActors: Math.max(1, Math.min(6, Math.round(finite(stage.maxActors, isEnsemble ? 1 : 6)))),
      producerSilhouette: stage.producerSilhouette !== undefined ? Boolean(stage.producerSilhouette) : !isEnsemble,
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
export function isNarcissuuMonologue(line, cfg) {
  if (!line || !cfg || cfg.isEnsemble) return false;
  if (line.monologue === false) return false;
  return line.monologue === true || line.voiceReverb === true;
}

/** 判断某句是否为纯沉默行（仅包含省略号/句点/空白）。 */
export function isSilentEllipsisText(text) {
  const s = String(text || '').trim().replace(/^[（(]|[）)]$/g, '').trim();
  return s.length > 0 && /^[…\.・·]+$/.test(s);
}

/** 将角色代表色压暗到 HSL 亮度 ≤ 40%、饱和度 × 0.6，返回 { r, g, b }。 */
export function darkenSpeakerColor(hex) {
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
  // 规范要求：HSL 亮度 ≤ 40%、饱和度 × 0.6
  const s2 = clamp(s * 0.6, 0, 1);
  const l2 = l > 0.40
    ? Math.min(0.40, 0.33 + (l - 0.40) * 0.10)
    : clamp(l, 0.18, 0.40);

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
export function resolveNarcissuuPillColor(project, line, catalog) {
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
export function formatNarcissuuText(rawText, isMonologue) {
  const text = String(rawText ?? '');
  if (!isMonologue) return text;
  const trimmed = text.trim();
  if (!trimmed) return text;
  if ((trimmed.startsWith('（') && trimmed.endsWith('）')) || (trimmed.startsWith('(') && trimmed.endsWith(')'))) {
    return trimmed;
  }
  return `（${trimmed}）`;
}

/** 按最大像素宽度与单行最大字数折行（最多 maxLines 行，尽量在标点处断行并避开行首标点）。 */
export function wrapNarcissuuRows(ctx, text, maxWidthPx, maxChars = 25, maxLines = 2) {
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
      // 优先在前几字内找标点自然断点
      let cut = fit;
      for (let i = fit; i >= Math.max(6, fit - 6); i--) {
        if (/[，。！？、；：,.!?;:…—\s]/.test(chars[i - 1])) {
          cut = i;
          break;
        }
      }
      // 避开行首标点禁则
      if (cut < chars.length && NO_LINE_START.test(chars[cut]) && cut > 2) {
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

/** 绘制 Narcissuu 字幕药丸（1920×1080 坐标系）。 */
export function drawNarcissuuCaption(ctx, project, line, catalog, local, stillText, pageInfo) {
  const cfg = resolveNarcissuuConfig(project);
  const c = cfg.caption;
  const isMono = isNarcissuuMonologue(line, cfg);
  const pageText = pageInfo?.text ?? (c.mode === 'original' ? (line.text || '') : (line.translation || line.text || ''));
  if (!String(pageText).trim()) return;

  ctx.save();
  ctx.font = `600 ${c.fontSize}px ${FONT_FAMILY}`;
  const currentMeasure = measurePillWidth(ctx, pageText, cfg, isMono);
  let pillW = currentMeasure.width;

  // 换页时药丸宽度 120 ms ease-out 平滑变化（基于确定性时间，支持 seek/逐帧渲染）
  if (!stillText && pageInfo?.prevText && Number.isFinite(pageInfo.pageStart)) {
    const elapsedInPage = local - pageInfo.pageStart;
    if (elapsedInPage >= 0 && elapsedInPage < c.widthTransitionSec) {
      const prevMeasure = measurePillWidth(ctx, pageInfo.prevText, cfg, Boolean(pageInfo.prevMonologue ?? isMono));
      const k = easeOutCubic(elapsedInPage / c.widthTransitionSec);
      pillW = prevMeasure.width + (currentMeasure.width - prevMeasure.width) * k;
    }
  }

  const rows = currentMeasure.rows;
  const rowCount = rows.length;
  // 规范：fontSize=46 时单行 112px、两行 172px
  const scaleRatio = c.fontSize / 46;
  const pillH = rowCount <= 1
    ? Math.round(112 * scaleRatio)
    : rowCount === 2
      ? Math.round(172 * scaleRatio)
      : Math.round((172 + (rowCount - 2) * 60) * scaleRatio);

  const bottomMarginPx = Math.round(c.bottomMarginPct * CANVAS_H);
  const left = (CANVAS_W - pillW) / 2;
  const top = CANVAS_H - bottomMarginPx - pillH;
  const radius = Math.min(c.borderRadiusPx, pillH / 2, pillW / 2);

  // 药丸底色（无描边外框）
  ctx.fillStyle = resolveNarcissuuPillColor(project, line, catalog);
  ctx.beginPath();
  ctx.roundRect(left, top, pillW, pillH, radius);
  ctx.fill();

  // 文字：白色 #FFFFFF，600 中粗黑体，46px，行距 1.35，无描边，柔阴影 0 0 6px rgba(0,0,0,.35)
  ctx.fillStyle = '#FFFFFF';
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.shadowColor = 'rgba(0, 0, 0, 0.35)';
  ctx.shadowOffsetX = 0;
  ctx.shadowOffsetY = 0;
  ctx.shadowBlur = 6;

  const lineStep = c.fontSize * c.lineHeightRatio;
  const centerY = top + pillH / 2;
  const firstY = centerY - ((rowCount - 1) * lineStep) / 2;
  const maxInnerW = pillW - c.paddingX * 2;
  rows.forEach((row, i) => {
    const w = ctx.measureText(row).width;
    if (w > maxInnerW + 2 && maxInnerW > 40) {
      ctx.fillText(row, CANVAS_W / 2, firstY + i * lineStep, maxInnerW);
    } else {
      ctx.fillText(row, CANVAS_W / 2, firstY + i * lineStep);
    }
  });
  ctx.restore();
}

/** 计算当前时刻的独白边缘暗角淡入淡出系数（0..1），支持跨连续独白句不闪烁。 */
export function resolveMonologueVignetteAlpha(project, scene, timingData, current, time, local) {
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
  const fadeIn = prevContinuous ? 1 : smoothstep(local / fade);
  const fadeOut = nextContinuous ? 1 : smoothstep((dur - local) / fade);
  return clamp(Math.min(fadeIn, fadeOut), 0, 1);
}

/** 绘制独白边缘暗角（仅剧情篇 C-01：左右 12% 宽、上下 8% 高，边缘 alpha 0.20 → 内侧 0，中心不变）。 */
export function drawNarcissuuMonologueVignette(ctx, project, scene, timingData, current, time, local) {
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
export function defaultSlotsForCount(count) {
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
export function resolveNarcissuuCast(project, scene, line, lineIndex, time, timing, baseCast, catalog, phoneLayout) {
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

/** 计算头顶留白偏移量（px@1080p），使人物头顶严格对齐 headTopMarginPct（默认 0.06）。 */
export function resolveNarcissuuHeadroomOffset(engine, member, headTopMarginPct = 0.06) {
  if (!engine?.pose?.bounds) return 0;
  // 若数据显式指定了非 0 的 y 偏移，尊重数据
  if (member?.y !== undefined && member?.y !== null && Number(member.y) !== 0) return 0;
  const framing = engine.framing || 'waist';
  if (framing === 'full') return 0;
  const framingHeight = { knees: 0.85, waist: 0.66, chest: 0.52 }[framing] || 0.66;
  const bounds = engine.pose.bounds;
  const refAspect = engine.referenceAspect || 700 / 1080;
  const viewH = Math.max(bounds.height * framingHeight, (bounds.width * 0.7) / refAspect);
  // StandEngine 中 HEADROOM 固定为 0.03 * bounds.height
  const currentHeadRatio = (bounds.height * 0.03) / Math.max(1e-4, viewH);
  const scale = Number(member?.scale || 1);
  return (headTopMarginPct - currentHeadRatio) * CANVAS_H * scale;
}

/** Narcissuu 镜头解析：不做持续推拉；爆点仅允许 0–1 次瞬时放大 1.28× 或 1.55×（0.18s ease-out）。 */
export function resolveNarcissuuCamera(project, scene, line, local) {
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
        return finite(v.toZoom ?? v.zoom, 1);
      }
      if (v.zoom !== undefined && v.fromZoom === undefined && v.toZoom === undefined) {
        return finite(v.zoom, 1);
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

/** 当数据标记 silhouette: true 但 catalog 未提供外部剪影图片时，程序绘制纯黑日系剪影立绘。 */
export function drawFallbackSilhouette(ctx, member, headTopMarginPct = 0.06) {
  const scale = Number(member?.scale || 1);
  const cx = Number(member?.x ?? 0.5) * CANVAS_W;
  const topY = (Number(member?.y || 0) + headTopMarginPct) * CANVAS_H;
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
export function normalizeNarcissuuTransition(scene, project) {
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
  const duration = clamp(finite(obj.duration, defaults[type] ?? 0.6), 0, 5);
  const text = obj.text || obj.timeText || obj.label || obj.title || '';
  return { type, duration, text, raw: obj };
}

/** 计算 actor_fade 期间当前新场景人物的 alpha 乘子（前 1.0s 隐藏，1.0~1.35s 淡入）。 */
export function resolveActorFadeAlpha(trans, elapsed) {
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
export function drawNarcissuuTransition(ctx, canvas, previousFrame, trans, progress) {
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
      ? smoothstep(p / fadeFrac)
      : p > 1 - fadeFrac
        ? smoothstep((1 - p) / fadeFrac)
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
export function drawNarcissuuLocationBadge(ctx, project, scene, timing, time) {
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

  const delay = Math.max(0, finite(badge.delay, 0.3));
  const fade = Math.max(0.01, finite(badge.fadeSec, 0.3));
  const hold = Math.max(0.1, finite(badge.dur ?? badge.duration, 3.0));
  const totalEnd = delay + fade + hold + fade;
  if (elapsed < delay || elapsed > totalEnd) return;

  let alpha = 1;
  if (elapsed < delay + fade) alpha = (elapsed - delay) / fade;
  else if (elapsed > delay + fade + hold) alpha = 1 - (elapsed - delay - fade - hold) / fade;
  alpha = clamp(alpha, 0, 1);
  if (alpha <= 0.001) return;

  const x = Math.round(finite(badge.x, 0.02) * CANVAS_W);
  const y = Math.round(finite(badge.y, 0.02) * CANVAS_H);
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
export function resolveNarcissuuPhoneLayout(project, phone, hasActors) {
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
export function drawNarcissuuPhone(ctx, bgImage, phone, elapsed, phoneImages, layout, hasSubtitle) {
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
export function filterNarcissuuEffects(project, scene, line, effects) {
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
