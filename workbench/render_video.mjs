import { fileURLToPath, pathToFileURL } from 'node:url';
import { randomUUID } from 'node:crypto';
import { spawn, spawnSync } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { once } from 'node:events';

// 解析命令行参数（支持开关型 flag 如 --no-webcodecs 以及键值型参数）
const rawArgs = process.argv.slice(2);
const args = {};
for (let i = 0; i < rawArgs.length; i++) {
  const token = rawArgs[i];
  if (!token.startsWith('--')) continue;
  const key = token.slice(2);
  const next = rawArgs[i + 1];
  if (next === undefined || next.startsWith('--')) {
    args[key] = true;
  } else {
    args[key] = next;
    i++;
  }
}

const gateScript = fileURLToPath(new URL('./stage_gate.py', import.meta.url));
const gateArgs = ['-B', gateScript, args.job];
if (args['allow-stage-issues'] !== undefined) gateArgs.push('--allow-stage-issues', String(args['allow-stage-issues']));
const gate = spawnSync(args['stage-python'] || 'python', gateArgs, { stdio: 'inherit', windowsHide: true });
if (gate.error) throw gate.error;
if (gate.status !== 0) process.exit(gate.status || 1);

const { chromium } = await import(pathToFileURL(args.playwright).href);
const config = JSON.parse(fs.readFileSync(new URL('./config.json', import.meta.url), 'utf8'));
const localConfig = new URL('./config.local.json', import.meta.url);
if (fs.existsSync(localConfig)) Object.assign(config, JSON.parse(fs.readFileSync(localConfig, 'utf8')));

const width = Number(args.width || 1920);
const height = Math.round(width * 9 / 16);
const fps = Number(args.fps || 30);
const startFrame = Math.max(0, Number(args['start-frame'] || 0));
const duration = Number(args.duration || 0);
const frames = args['frame-count'] ? Math.max(1, Number(args['frame-count'])) : Math.ceil(duration * fps);
const chunkDuration = frames / fps;
const audioOffset = args['audio-offset'] !== undefined ? Number(args['audio-offset']) : startFrame / fps;
const chunkLabel = String(args['chunk-label'] || 'full');

const quality = Math.max(16, Math.min(28, Number(args.crf || args.quality || config.export_crf || 20)));
const preset = String(args.preset || 'veryfast');
const jpegQuality = Math.max(0.6, Math.min(0.98, Number(args['jpeg-quality'] || 0.90)));
const codecMode = String(args.codec || 'libx264');
const ffmpegBin = String(args['ffmpeg-bin'] || process.env.SC_FFMPEG || 'ffmpeg');
const useWebCodecs = Boolean(args['use-webcodecs']);
const disableWebCodecs = Boolean(args['no-webcodecs']) || (!useWebCodecs && (args['start-frame'] !== undefined || args['frame-count'] !== undefined));
const progressJsonPath = args['progress-json'] ? String(args['progress-json']) : '';

function writeProgressJson(payload) {
  if (!progressJsonPath) return;
  try {
    const tmp = `${progressJsonPath}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(payload), 'utf8');
    fs.renameSync(tmp, progressJsonPath);
  } catch {}
}

const gpuBackend = config.render_backend || 'd3d11';
const browser = await chromium.launch({
  headless: true,
  executablePath: config.browser_executable || undefined,
  args: [
    `--use-angle=${gpuBackend}`,
    '--disable-gpu-shader-disk-cache',
    '--disable-dev-shm-usage',
    ...(gpuBackend === 'swiftshader' ? ['--enable-unsafe-swiftshader'] : []),
  ],
  downloadsPath: path.join(args.job, 'downloads'),
});

const videoTemp = path.join(path.dirname(args.output), `.render-${randomUUID()}.mp4`);
let missingBackground;
function checkBackground() {
  if (missingBackground) throw new Error(missingBackground);
}
let encoder = null;
let stderrFd = null;
let page = null;

try {
  page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 1 });
  page.on('console', message => {
    if (message.text().startsWith('STAGE_BG_MISSING ')) {
      missingBackground = message.text();
      console.error(missingBackground);
    }
  });
  page.on('pageerror', error => console.error(`[${chunkLabel}] pageerror:`, error));
  await page.goto(args.url, { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.waitForFunction(() => window.renderReady || window.renderError, null, { timeout: 90000 });
  const initErr = await page.evaluate(() => window.renderError);
  checkBackground();
  if (initErr) throw new Error(initErr);

  const lossless = !disableWebCodecs && config.export_frame_format === 'png';
  const fast = !disableWebCodecs && config.export_encoder !== 'software' && !lossless && await page.evaluate(async ({ width, height, fps, startFrame }) => {
    if (typeof VideoEncoder === 'undefined') return false;
    const setup = { codec: 'avc1.640028', width, height, framerate: fps, bitrate: width >= 1920 ? 8000000 : 3500000, hardwareAcceleration: 'prefer-hardware', latencyMode: 'realtime', avc: { format: 'annexb' } };
    if (!(await VideoEncoder.isConfigSupported(setup)).supported) return false;
    let chunks = [], failure;
    const enc = new VideoEncoder({ output(chunk) { const bytes = new Uint8Array(chunk.byteLength); chunk.copyTo(bytes); chunks.push(bytes); }, error(err) { failure = err.message; } });
    enc.configure(setup);
    window.encodeBatch = async (start, count) => {
      for (let i = start; i < start + count; i++) {
        if (failure) throw new Error(failure);
        const localIdx = i - startFrame;
        await window.renderAt(i / fps, width, height);
        const frame = new VideoFrame(document.querySelector('canvas'), { timestamp: Math.round(localIdx * 1000000 / fps), duration: Math.round(1000000 / fps) });
        enc.encode(frame, { keyFrame: localIdx % (fps * 2) === 0 });
        frame.close();
        while (enc.encodeQueueSize > 8) { if (failure) throw new Error(failure); await new Promise(r => setTimeout(r, 1)); }
      }
      await enc.flush();
      if (failure) throw new Error(failure);
      const blob = new Blob(chunks); chunks = [];
      return await new Promise((resolve, reject) => { const reader = new FileReader(); reader.onload = () => resolve(reader.result.split(',')[1]); reader.onerror = reject; reader.readAsDataURL(blob); });
    };
    window.finishEncoding = () => enc.close();
    return true;
  }, { width, height, fps, startFrame });

  const renderMode = fast ? 'webcodecs-hw-copy' : (codecMode === 'nvenc' ? `image2pipe-nvenc-${preset}` : `image2pipe-x264-${preset}`);
  const videoInput = fast
    ? ['-thread_queue_size', '64', '-r', String(fps), '-fflags', '+genpts', '-f', 'h264', '-i', 'pipe:0']
    : ['-thread_queue_size', '64', '-f', 'image2pipe', '-framerate', String(fps), '-vcodec', lossless ? 'png' : 'mjpeg', '-i', 'pipe:0'];

  const videoCodec = fast
    ? ['-c:v', 'copy', '-video_track_timescale', '30000']
    : (codecMode === 'nvenc'
      ? ['-c:v', 'h264_nvenc', '-preset', preset, '-profile:v', 'high', '-rc', 'vbr', '-cq', String(quality), '-b:v', '0', '-pix_fmt', 'yuv420p', '-r', String(fps), '-g', String(fps * 2), '-video_track_timescale', '30000']
      : ['-c:v', 'libx264', '-preset', preset, '-profile:v', 'high', '-crf', String(quality), '-pix_fmt', 'yuv420p', '-r', String(fps), '-g', String(fps * 2), '-video_track_timescale', '30000']);

  const audioInput = audioOffset > 0
    ? ['-ss', audioOffset.toFixed(6), '-t', chunkDuration.toFixed(6), '-i', path.join(args.job, 'mix.wav')]
    : ['-t', chunkDuration.toFixed(6), '-i', path.join(args.job, 'mix.wav')];

  const chapterInput = args.metadata ? ['-f', 'ffmetadata', '-i', args.metadata] : [];
  const chapterMap = args.metadata ? ['-map_chapters', '2', '-map_metadata', '2'] : [];

  // 将 FFmpeg stderr 直接重定向至独立日志文件句柄，物理层面杜绝 stderr pipe 缓冲写满死锁
  const ffLogPath = String(args['ffmpeg-log'] || path.join(args.job, `ffmpeg_${chunkLabel.replace(/[^a-zA-Z0-9_-]/g, '_')}.log`));
  fs.mkdirSync(path.dirname(ffLogPath), { recursive: true });
  stderrFd = fs.openSync(ffLogPath, 'w');

  const ffArgs = [
    '-y', '-v', 'warning',
    ...videoInput,
    ...audioInput,
    ...chapterInput,
    '-map', '0:v:0', '-map', '1:a:0',
    ...chapterMap,
    ...videoCodec,
    '-c:a', 'aac', '-b:a', '128k', '-ar', '48000', '-ac', '2',
    '-t', chunkDuration.toFixed(6),
    '-movflags', '+faststart',
    videoTemp,
  ];

  encoder = spawn(ffmpegBin, ffArgs, { stdio: ['pipe', 'ignore', stderrFd], windowsHide: true });

  let writeError = null;
  encoder.stdin.on('error', e => { writeError = e; });
  const finish = new Promise((resolve, reject) => {
    encoder.on('error', reject);
    encoder.on('close', code => {
      if (code === 0) return resolve();
      let tail = '';
      try { tail = fs.readFileSync(ffLogPath, 'utf8').slice(-800); } catch {}
      reject(new Error(`ffmpeg exited ${code}: ${tail}`));
    });
  });
  finish.catch(() => {});

  const startedAt = Date.now();
  for (let i = 0; i < frames; i += fast ? fps : 1) {
    if (writeError) throw writeError;
    const count = fast ? Math.min(fps, frames - i) : 1;
    const globalFrame = startFrame + i;
    const data = fast
      ? await page.evaluate(({ start, count }) => window.encodeBatch(start, count), { start: globalFrame, count })
      : await page.evaluate(async ({ t, width, height, lossless, jpegQuality }) => {
          await window.renderAt(t, width, height);
          const canvas = document.querySelector('canvas');
          return canvas.toDataURL(lossless ? 'image/png' : 'image/jpeg', jpegQuality).split(',')[1];
        }, { t: globalFrame / fps, width, height, lossless, jpegQuality });

    checkBackground();
    const buf = Buffer.from(data, 'base64');
    if (!encoder.stdin.write(buf)) {
      await once(encoder.stdin, 'drain');
    }

    const done = i + count;
    if (done % 30 === 0 || done === frames) {
      const elapsedSec = Math.max(0.001, (Date.now() - startedAt) / 1000);
      const curFps = Number((done / elapsedSec).toFixed(1));
      const pct = Number(((done / frames) * 100).toFixed(1));
      writeProgressJson({
        label: chunkLabel,
        done,
        frames,
        pct,
        fps: curFps,
        elapsed: Number(elapsedSec.toFixed(1)),
        mode: renderMode,
        updatedAt: new Date().toISOString(),
      });
      process.stdout.write(`[${chunkLabel}] ${done}/${frames} 帧 (${pct.toFixed(1)}%) | ${curFps.toFixed(1)} fps | ${renderMode} | elapsed ${elapsedSec.toFixed(1)}s\n`);
    }
  }

  if (fast) await page.evaluate(() => window.finishEncoding());
  encoder.stdin.end();
  await finish;
  checkBackground();
  fs.renameSync(videoTemp, args.output);
} catch (error) {
  try { encoder?.kill('SIGKILL'); } catch {}
  console.error(`[${chunkLabel}] FAILED:`, error.stack || error);
  process.exitCode = 1;
} finally {
  if (page) { try { await page.close(); } catch {} }
  try { await browser.close(); } catch {}
  fs.rmSync(videoTemp, { force: true, maxRetries: 3, retryDelay: 100 });
  if (stderrFd !== null) { try { fs.closeSync(stderrFd); } catch {} }
}
