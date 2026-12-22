"""Startup preflight for start-all.ps1. Never create or replace a database."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError


COMPOSE = Path(__file__).resolve().parents[1] / "platform" / "compose.yaml"
CONTAINER = "platform-postgres-1"


class DockerUnavailable(RuntimeError):
    """The engine can be starting up, unlike a missing CLI or denied access."""


def docker(*args, timeout=20):
    try:
        result = subprocess.run(["docker", *args], capture_output=True, timeout=timeout)
    except OSError:
        raise RuntimeError("找不到 Docker 命令，请检查 Docker Desktop 安装和 PATH。") from None
    except subprocess.TimeoutExpired:
        raise DockerUnavailable(f"Docker {args[0]} 等待超时，请检查 Docker Desktop 状态。") from None
    if result.returncode:
        error = result.stderr.lower()
        if b"access is denied" in error or b"permission denied" in error:
            raise RuntimeError("当前账号无权访问 Docker，请检查 Docker Desktop 的用户权限。")
        if args[0] == "inspect" and b"no such" in error:
            raise RuntimeError(f"当前 Docker 环境没有容器 {CONTAINER}。请检查 Docker 环境，首次部署见 platform/README.md。")
        if args[0] == "desktop":
            raise RuntimeError("未能自动启动 Docker Desktop，请手动启动并切换到 Linux 容器后重试。")
        raise DockerUnavailable(f"Docker {args[0]} 执行失败，请检查 Docker 引擎和端口 55432。")
    return result.stdout


def ensure_engine():
    def ready():
        try:
            return bool(docker("version", "--format", "{{.Server.Version}}", timeout=5).strip())
        except DockerUnavailable:
            return False

    if ready():
        return
    if (sys.platform != "win32" or os.getenv("DOCKER_HOST") or
            docker("context", "show").strip() not in (b"default", b"desktop-linux")):
        raise RuntimeError("当前 Docker 引擎不可用，请检查所选 Docker 环境。")
    print("[Docker] 正在启动 Docker Desktop，等待 Linux 引擎就绪（最多 150 秒）…", flush=True)
    docker("desktop", "start", "--detach", timeout=30)
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        if ready():
            print("[Docker] 引擎已就绪。", flush=True)
            return
        time.sleep(3)
    raise RuntimeError("Docker Desktop 启动超时，请查看其启动提示和 WSL 状态，再双击 start-all.cmd。")


def project_container(info):
    labels = info["Config"].get("Labels") or {}
    ports = info["HostConfig"].get("PortBindings") or {}
    return (labels.get("com.docker.compose.service") == "postgres"
            and Path(labels.get("com.docker.compose.project.config_files", "")).resolve() == COMPOSE
            and ports.get("5432/tcp") == [{"HostIp": "127.0.0.1", "HostPort": "55432"}])


def ensure_local_service(url):
    if (url.host not in ("127.0.0.1", "localhost") or url.port != 55432
            or url.database != "agent_eval" or url.query):
        return
    try:
        with socket.create_connection(("127.0.0.1", 55432), timeout=2):
            return
    except OSError:
        pass
    print("[数据库] 本机 55432 未就绪，检查项目的 PostgreSQL 容器。", flush=True)
    ensure_engine()
    # Docker Desktop may already have restarted the database under its restart policy.
    info, = json.loads(docker("inspect", "--type", "container", CONTAINER))
    if not project_container(info):
        raise RuntimeError("同名容器的项目路径或端口不匹配，未启动。")
    if info["State"]["Status"] in ("exited", "created"):
        print("[数据库] 正在启动已有数据库，保留原数据卷。", flush=True)
        docker("start", info["Id"], timeout=60)
    elif info["State"]["Status"] not in ("running", "restarting"):
        raise RuntimeError(f"数据库容器状态为 {info['State']['Status']}，请在 Docker Desktop 中检查。")


def main():
    try:
        url = make_url(os.environ.get("EVAL_DATABASE_URL", ""))
    except (SQLAlchemyError, ValueError):
        raise RuntimeError("请检查 .env 中的 EVAL_DATABASE_URL 配置。") from None
    if url.get_backend_name() != "postgresql":
        return
    ensure_local_service(url)
    engine = create_engine(url, connect_args={"connect_timeout": 3})
    deadline = time.monotonic() + 30
    try:
        while True:
            try:
                with engine.connect() as conn:
                    conn.exec_driver_sql("SELECT 1").scalar_one()
                print("[数据库] PostgreSQL 已就绪，连接验证成功。")
                return
            except SQLAlchemyError as exc:
                reason = str(exc).lower()
                if "authentication failed" in reason or "no password supplied" in reason:
                    raise RuntimeError("数据库认证失败，请核对 .env 中的数据库用户名和密码。") from None
                if time.monotonic() >= deadline:
                    raise RuntimeError("数据库连接超时，请检查 PostgreSQL 状态及 EVAL_DATABASE_URL。") from None
                time.sleep(1)
    finally:
        engine.dispose()


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as exc:
        sys.exit(f"[数据库] {exc}")
    except Exception as exc:
        sys.exit(f"[数据库] 预检失败 ({type(exc).__name__})，请检查 Docker 和数据库配置。")
