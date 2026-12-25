"""OCS harness 统一工具调用入口。Python 3.6+。

call() 按 ToolSpec 校验参数和权限，带超时、互斥和重试地运行工具，总是返回同一种回报结构：
  成功 {"ok": true,  "tool", "version", "result", "meta"}
  失败 {"ok": false, "tool", "error": {"code", "stage", "message", "retryable", "detail"}, "meta"}
scheduler_tools() 产出可直接传给 Scheduler(path, tools=...) 的映射。
"""
import hashlib
import importlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

try:
    from . import registry as reg_mod
except ImportError:  # 作为脚本目录直接导入时
    import registry as reg_mod
PERM, validate = reg_mod.PERM, reg_mod.validate

LOCKS = Path(tempfile.gettempdir()) / 'ocs-tool-locks'
NODE = Path.home() / '.cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe'


class ToolError(ValueError):
    """带错误码的失败。继承 ValueError，调度器按普通核算失败处理。"""
    def __init__(self, code, message, detail=None):
        ValueError.__init__(self, '[{}] {}'.format(code, message))
        self.code, self.message, self.detail = code, message, detail or {}


def error_info(registry, e):
    row = next(x for x in registry.rules['errors'] if x['code'] == e.code)
    return dict(code=e.code, stage=row['stage'], message=e.message, retryable=row['retryable'], detail=e.detail)


# 权限、阶段、模组 ----------------------------------------------------------
def authorize(registry, spec, context):
    """context 字段：role、level、permission、approval、segment 或 sop（可带 sop_table）、module、rules。
    只读和计算工具可不带 context；改状态的工具必须说明调用方角色和对局权限。"""
    ctx = context or {}
    perms = spec['permissions']
    guarded = spec['side_effect'] in ('plan_write', 'execute')
    role = ctx.get('role')
    if guarded and not role:
        raise ToolError('E_PERMISSION', '{} 级别的工具必须在 context.role 说明调用方'.format(spec['side_effect']),
                        dict(reason='role_missing'))
    if role and role not in perms['roles']:
        raise ToolError('E_PERMISSION', '角色 {} 不在该工具的权限表内'.format(role),
                        dict(reason='role', allowed=perms['roles']))
    if ctx.get('level') and perms['levels'] != '*' and ctx['level'] not in perms['levels']:
        raise ToolError('E_PERMISSION', '层级 {} 不能调用该工具'.format(ctx['level']),
                        dict(reason='level', allowed=perms['levels']))
    need = perms['min_permission']
    if need != 'none':
        have = ctx.get('permission')
        if have not in PERM or PERM.index(have) < PERM.index(need):
            raise ToolError('E_PERMISSION', '需要对局权限 {}，当前为 {}'.format(need, have),
                            dict(reason='permission', required=need, have=have))
    if perms['approval'] == 'player' and not str(ctx.get('approval') or '').strip():
        raise ToolError('E_PERMISSION', '需要在 context.approval 写明玩家批准的来源', dict(reason='approval'))
    segment = ctx.get('segment')
    if segment is None and ctx.get('sop') is not None:
        segment = reg_mod.sop_segments(ctx.get('sop_table')).get(int(ctx['sop']), '?')
    allowed = spec['phases']['segments']
    if segment and allowed != '*' and segment not in allowed:
        raise ToolError('E_PHASE', '阶段 {} 不在适用阶段内'.format(segment), dict(segment=segment, allowed=allowed))
    bound = not any(m['module'] == '*' for m in spec['compat']['modules'])
    if ctx.get('module'):
        st = registry.module_status(spec, ctx['module'])
        if st in (None, 'unsupported'):
            raise ToolError('E_MODULE', '该工具没有登记适用于当前模组', dict(module=str(ctx['module']), status=st))
    elif bound and spec['side_effect'] == 'execute':
        raise ToolError('E_MODULE', '绑定模组的正式执行工具必须在 context.module 说明当前模组',
                        dict(reason='module_missing'))
    rules = spec['compat']['rules']
    if ctx.get('rules') and '*' not in rules and ctx['rules'] not in rules:
        raise ToolError('E_MODULE', '该工具没有登记适用于规则集 ' + str(ctx['rules']), dict(rules=rules))


# 运行 --------------------------------------------------------------------
def runtime(name):
    if name == 'python':
        return [os.environ.get('OCS_PYTHON') or sys.executable, '-B']
    if name == 'node':
        for c in (os.environ.get('OCS_NODE'), shutil.which('node'), str(NODE)):
            if c and Path(c).is_file():
                return [c]
        raise ToolError('E_UNAVAILABLE', '找不到 node。请设置环境变量 OCS_NODE')
    exe = shutil.which('powershell') or shutil.which('pwsh')
    if not exe:
        raise ToolError('E_UNAVAILABLE', '找不到 PowerShell')
    return [exe, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File']


def command(registry, spec, args, temp):
    """按 invoke.argv 生成命令行和标准输入。"""
    inv = spec['invoke']
    script = registry.root / inv['script']
    if not script.is_file():
        raise ToolError('E_UNAVAILABLE', '找不到脚本 ' + inv['script'])
    argv = runtime(inv['runtime']) + [str(script)]
    for a in inv['argv']:
        if isinstance(a, str):
            argv.append(re.sub(r'\{(\w+)\}', lambda m: str(args[m.group(1)]), a))
            continue
        if a['param'] not in args:
            continue
        v = args[a['param']]
        if a.get('json_file') and not isinstance(v, str):
            f = Path(temp) / (a['param'] + '.json')
            f.write_text(json.dumps(v, ensure_ascii=False), 'utf8')
            v = str(f)
        if 'opt' not in a:
            argv.append(str(v))
        elif isinstance(v, bool):
            argv += [a['opt']] if v else []
        else:
            for x in (v if isinstance(v, list) else [v]):
                argv += [a['opt'], str(x)]
    stdin = None
    if 'stdin' in inv and inv['stdin'] in args:
        stdin = json.dumps(args[inv['stdin']], ensure_ascii=False).encode('utf8')
    return argv, stdin


def kill_tree(p):
    """超时后连同子进程（如 turn.py 启动的 JVM）一起终止。"""
    if os.name == 'nt':
        subprocess.run(['taskkill', '/T', '/F', '/PID', str(p.pid)], stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    else:
        p.kill()


def reason(err, out):
    """从工具的 stderr 取原因。现有 CLI 用 {"error":...} 或 {"status":"ERROR","reason":...}，其余取最后一行。"""
    lines = [x for x in err.splitlines() if x.strip()] or [x for x in out.splitlines() if x.strip()]
    for line in reversed(lines):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and (d.get('error') or d.get('reason')):
            return str(d.get('error') or d.get('reason'))
    for line in reversed(lines):  # 未捕获的异常：取异常那一行，而不是堆栈或解释器版本
        if re.match(r'^\s*[\w.]*(Error|Exception)\b', line):
            return line.strip()
    return lines[-1].strip() if lines else '没有输出'


def run_cli(registry, spec, args):
    temp = tempfile.mkdtemp(prefix='ocs-tool-')
    try:
        argv, stdin = command(registry, spec, args, temp)
        env = dict(os.environ, PYTHONUTF8='1', PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
        try:
            p = subprocess.Popen(argv, stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        except OSError as e:
            raise ToolError('E_UNAVAILABLE', '无法启动：' + str(e))
        try:
            out, err = p.communicate(stdin, timeout=spec['policy']['timeout_s'])
        except subprocess.TimeoutExpired:
            kill_tree(p)
            try:
                p.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
            raise ToolError('E_TIMEOUT', '超过 {} 秒，已终止'.format(spec['policy']['timeout_s']),
                            dict(timeout_s=spec['policy']['timeout_s']))
        out, err = out.decode('utf-8-sig', 'replace'), err.decode('utf8', 'replace')
        if p.returncode != 0:
            raise ToolError('E_TOOL', reason(err, out), dict(returncode=p.returncode, stderr=err.strip()[-600:]))
        if spec['invoke']['stdout'] == 'text':
            return dict(text=out)
        try:
            return json.loads(out)
        except ValueError:
            raise ToolError('E_OUTPUT', '输出不是 JSON', dict(stdout=out.strip()[-300:]))
    finally:
        shutil.rmtree(temp, True)


def run_python(registry, spec, args):
    inv = spec['invoke']
    folder = str((registry.root / inv.get('sys_path', '.')).resolve())
    if folder not in sys.path:
        sys.path.insert(0, folder)
    try:
        fn = getattr(importlib.import_module(inv['module']), inv['function'])
    except (ImportError, AttributeError) as e:
        raise ToolError('E_UNAVAILABLE', '无法载入 {}.{}：{}'.format(inv['module'], inv['function'], e))
    start = time.time()
    try:
        if inv['pass'] == 'kwargs':
            out = fn(**args)
        else:
            v = args[inv['pass']]
            out = [fn(x) for x in v] if isinstance(v, list) else fn(v)
    except Exception as e:  # 工具自身的任何异常都按 E_TOOL 回报
        raise ToolError('E_TOOL', str(e) or type(e).__name__, dict(exception=type(e).__name__))
    if time.time() - start > spec['policy']['timeout_s']:
        # 本进程函数无法中途打断，只能事后判超时并丢弃结果
        raise ToolError('E_TIMEOUT', '超过 {} 秒'.format(spec['policy']['timeout_s']),
                        dict(timeout_s=spec['policy']['timeout_s'], in_process=True))
    return dict(text=out) if spec['output']['format'] in ('text', 'html') else out


@contextmanager
def lock(registry, spec, args):
    """按 policy.concurrency 互斥。锁按写入对象而不是按工具名，同一个库上的不同命令也互斥。"""
    conc = spec['policy']['concurrency']
    if conc['mode'] == 'parallel':
        yield
        return
    if conc['mode'] == 'serial':
        parts = [os.path.normcase(os.path.abspath(str(args[k]))) for k in conc['key'] if k in args]
        if not parts:
            yield
            return
        ident = 'serial|' + '|'.join(parts)
    else:
        ident = 'exclusive|' + '|'.join(conc.get('key') or [spec['name']])
    LOCKS.mkdir(parents=True, exist_ok=True)
    path = LOCKS / (hashlib.sha1(ident.encode('utf8')).hexdigest() + '.lock')
    wait = conc.get('wait_s', registry.rules['concurrency']['default_wait_s'])
    hold = spec['policy']['timeout_s'] * (spec['policy']['retries'] + 1) + 30
    deadline = time.time() + wait
    while True:
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, json.dumps(dict(tool=spec['name'], pid=os.getpid(), expires=time.time() + hold)).encode())
            os.close(fd)
            break
        except FileExistsError:
            try:
                if json.loads(path.read_text('utf8'))['expires'] < time.time():
                    path.unlink()  # 持有者早该结束，按遗留锁清掉
                    continue
            except (OSError, ValueError, KeyError):
                pass
            if time.time() >= deadline:
                raise ToolError('E_BUSY', '同一对象正被另一次调用占用', dict(key=ident, waited_s=wait))
            time.sleep(0.05)
    try:
        yield
    finally:
        try:
            path.unlink()
        except OSError:
            pass


def call(name, args=None, context=None, registry=None, dry_run=False):
    """统一调用入口。不抛异常，失败也返回回报结构。dry_run 只做校验并给出将要执行的命令。"""
    registry = registry or reg_mod.default()
    meta = dict(attempts=0, elapsed_ms=0)
    start = time.time()
    try:
        spec = registry.tools.get(name)
        if spec is None:
            bad = [p for p in registry.problems if p['tool'] == name]
            raise ToolError('E_UNKNOWN_TOOL', '目录里没有工具 ' + str(name),
                            dict(rejected=bad[0]['errors']) if bad else {})
        meta.update(version=spec['version'], side_effect=spec['side_effect'])
        args = {} if args is None else args
        if not isinstance(args, dict):
            raise ToolError('E_ARGS', '参数须是对象', dict(errors=[dict(path='', message='类型应为 object')]))
        errors = validate(args, spec['input']['schema'])
        if errors:
            raise ToolError('E_ARGS', '；'.join('{} {}'.format(e['path'] or '/', e['message']) for e in errors[:3]),
                            dict(errors=errors))
        authorize(registry, spec, context)
        if (context or {}).get('approval'):
            meta['approval'] = str(context['approval'])
        kind = spec['invoke']['kind']
        if kind == 'manual':
            raise ToolError('E_UNKNOWN_TOOL', '该工具不能经入口调用：' + spec['invoke']['how'])
        if dry_run:
            temp = tempfile.mkdtemp(prefix='ocs-tool-')
            try:
                plan = dict(kind=kind)
                if kind == 'cli':
                    plan['argv'], stdin = command(registry, spec, args, temp)
                    plan['stdin'] = stdin is not None
            finally:
                shutil.rmtree(temp, True)
            return dict(ok=True, tool=name, version=spec['version'], result=dict(dry_run=plan), meta=meta)
        policy = spec['policy']
        tries = 1 + (policy['retries'] if policy['idempotent'] else 0)
        retry_on = policy.get('retry_on', registry.rules['retry']['default_retry_on'])
        with lock(registry, spec, args):
            while True:
                meta['attempts'] += 1
                try:
                    result = run_cli(registry, spec, args) if kind == 'cli' else run_python(registry, spec, args)
                    break
                except ToolError as e:
                    if meta['attempts'] >= tries or e.code not in retry_on:
                        raise
                    meta.setdefault('retried', []).append(e.code)
                    time.sleep(registry.rules['retry']['backoff_s'] * meta['attempts'])
        if 'schema' in spec['output']:
            errors = validate(result, spec['output']['schema'])
            if errors:
                raise ToolError('E_OUTPUT', '输出不符合 output.schema', dict(errors=errors[:10]))
        meta['elapsed_ms'] = int((time.time() - start) * 1000)
        return dict(ok=True, tool=name, version=spec['version'], result=result, meta=meta)
    except ToolError as e:
        meta['elapsed_ms'] = int((time.time() - start) * 1000)
        return dict(ok=False, tool=name, error=error_info(registry, e), meta=meta)
    except Exception as e:
        meta['elapsed_ms'] = int((time.time() - start) * 1000)
        return dict(ok=False, tool=name, meta=meta,
                    error=error_info(registry, ToolError('E_INTERNAL', '{}: {}'.format(type(e).__name__, e))))


def invoke(name, args=None, context=None, registry=None):
    """同 call()，但成功只返回 result，失败抛 ToolError。"""
    r = call(name, args, context, registry)
    if not r['ok']:
        raise ToolError(r['error']['code'], r['error']['message'], r['error']['detail'])
    return r['result']


# 调度器 ------------------------------------------------------------------
def pick(payload, path):
    """取 payload 里的值。$ 是整个 payload，$.a.b 逐层取，缺了返回 None。"""
    cur = payload
    for key in [k for k in path.split('.')[1:] if k]:
        if not isinstance(cur, dict) or key not in cur:
            return None
        cur = cur[key]
    return cur


def slot_args(spec, payload, mapping=None):
    mapping = mapping if mapping is not None else spec.get('scheduler', {}).get('args')
    if mapping is None:
        raise ToolError('E_ARGS', '工具 {} 没有登记 scheduler.args，须在绑定里给出取参方式'.format(spec['name']))
    args = {k: pick(payload, p) for k, p in mapping.items()}
    return {k: v for k, v in args.items() if v is not None}


def scheduler_tools(bindings, registry=None, context=None):
    """产出 Scheduler(path, tools=...) 用的映射。

    bindings 形如 {'check:L1': 'x.check', 'receipt': {'tool': 'loop.receipt', 'args': {'batch': '$.receipt.source'}}}。
    槽位名沿用调度器的 check:层级、check:*、receipt。值只写工具名时，按该工具登记的 scheduler.args 取参。
    context 是调用上下文，或一个从 payload 算出上下文的函数；缺省按调度器身份调用。
    返回的函数收调度器的 payload，返回工具结果；失败抛 ToolError（ValueError 的子类）。
    """
    registry = registry or reg_mod.default()
    out = {}
    for slot, b in bindings.items():
        b = dict(tool=b) if isinstance(b, str) else dict(b)
        spec = registry.tools.get(b['tool'])
        if spec is None:
            raise ToolError('E_UNKNOWN_TOOL', '目录里没有工具 ' + str(b['tool']))
        if not re.match(r'^(receipt|check:(\*|L4|ORG|L3|L2|L1|L0))$', slot):
            raise ToolError('E_ARGS', '调度器没有槽位 ' + slot)

        def fn(payload, spec=spec, mapping=b.get('args')):
            ctx = context(payload) if callable(context) else (context or dict(role='scheduler'))
            return invoke(spec['name'], slot_args(spec, payload, mapping), ctx, registry)
        out[slot] = fn
    return out


def scheduler_command(name, catalogs=()):
    """对局配置 tools 里可写的外部命令：调度器把 payload 写到标准输入，读回工具结果。"""
    cmd = [os.environ.get('OCS_PYTHON') or sys.executable, '-B', str(Path(__file__).with_name('cli.py'))]
    for c in catalogs:
        cmd += ['--catalog', str(c)]
    return cmd + ['slot', name]
