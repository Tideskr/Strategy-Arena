"""Trustee-operated, fail-closed health check of the configured production sandbox."""
import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path
import subprocess

from .course_policy import VERSION
from .engine import MASK, PAYOUT
from .sandbox import EXAMPLES, Guest, Rejected, SandboxUnavailable, command


@dataclass(frozen=True)
class Result:
    code: str
    stage: str
    message: str
    exit_code: int


def _result(code, stage, message, exit_code):
    return Result(code, stage, message, exit_code)


def _docker(*args):
    return subprocess.run(['docker', *args], capture_output=True, timeout=10, check=False)


def _output(result):
    # Analyze Docker's messages without printing paths, endpoint URLs, or raw logs.
    return (result.stderr + result.stdout).decode(errors='replace').lower()


def _permission(output):
    return any(word in output for word in ('permission denied', 'access denied', 'operation not permitted', 'unauthorized'))


def check():
    """Verify the real path; never honors demo mode or pulls an image."""
    try:
        info = _docker('info', '--format', '{{json .Runtimes}}')
    except FileNotFoundError:
        return _result('docker_cli_missing','docker','未找到 Docker CLI；请在评测主机安装 Docker。',10)
    except PermissionError:
        return _result('docker_cli_permission','docker','当前账号无权执行 Docker CLI。',11)
    except (OSError, subprocess.TimeoutExpired):
        return _result('docker_daemon_unavailable','docker','无法在时限内访问 Docker；请检查 CLI、daemon 和 Docker context。',12)
    # Docker may format a failed daemon response as null and exit successfully.
    if info.returncode or (info.stdout.strip() == b'null' and info.stderr):
        if _permission(_output(info)):
            return _result('docker_permission_denied','docker','当前账号无权访问 Docker daemon；请用评测服务账号检查权限。',11)
        return _result('docker_daemon_unavailable','docker','Docker daemon 不可用；请检查服务和 Docker context。',12)

    try:
        runtimes = json.loads(info.stdout)
        if not isinstance(runtimes,dict):
            raise ValueError('not an object')
    except (ValueError, UnicodeError):
        return _result('runsc_misconfigured','runtime','Docker 未返回可验证的运行时配置。',21)
    if 'runsc' not in runtimes:
        return _result('runsc_unregistered','runtime','Docker 未注册 runsc；请安装 gVisor 并注册运行时。',20)
    runtime = runtimes['runsc']
    if not isinstance(runtime,dict):
        return _result('runsc_misconfigured','runtime','runsc 运行时配置无效。',21)
    path = runtime.get('path', runtime.get('Path', ''))
    runtime_type = runtime.get('runtimeType', runtime.get('RuntimeType', ''))
    if (not isinstance(path,str) or Path(path).name != 'runsc') and runtime_type != 'io.containerd.runsc.v1':
        return _result('runsc_misconfigured','runtime','名为 runsc 的运行时未指向受支持的 gVisor 实现。',21)

    try:
        image = command('arena-self-check', False)[-1]
    except SandboxUnavailable:
        return _result('image_not_immutable','image','请将 ARENA_SANDBOX_IMAGE 设置为本地 sha256 镜像 ID 或带 digest 的镜像引用。',30)
    try:
        inspected = _docker('image','inspect','--format','{{.Id}}',image)
    except PermissionError:
        return _result('docker_cli_permission','image','当前账号无权执行 Docker CLI。',11)
    except (OSError, subprocess.TimeoutExpired):
        return _result('image_inspect_failed','image','无法查询本地镜像，请检查 Docker daemon 和 context。',32)
    if inspected.returncode:
        output = _output(inspected)
        if _permission(output):
            return _result('docker_permission_denied','image','当前账号无权查询本地 Docker 镜像。',11)
        if any(word in output for word in ('no such image','no such object','not found')):
            return _result('image_missing','image','配置的不可变镜像不在本机；请构建或由可信方预先拉取。',31)
        return _result('image_inspect_failed','image','Docker 查询本地镜像失败；未尝试拉取镜像。',32)

    guest = Guest(EXAMPLES['allc'], demo=False)
    cleanup_failed = False
    try:
        result = _probe(guest)
    finally:
        try:
            guest.close()
        except (SandboxUnavailable, OSError, subprocess.SubprocessError):
            cleanup_failed = True
    if cleanup_failed:
        return _result('container_cleanup_failed','cleanup','未能确认自检容器已清理；请检查 Docker。',43)
    if result:
        return result
    return _result('ok','complete',f'生产 runsc 已完成 {VERSION} 握手与一次参考决策，容器已清理。',0)


def _probe(guest):
    try:
        guest.open()
    except SandboxUnavailable as exc:
        if str(exc).startswith('sandbox protocol mismatch:'):
            return _result('guest_version_mismatch','handshake',f'镜像 guest 握手版本与服务端 {VERSION} 不符；请重新构建并固定镜像。',41)
        return _result('container_startup_failed','handshake','runsc 来宾未完成握手；请检查运行时、日志和镜像入口。',40)
    except (Rejected, OSError, subprocess.SubprocessError):
        return _result('container_startup_failed','handshake','runsc 来宾启动失败或握手超时。',40)
    try:
        args = (0,0,1,(),2,(),PAYOUT,(MASK,)*20,(MASK,)*20)
        decision = guest.call(args,42)
    except (SandboxUnavailable, OSError, subprocess.SubprocessError):
        return _result('decision_failed','decision','来宾已握手，但无法完成参考决策。',42)
    if decision != ('c',None):
        return _result('decision_failed','decision','来宾已握手，但参考策略未按预期返回合作。',42)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true', help='emit a machine-readable result')
    opts = parser.parse_args(argv)
    result = check()
    if opts.json:
        print(json.dumps(asdict(result),ensure_ascii=False))
    else:
        print(f'[{result.code}] {result.message}')
    return result.exit_code


if __name__ == '__main__':
    raise SystemExit(main())
