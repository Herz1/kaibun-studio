from __future__ import annotations

import argparse
import base64
import copy
import json
from importlib import import_module
from importlib.util import find_spec
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from core import CONFIG, LIBRARY, MOUNTS, OUTPUTS, PROJECTS, ROOT, SOURCE, WORK, asset_path, atomic_json, catalog, characters, compile_script, contained, media_url, probe_audio, read_json, resolve_ffmpeg, run, safe_id, save_project, subtitle, timeline, validate_project
import asset_imports
import review
from speech_runtime import interpreter

JOBS = {}
JOB_LOCK = threading.Lock()
ASSET_LOCK = threading.Lock()
TTS_LOCK = threading.Lock()
EXPORT_LOCK = threading.Lock()


def content_static_path(route):
    """Only these two read-only trees, with resolved path and suffix checks."""
    for prefix, base, suffixes in (
        ('/assets/ui/', ROOT / 'web/assets/ui', {'.png', '.jpg'}),
        ('/vendor/eventviewer/', WORK / 'vendor/eventviewer',
         {'.html', '.js', '.css', '.json', '.atlas', '.png', '.jpg', '.jpeg', '.gif', '.webp', '.svg', '.ttf', '.woff', '.woff2', '.m4a', '.mp3', '.wav', '.mp4', '.txt', '.md'}),
    ):
        if route.startswith(prefix):
            name = unquote(route[len(prefix):])
            if not name or '\\' in name or ':' in name:
                raise ValueError('静态资源路径无效')
            path = contained(base, name)
            if path.suffix.lower() not in suffixes:
                raise ValueError('不允许的静态资源类型')
            return path
    return None


def warm_catalog():
    try:
        catalog()
    except Exception as exc:
        print('素材目录后台预热未完成：' + str(exc), flush=True)


def project_save_conflict(project):
    return review.project_save_conflict(project)


def studio_resources():
    local = CONFIG.get('legacy_projects', {})
    if not local.get('studioResources'):
        return {}
    exported = {item['projectId'] for item in read_json(OUTPUTS/'videos.json', [])
                if (OUTPUTS/item['name']).is_file()}
    available = {'previewProjects': local.get('studioPreviewProjects', [])}
    for kind, entries in local['studioResources'].items():
        for entry in entries:
            if entry.get('project') and entry['project'] not in exported:
                continue
            if entry.get('projectPrefix') and not any(p.startswith(entry['projectPrefix']) for p in exported):
                continue
            path = contained(OUTPUTS, entry['file'])
            if path.suffix == '.html' and path.is_file():
                available[kind] = {'url': media_url('outputs', path.name), 'label': entry['label']}
                break
    return available


def review_speech_job(body, action, progress):
    project = safe_id(body.get('project'))
    by = body.get('by', 'human')
    if action == 'redo':
        lines = body.get('lines')
        if not isinstance(lines, list):
            raise ValueError('需要台词 ID 列表')
        progress('生成与自检候选录音')
        return review.redo(project, [safe_id(line) for line in lines], body.get('takes', 2), by=by)
    progress('采用录音并重组目标句')
    return review.choose(project, safe_id(body.get('line')), str(body.get('file', '')), by=by)


def start_job(label, action):
    identity = uuid.uuid4().hex
    job = {'id': identity, 'label': label, 'status': 'running', 'progress': 0, 'log': [], 'startedAt': time.time()}
    with JOB_LOCK:
        JOBS[identity] = job

    def progress(message, fraction=None):
        job['log'].append(str(message))
        job['log'] = job['log'][-80:]
        if fraction is not None:
            job['progress'] = fraction

    def work():
        try:
            job['result'] = action(progress, identity)
            job['status'], job['progress'] = 'completed', 1
        except Exception as exc:
            job.update(status='failed', error=str(exc))
            progress(str(exc))
            (WORK / 'jobs' / (identity + '.error.txt')).write_text(traceback.format_exc(), 'utf-8')
        finally:
            job['finishedAt'] = time.time()
            atomic_json(WORK / 'jobs' / (identity + '.json'), job)

    threading.Thread(target=work, daemon=True).start()
    return {'jobId': identity}


def export_video(project, options, progress, identity):
    from audio_tools import mix_project, synthesize_project
    import stage_gate
    with EXPORT_LOCK:
        folder = WORK / 'jobs' / identity
        allow = options.get('allowStageIssues')
        gate = stage_gate.enforce(project, folder / 'stage-gate.json', allow)
        validate_project(project)
        available = {o['id'] for o in catalog()['outfits'] if o['available']}
        for scene in project['scenes']:
            for actor in scene.get('cast', []):
                if actor.get('type')=='silhouette': continue
                if actor['outfit'] not in available:
                    raise ValueError('请先下载衣装：' + actor['outfit'])
        if options.get('synthesize'):
            with TTS_LOCK:
                synthesize_project(project, options.get('provider', 'edge'), options.get('speechScope', 'missing'), lambda message, fraction: progress(message, fraction*0.2))
            save_project(project)
        if project.get('performancePlugin') and project.get('ttsProvider') in ('fish','irodori'):
            from performance_plugin import validate_audio
            validate_audio(project)
        entries, total = timeline(project)
        if total <= 0:
            raise ValueError('工程没有可导出的台词')
        width = int(options.get('width', 1920))
        if width not in (1280, 1920):
            raise ValueError('请选择 720p 或 1080p')
        fps = int(options.get('fps', 30))
        if fps not in (15, 24, 30):
            raise ValueError('帧率不支持')
        atomic_json(folder / 'project.json', project)
        atomic_json(folder / 'catalog.json', catalog())
        progress('混合对白、BGM 和音效', 0.23)
        mix_project(project, folder / 'mix.wav')
        filename = project['id'] + '-' + time.strftime('%Y%m%d-%H%M%S') + '-' + identity[:5]
        output = OUTPUTS / (filename + '.mp4')
        command = ['node', str(ROOT / 'render_video.mjs'), '--url', f'http://127.0.0.1:{CONFIG["port"]}/render.html?job={identity}', '--job', str(folder), '--output', str(output), '--width', str(width), '--fps', str(fps), '--duration', str(total), '--playwright', CONFIG['playwright_module'], '--ffmpeg-bin', resolve_ffmpeg()]
        quality=int(options.get('quality',21))
        if quality not in (19,21,24):raise ValueError('请选择有效画质档位')
        command+=['--quality',str(quality),*stage_gate.worker_options(allow)]
        progress('逐帧渲染真实 Spine 演出', 0.25)
        with (folder / 'render.log').open('w', encoding='utf-8') as log:
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=log, text=True, encoding='utf-8', errors='replace', env=os.environ.copy(), cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
            for line in proc.stdout:
                try:
                    item = json.loads(line)
                    progress(item.get('message', ''), 0.25 + item.get('progress', 0) * 0.73)
                except ValueError:
                    progress(line.strip())
            code = proc.wait()
        if code:
            raise ValueError('视频渲染失败：' + (folder / 'render.log').read_text('utf-8')[-1600:])
        (OUTPUTS / (filename + '.srt')).write_text(subtitle(project), 'utf-8-sig')
        atomic_json(OUTPUTS / (filename + '.project.json'), project)
        from video_storage import register,clean_render_pcm,inspect
        if abs(float(inspect(output)['format']['duration'])-total)>.15:raise ValueError('导出时长核验失败，已保留渲染缓存供检查')
        register(project,output)
        clean_render_pcm(folder)
        return {'stageGate': gate, 'url': media_url('outputs', output.name), 'subtitle': media_url('outputs', filename + '.srt'), 'project': media_url('outputs', filename + '.project.json'), 'path': str(output), 'seconds': total, 'bytes': output.stat().st_size}


class Handler(BaseHTTPRequestHandler):
    server_version = 'SC-Studio/1.0'

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def log_message(self, fmt, *args):
        if '/api/job?' not in (args[0] if args else ''):
            print(time.strftime('%H:%M:%S'), fmt % args, flush=True)

    def send_json(self, value, code=200):
        raw = json.dumps(value, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(raw)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        try:
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def allowed_host(self):
        host = self.headers.get('Host', '')
        return host in (f'127.0.0.1:{CONFIG["port"]}', f'localhost:{CONFIG["port"]}')

    def do_GET(self):
        try:
            if not self.allowed_host():
                return self.send_json({'error': '只允许本机访问'}, 403)
            url = urlsplit(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            route = url.path
            if route.startswith('/api/v11/'):
                from kbs.api import dispatch
                return dispatch(self, 'GET', route, query)
            if route == '/api/health':
                return self.send_json({'service':'sc-studio','ready':True,'pid':os.getpid(),'port':CONFIG['port'],'root':str(ROOT)})
            if route == '/api/review/projects':return self.send_json(review.projects())
            if route == '/api/review/table':return self.send_json(review.table(query.get('project')))
            if route == '/api/review/line':return self.send_json(review.line_detail(query.get('project'),query.get('line')))
            if route == '/api/review/log':return self.send_json(review.log(query.get('project'),query.get('since',0)))
            if route == '/api/review/revisions':return self.send_json(review.revisions(query.get('project')))
            if route == '/api/review/precheck':return self.send_json(review.export_precheck(query.get('project')))
            if route == '/api/review/adv':return self.send_json(review.adv_tracks(query.get('project'), int(query.get('scene', '0'))))
            if route == '/api/review/canon':
                import canon_lines
                return self.send_json(canon_lines.search(query.get('character'), query.get('q', ''), 3, similar=True))
            if route == '/api/assets/scan':
                import shared_assets
                return self.send_json(shared_assets.scan())
            if route == '/api/review/file':
                folder=OUTPUTS/'export'/safe_id(query.get('project'))
                return self.send_file(contained(folder,query.get('name','')))
            if route == '/api/catalog': return self.send_json(catalog())
            if route == '/api/videos':return self.send_json([v for v in read_json(OUTPUTS/'videos.json',[]) if (OUTPUTS/v['name']).is_file()])
            if route == '/api/studio-resources': return self.send_json(studio_resources())
            if route == '/api/wardrobe-status': return self.send_json(read_json(WORK / 'wardrobe-sync.json', {}))
            if route == '/api/projects':
                order = {identity: rank for rank, identity in enumerate(
                    CONFIG.get('legacy_projects', {}).get('studioProjectOrder', ()))}
                paths = sorted(PROJECTS.glob('*.json'), key=lambda p: order.get(p.stem, len(order)))
                projects = []
                for path in paths:
                    project = read_json(path)
                    if project is not None:
                        projects.append({'id': path.stem, 'title': project.get('title', path.stem),
                                         'updatedAt': project.get('updatedAt', '')})
                return self.send_json(projects)
            if route == '/api/project':
                return self.send_json(read_json(PROJECTS / (safe_id(query.get('id')) + '.json')))
            if route == '/api/render':
                folder = WORK / 'jobs' / safe_id(query.get('id'))
                return self.send_json({'project': read_json(folder / 'project.json'), 'catalog': read_json(folder / 'catalog.json')})
            if route == '/api/job':
                return self.send_json(JOBS.get(query.get('id')) or read_json(WORK / 'jobs' / (safe_id(query.get('id')) + '.json'), {'status': 'missing'}))
            if route == '/api/character':
                char = safe_id(query.get('id'))
                extra = next((c for c in read_json(LIBRARY / 'public_voices.json', [])
                              if isinstance(c, dict) and c.get('id') == char), None)
                if extra:
                    facts = (f"{extra.get('nameZh', char)}\n\n{extra.get('selectionReason', '')}\n\n"
                             f"公开音色：{extra.get('title', '')}\n{extra.get('sourceUrl', '')}")
                else:
                    if char not in {c['id'] for c in characters()}: raise ValueError('找不到角色')
                    sheet = SOURCE / 'characters/facts' / (char + '.md')
                    facts = sheet.read_text('utf-8')[:24000] if sheet.exists() else ''
                return self.send_json({'facts': facts, 'references': asset_imports.synced_voice_references(char)})
            if route == '/api/status':
                from fish_audio import status as fish_status
                import importlib.util
                health = {'ready': False}
                try:
                    import requests
                    response = requests.get(CONFIG['irodori_url'] + '/health', timeout=1)
                    health = {'ready': response.ok, 'detail': response.json()}
                except Exception: pass
                try:
                    has_ffmpeg = bool(resolve_ffmpeg())
                except FileNotFoundError:
                    has_ffmpeg = False
                return self.send_json({'ffmpeg': has_ffmpeg, 'node': bool(shutil.which('node')), 'edge': bool(importlib.util.find_spec('edge_tts')), 'irodori': health, 'fish': fish_status(), 'root': str(ROOT), 'outputs': str(OUTPUTS), 'source': str(SOURCE), 'irodoriUrl': CONFIG['irodori_url']})
            if route.startswith('/media/'):
                return self.send_file(asset_path(route))
            content_file = content_static_path(route)
            if content_file is not None:
                return self.send_file(content_file)
            if route in ('/engine/StandEngine.js', '/engine/standAnimations.js', '/engine/standFrames.js', '/engine/LICENSE.txt'):
                return self.send_file(ROOT / 'web' / route.lstrip('/'))
            allowed = {'/': 'index.html', '/index.html': 'index.html', '/render.html': 'render.html', '/thumb.html': 'thumb.html', '/app.js': 'app.js', '/stage.js': 'stage.js', '/music.js':'music.js', '/performance.js':'performance.js', '/motion-plan.js':'motion-plan.js', '/stage-motion.js':'stage-motion.js', '/micro-acting.js':'micro-acting.js', '/wardrobe.js':'wardrobe.js', '/style.css': 'style.css', '/review.html':'review.html', '/review.js':'review.js', '/review.css':'review.css', '/review.mock.json':'review.mock.json'}
            allowed.update({'/theme.css': 'theme.css', '/adv-preview.html': 'adv-preview.html',
                            '/adv-preview.js': 'adv-preview.js', '/adv-adapter.js': 'adv-adapter.js'})
            allowed.update({'/director.html': 'director.html', '/director.js': 'director.js', '/director.css': 'director.css'})  # v11 导演台
            for module in ('cinema_fx', 'heist_fx', 'mirai_fx', 'ruby_fx', 'camellia-ed', 'narcissuu-theme'):
                allowed[f'/{module}.js'] = f'{module}.js'
            allowed['/chain/chain-phone.js'] = 'chain/chain-phone.js'  # 2026-11-22 CHAIN 手机（stage.js import）
            if route in allowed:
                return self.send_file(ROOT / 'web' / allowed[route])
            self.send_json({'error': '找不到页面'}, 404)
        except (ValueError, FileNotFoundError, KeyError) as exc:
            self.send_json({'error': str(exc)}, 400)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
        except Exception as exc:
            traceback.print_exc()
            self.send_json({'error': str(exc)}, 500)

    def send_file(self, path):
        if not path.is_file():
            return self.send_json({'error': '素材文件不存在'}, 404)
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        match = re.fullmatch(r'bytes=(\d+)-(\d*)', self.headers.get('Range', ''))
        if match:
            start, end = int(match[1]), min(size-1, int(match[2]) if match[2] else size-1)
            if start > end:
                self.send_response(416); self.send_header('Content-Range', f'bytes */{size}'); self.end_headers(); return
            status = 206
        mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
        if path.suffix == '.js': mime = 'text/javascript; charset=utf-8'
        if path.suffix in ('.srt','.txt','.ffmeta','.md'): mime = 'text/plain; charset=utf-8'
        if path.suffix == '.csv': mime = 'text/csv; charset=utf-8'
        if path.suffix == '.json': mime = 'application/json; charset=utf-8'
        if path.suffix == '.zip': mime = 'application/zip'
        if path.suffix == '.wav': mime = 'audio/wav'
        self.send_response(status)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(end-start+1))
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if status == 206: self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        with path.open('rb') as f:
            f.seek(start)
            remaining = end-start+1
            while remaining > 0:
                chunk = f.read(min(1024*1024, remaining))
                if not chunk: break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def do_POST(self):
        try:
            if not self.allowed_host(): return self.send_json({'error': '只允许本机访问'}, 403)
            origin = self.headers.get('Origin')
            if origin and origin not in (f'http://127.0.0.1:{CONFIG["port"]}', f'http://localhost:{CONFIG["port"]}'):
                return self.send_json({'error': '跨域写入被拒绝'}, 403)
            if not self.headers.get('Content-Type', '').startswith('application/json'):
                return self.send_json({'error': '需要 JSON 请求'}, 415)
            length = int(self.headers.get('Content-Length', '0'))
            if length < 1 or length > 80 * 1024**2: raise ValueError('请求过大（上限 60MB 文件）')
            body = json.loads(self.rfile.read(length))
            route = urlsplit(self.path).path
            if route.startswith('/api/v11/'):
                from kbs.api import dispatch
                return dispatch(self, 'POST', route, body)
            if route in ('/api/canon/index', '/api/canon/fetch'):
                import canon_lines
                if route.endswith('/index'):
                    return self.send_json(start_job('原作台词清单', lambda progress, identity: canon_lines.index()))
                return self.send_json(start_job('原作双语台词', lambda progress, identity: canon_lines.fetch(
                    body.get('character'), body.get('limit', 20), body.get('type'), progress=progress)))
            if route == '/api/assets/import':
                import shared_assets
                files = body.get('files')
                if not isinstance(files, list) or not files or len(files) > 100:
                    raise ValueError('需要 1–100 个本机文件路径')
                return self.send_json([shared_assets.import_asset(path, body.get('kind'), body.get('source'),
                    tags=body.get('tags'), sharer=body.get('sharer', ''), license_note=body.get('license', '')) for path in files])
            if route == '/api/project':
                with review.LOCK:
                    if project_save_conflict(body):return self.send_json({'error':'工程已被审片台或 AI 修改，请刷新页面后再保存'},409)
                    return self.send_json(save_project(body))
            if route == '/api/review/mark':return self.send_json(review.mark(body.get('project'),body.get('line'),body.get('verdict'),body.get('note',''),body.get('by','human')))
            if route == '/api/review/patch':return self.send_json(review.patch(body.get('project'),body.get('line'),body.get('fields'),body.get('by','human'),body.get('note','')))
            if route == '/api/review/finding':
                if body.get('remove'):return self.send_json(review.remove_finding(body.get('project'),body['remove'],body.get('by','human')))
                return self.send_json(review.add_finding(body.get('project'),body.get('severity','warn'),body.get('code','manual'),body.get('message',''),body.get('line'),body.get('scene'),body.get('by','human')))
            if route == '/api/review/check':return self.send_json(review.check(body.get('project'),body.get('by','human')))
            if route == '/api/review/export':return self.send_json(review.export(body.get('project'),body.get('kinds'),body.get('by','human')))
            if route == '/api/review/rollback':return self.send_json(review.rollback(body.get('project'),body.get('revision'),body.get('by','human')))
            if route in ('/api/review/redo','/api/review/choose'):
                action=route.rsplit('/',1)[-1]
                return self.send_json(start_job('审片 · '+action,lambda progress,identity:review_speech_job(body,action,progress)))
            if route == '/api/review/render':
                return self.send_json(start_job('分场预览片',lambda progress,identity:review.render_scenes(body.get('project'),body.get('scenes'),body.get('by','human'),progress,allow_stage_issues=body.get('allowStageIssues'))))
            if route == '/api/caption-plan':
                line=body.get('line')
                if not isinstance(line,dict):raise ValueError('需要一条有效的台词')
                worker=interpreter(ROOT)
                result=run([str(worker),'-B',str(ROOT/'caption_timing_worker.py')],input=json.dumps(line,ensure_ascii=False).encode('utf8'),capture_output=True,timeout=60)
                return self.send_json(json.loads(result.stdout.decode('utf8')))
            if route == '/api/project-copy':
                project = validate_project(body['project'])
                filename = project['id'] + '-' + time.strftime('%Y%m%d-%H%M%S') + '.json'
                atomic_json(OUTPUTS / filename, project)
                return self.send_json({'url': media_url('outputs', filename), 'path': str(OUTPUTS / filename)})
            if route == '/api/audio-info':
                from audio_tools import envelope
                path = asset_path(body['url'])
                duration = probe_audio(path)
                return self.send_json({'audioDuration': duration, 'duration': round(duration + 0.35, 3), 'envelope': envelope(path)})
            if route == '/api/asset-label':
                known = catalog()
                if body.get('id') not in {x['id'] for k in ('backgrounds', 'sounds', 'outfits') for x in known[k]}:
                    raise ValueError('素材不存在')
                name = str(body.get('name', '')).strip()[:200]
                tags = [str(t).strip()[:40] for t in body.get('tags', [])[:20] if str(t).strip()]
                if not name: raise ValueError('请输入素材名称')
                with ASSET_LOCK:
                    labels = read_json(LIBRARY / 'labels.json', {})
                    labels[body['id']] = {'name': name, 'tags': tags}
                    atomic_json(LIBRARY / 'labels.json', labels)
                return self.send_json({'ok': True})
            if route == '/api/import-yaml':
                import yaml
                return self.send_json(yaml.safe_load(body['text']))
            if route == '/api/music-bind':
                reference=next((r for r in read_json(LIBRARY/'music_references.json',[]) if r['id']==body.get('reference')),None)
                item=next((s for s in catalog()['sounds'] if s['id']==body.get('sound') and s['kind']=='bgm' and s.get('available',True)),None)
                if not reference or not item: raise ValueError('请选择有效曲目和本地音乐')
                with ASSET_LOCK:
                    bindings=read_json(LIBRARY/'music_bindings.json',{});bindings[reference['id']]=item['id'];atomic_json(LIBRARY/'music_bindings.json',bindings)
                return self.send_json({'ok':True})
            if route == '/api/sound-download':
                from sound_cache import ensure
                identity=safe_id(body.get('id'))
                return self.send_json(start_job('按需下载配乐／音效',lambda progress,job_id:ensure(identity)))
            if route == '/api/compile': return self.send_json(compile_script(body['text'], body['project']))
            if route == '/api/direct-script':
                from director import make_project
                source = str(body.get('text', ''))
                if len(source) > 1000000: raise ValueError('台本超过 100 万字，请拆分工程')
                identity = 'directed-' + uuid.uuid4().hex[:10]
                target = ROOT / 'inputs/imported' / (identity + '.md')
                target.parent.mkdir(parents=True, exist_ok=True);target.write_text(source, 'utf-8')
                project = make_project(source, identity=identity, include_cover=False)
                project['sourceFileName'] = Path(body.get('name', '导入台本.md')).name
                return self.send_json(save_project(project))
            if route == '/api/speech':
                def speech(progress, _):
                    from audio_tools import synthesize
                    progress('合成台词，首次调用可能需要较长时间')
                    with TTS_LOCK: return synthesize(body['line'], body.get('provider', 'edge'), body.get('voice'), body.get('defaultVoiceCharacter'))
                return self.send_json(start_job('配音', speech))
            if route == '/api/review-speech':
                def review_speech(progress,_):
                    from performance_audio import review_and_repair
                    progress('审查文字、词时间和未写入台本的轻哼；不通过时自动重生成')
                    with TTS_LOCK:return review_and_repair(body['line'],body.get('provider','fish'),body.get('defaultVoiceCharacter'))
                return self.send_json(start_job('语音审查与自动修复',review_speech))
            if route == '/api/speech-plan':
                from audio_tools import speech_plan
                project = validate_project(body['project'])
                return self.send_json({'lines': speech_plan(project, body.get('provider', 'edge'))})
            if route == '/api/speech-annotation':
                from speech_annotation import annotate
                return self.send_json(annotate(body['line']))
            if route == '/api/performance-plan':
                from performance_plugin import analyze
                return self.send_json(analyze(body['line'],body.get('provider','fish')))
            if route == '/api/preflight-project':
                from speech_preflight import preflight_project
                project=copy.deepcopy(validate_project(body['project']))
                report=preflight_project(project,body.get('provider'))
                return self.send_json({'project':project,'report':report})
            if route == '/api/speech-project':
                project = copy.deepcopy(validate_project(body['project']))
                def batch_speech(progress, identity):
                    from audio_tools import synthesize_project
                    with TTS_LOCK:
                        result = synthesize_project(project, body.get('provider', 'edge'), body.get('scope', 'changed'), progress)
                    atomic_json(WORK / 'jobs' / identity / 'speech-project.json', project)
                    return result
                return self.send_json(start_job('批量配音', batch_speech))
            if route == '/api/export':
                project = copy.deepcopy(validate_project(body['project']))
                save_project(project)
                return self.send_json(start_job('导出 MP4', lambda progress, identity: export_video(project, body.get('options', {}), progress, identity)))
            if route == '/api/sync':
                def sync(progress, _):
                    import sync_assets
                    with ASSET_LOCK:
                        kind = body.get('kind')
                        if kind == 'backgrounds': return {'count': sync_assets.sync_backgrounds(min(100, int(body.get('limit', 24))), progress)}
                        if kind == 'outfits': return {'count': sync_assets.sync_outfit_index(progress)}
                        if kind == 'outfits-all':
                            state = read_json(WORK / 'wardrobe-sync.json', {})
                            if state.get('running'): raise ValueError('衣装全量下载已在进行中，请查看素材库进度')
                            if find_spec('bulk_assets') is None:
                                raise ValueError('当前安装不提供衣装全量同步；请导入本机已有衣装或逐项同步')
                            import_module('bulk_assets').main(4)
                            return read_json(WORK / 'wardrobe-sync.json', {})
                        if kind == 'sounds': return {'count': sync_assets.sync_sounds(progress=progress)}
                        if kind == 'outfit': return sync_assets.download_outfit(body['id'], progress)
                        if kind == 'references': return sync_assets.sync_references([safe_id(body['id'])] if body.get('id') else None, min(120, int(body.get('seconds', 35))), progress)
                        raise ValueError('同步类型无效')
                return self.send_json(start_job('同步素材', sync))
            if route == '/api/import':
                raw = base64.b64decode(body['data'], validate=True)
                item = asset_imports.import_bytes(raw, body['name'], body.get('kind'),
                    tags=body.get('tags'), character=body.get('character'), category=body.get('category'))
                return self.send_json(item)
            if route in ('/api/voice-ref/delete', '/api/voice-ref/move', '/api/voice-ref/clear', '/api/import/delete'):
                with ASSET_LOCK:
                    if route == '/api/import/delete':
                        result = asset_imports.delete_import(body['id'])
                    elif route == '/api/voice-ref/move':
                        result = asset_imports.reassign_voice_import(body['id'], body['character'])
                    elif route == '/api/voice-ref/clear':
                        result = asset_imports.clear_voice_references(body['character'], body.get('scope', 'imported'))
                    elif body.get('kind', 'imported') == 'imported':
                        result = asset_imports.delete_import(body['id'], voice_only=True)
                    elif body.get('kind') == 'synced':
                        result = asset_imports.delete_synced_voice_reference(body['character'], body['file'])
                    else:
                        raise ValueError('参考音频类型无效')
                return self.send_json(result)
            if route == '/api/frame':
                raw = base64.b64decode(body['data'], validate=True)
                if not raw.startswith(b'\x89PNG\r\n\x1a\n'): raise ValueError('截图格式无效')
                filename = 'frame-' + time.strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:5] + '.png'
                (OUTPUTS / filename).write_bytes(raw)
                return self.send_json({'url': media_url('outputs', filename), 'path': str(OUTPUTS / filename)})
            self.send_json({'error': '找不到操作'}, 404)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): pass
        except (ValueError, KeyError, FileNotFoundError) as exc:
            self.send_json({'error': str(exc), **({'issues': exc.issues} if hasattr(exc, 'issues') else {})}, 400)
        except Exception as exc:
            traceback.print_exc()
            self.send_json({'error': str(exc)}, 500)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=CONFIG['port'])
    args = parser.parse_args()
    CONFIG['port'] = args.port
    print(f'SC 怪文书制作台 http://127.0.0.1:{args.port}\n工程：{PROJECTS}\n交付：{OUTPUTS}', flush=True)
    threading.Thread(target=warm_catalog, name='catalog-warmup', daemon=True).start()
    ThreadingHTTPServer(('127.0.0.1', args.port), Handler).serve_forever()


if __name__ == '__main__': main()
