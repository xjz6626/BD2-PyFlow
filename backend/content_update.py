"""Durable local data deployment, completed only after a healthy new process."""
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import runtime_content as runtime

PENDING = {'armed', 'restarting', 'verifying', 'rolling_back'}


def now():
    return datetime.now().astimezone().isoformat()


def record_path():
    return runtime.STORE / 'deployment.private.json'


def write(path, value):
    from durable_file import replace_file
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    replace_file(temporary, path)


def read():
    path = record_path()
    return json.loads(path.read_text('utf-8')) if path.is_file() else None


def public_status(history=None):
    value = read()
    if not value or history is not None and Path(value['history']).resolve() != Path(history).resolve():
        return None
    keys = ('id', 'job_id', 'stage', 'candidate', 'started_at', 'finished_at',
            'validation', 'error', 'rollback_loaded', 'app_version', 'bundle_version')
    return {**{k: value[k] for k in keys if k in value}, 'pending': value['stage'] in PENDING}


def ensure_available(server):
    if not server:
        raise ValueError('当前服务没有配置自动重启入口；请通过 start-webui.ps1 或 restart-webui.cmd 启动服务。')
    if server['listen_host'] not in ('0.0.0.0', '127.0.0.1'):
        raise ValueError('当前监听地址尚不支持自动重启，请使用 0.0.0.0 或 127.0.0.1。')
    if not shutil.which('pwsh') or not (runtime.ROOT/'restart-webui.ps1').is_file():
        raise ValueError('自动重启工具不完整；当前数据未切换。')
    if (read() or {}).get('stage') in PENDING:
        raise ValueError('上一项版本切换尚未完成，请等待加载核对结果。')


def restore_pointer(expected, previous):
    if runtime.read_pointer() != expected:
        raise ValueError('数据指针已被其他操作改变，保留较新的选择，不覆盖。')
    if previous is None:
        runtime.POINTER.unlink(missing_ok=True)
    else:
        write(runtime.POINTER, previous)


def arm(*, job_id, history, server, previous, validation):
    """Launch a detached observer before releasing the executor for restart."""
    target = runtime.read_pointer()
    candidate = (target or {}).get('candidate')
    manifest = runtime.verify_bundle(candidate, target.get('manifest_sha256'))[1] if candidate else {}
    value = dict(schema=1, id=job_id, job_id=job_id, history=str(Path(history).resolve()),
                 stage='armed', candidate=candidate, target_pointer=target,
                 previous_pointer=previous, server=dict(server), started_at=now(),
                 app_version=manifest.get('app_version'), bundle_version=manifest.get('bundle_version'),
                 manifest_sha256=(target or {}).get('manifest_sha256'),
                 validation=validation, mutation_requests_sent=0)
    write(record_path(), value)
    log = runtime.STORE/'deployment-logs'/f'{job_id}.private.log'
    log.parent.mkdir(parents=True, exist_ok=True)
    flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == 'nt' else 0
    try:
        with log.open('ab') as output:
            subprocess.Popen([sys.executable, '-X', 'utf8', str(runtime.ROOT/'tools/apply_content_update.py'),
                              '--request', job_id], cwd=runtime.ROOT, stdin=subprocess.DEVNULL,
                             stdout=output, stderr=subprocess.STDOUT, creationflags=flags,
                             start_new_session=os.name != 'nt', close_fds=True)
    except Exception:
        restore_pointer(target, previous)
        value.update(stage='failed', finished_at=now(), error='自动重启进程未能启动，已撤销本次数据切换。',
                     validation='自动重启进程未能启动，已撤销本次数据切换。')
        write(record_path(), value)
        raise ValueError(value['error']) from None
    return value


def release(ident):
    value = read()
    if not value or value['id'] != ident or value['stage'] != 'armed':
        raise ValueError('自动更新交接记录不匹配。')
    value.update(stage='restarting', validation='校验通过，已切换数据；正在自动重启并核对新版加载。')
    write(record_path(), value)


def loaded(meta, state, pointer):
    target = (pointer or {}).get('candidate')
    content = meta.get('loaded_content', {})
    return (meta.get('source_changed') is False and content.get('candidate') == target
            and content.get('manifest_sha256') == (pointer or {}).get('manifest_sha256')
            and state.get('content_adapter', {}).get('active') == target
            and state.get('content_adapter', {}).get('restart_required') is False)


def run_worker(ident):
    """Fixed local request only; no gameplay, login, browser paths or shell input."""
    import requests
    if not isinstance(ident, str) or runtime.IDENT.fullmatch(ident) is None:
        raise ValueError('无效更新交接编号。')
    value = read()
    if not value or value['id'] != ident:
        raise ValueError('更新交接记录不匹配。')
    server = value['server']
    session = requests.Session()
    session.trust_env = False
    url = f"http://127.0.0.1:{int(server['port'])}"

    def observe():
        meta = session.get(url+'/api/meta', timeout=8); meta.raise_for_status()
        state = session.get(url+'/api/state', timeout=8); state.raise_for_status()
        return meta.json(), state.json()

    def save(**changes):
        nonlocal value
        current = read()
        if not current or current['id'] != ident:
            raise ValueError('更新交接已被替换，停止处理。')
        value = {**current, **changes}
        write(record_path(), value)

    def restart():
        # Windows launchers can retain inherited pipe handles after pwsh exits.
        # A file allows waiting for the script itself without waiting for the
        # long-running service to close an inherited stdout pipe.
        log = runtime.STORE/'deployment-logs'/f'{ident}.restart.private.log'
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open('ab') as output:
            result = subprocess.run([shutil.which('pwsh'), '-NoProfile', '-ExecutionPolicy', 'Bypass',
                '-File', str(runtime.ROOT/'restart-webui.ps1'), '-Port', str(server['port']),
                '-ListenAddress', server['listen_host'], '-TimeoutSeconds', '90',
                '-ExpectedProcessId', str(server['process_id'])], cwd=runtime.ROOT,
                stdout=output, stderr=subprocess.STDOUT, timeout=240)
        if result.returncode:
            raise ValueError('自动重启服务未通过检查。')

    def verify(pointer, *, require_new=True):
        deadline = time.monotonic()+60
        while time.monotonic() < deadline:
            try:
                meta, state = observe()
                if loaded(meta, state, pointer) and (not require_new or meta.get('service_instance') != server['instance']):
                    return meta, state
            except (requests.RequestException, ValueError):
                pass
            time.sleep(0.5)
        raise ValueError('服务启动后未能确认目标数据完整加载。')

    try:
        deadline = time.monotonic()+45
        while True:
            current = read()
            if not current or current['id'] != ident or current['stage'] not in PENDING:
                return
            if current['stage'] == 'restarting':
                break
            if time.monotonic() > deadline:
                raise ValueError('更新任务未完成自动重启交接。')
            time.sleep(0.2)
        meta, state = observe()
        if meta.get('service_instance') != server['instance']:
            verify(value['target_pointer'])  # An explicit manual restart may have finished it.
        else:
            if state.get('active') or state.get('background_active'):
                raise ValueError('服务仍有执行中的任务，未停止该进程。')
            restart()
            save(stage='verifying', validation='服务已重启，正在核对新版数据与加载状态。')
            verify(value['target_pointer'])
        save(stage='succeeded', finished_at=now(), validation='版本更新完成：新版数据已启用、服务已自动重启并通过加载核对。')
    except Exception as exc:
        # Keep diagnostics private; the UI receives an authored explanation only.
        print(type(exc).__name__+': '+str(exc), flush=True)
        rollback_loaded = False
        try:
            save(stage='rolling_back', validation='新版加载未完成，正在自动恢复更新前的数据。')
            restore_pointer(value['target_pointer'], value['previous_pointer'])
            try:
                meta, state = observe()
                if loaded(meta, state, value['previous_pointer']):
                    rollback_loaded = True
                else:
                    server['process_id'] = meta.get('process_id', server['process_id'])
            except requests.RequestException:
                pass
            if not rollback_loaded:
                restart()
                verify(value['previous_pointer'], require_new=False)
                rollback_loaded = True
        except Exception as rollback_error:
            print('Rollback '+type(rollback_error).__name__+': '+str(rollback_error), flush=True)
        message = ('版本更新未完成，已自动恢复更新前的数据和服务；请查看更新记录。' if rollback_loaded else
                   '版本更新未完成，自动恢复尚未确认；请查看更新记录与本地重启日志，勿重复执行游戏操作。')
        save(stage='failed', finished_at=now(), error=message, validation=message, rollback_loaded=rollback_loaded)
    finally:
        session.close()
