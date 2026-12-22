"""Startup checks with no Docker, network or database writes."""
import json
from types import SimpleNamespace

import pytest

from scripts import check_platform_db as startup


@pytest.fixture
def offline(monkeypatch):
    calls = []
    clock = [0]
    monkeypatch.setattr(startup, "time", SimpleNamespace(
        monotonic=lambda: clock[0], sleep=lambda n: clock.__setitem__(0, clock[0] + n)))
    monkeypatch.setattr(startup, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(startup.socket, "create_connection", lambda *a, **kw: pytest.fail("unexpected TCP"))
    monkeypatch.setattr(startup.subprocess, "run", lambda *a, **kw: pytest.fail("unexpected subprocess"))
    return calls


def test_cold_start(offline, monkeypatch):
    def docker(*args, **kwargs):
        offline.append(args)
        if args[0] == "version":
            if len(offline) < 5:
                raise startup.DockerUnavailable()
            return b"29"
        if args[0] == "context":
            return b"desktop-linux"
        if args[0] == "inspect":
            return json.dumps([{
                "Id": "expected",
                "Config": {"Labels": {"com.docker.compose.service": "postgres",
                    "com.docker.compose.project.config_files": str(startup.COMPOSE)}},
                "HostConfig": {"PortBindings": {"5432/tcp": [
                    {"HostIp": "127.0.0.1", "HostPort": "55432"}]}},
                "State": {"Status": "exited"},
            }])
    def refused(*args, **kwargs):
        raise ConnectionRefusedError()
    monkeypatch.setattr(startup.socket, "create_connection", refused)
    monkeypatch.setattr(startup, "docker", docker)
    startup.ensure_local_service(startup.make_url("postgresql://127.0.0.1:55432/agent_eval"))
    assert [a[0] for a in offline] == ["version", "context", "desktop", "version", "version", "inspect", "start"]
    assert offline[-1] == ("start", "expected")


def test_external_database_untouched(offline):
    startup.ensure_local_service(startup.make_url("postgresql://other:55432/agent_eval"))


def test_warm_start(offline, monkeypatch):
    monkeypatch.setattr(startup, "docker", lambda *a, **kw: offline.append(a) or b"29")
    startup.ensure_engine()
    assert [a[0] for a in offline] == ["version"]


def test_docker_timeout(offline, monkeypatch):
    def docker(*args, **kwargs):
        offline.append(args)
        if args[0] == "version":
            raise startup.DockerUnavailable()
        return b"desktop-linux"
    monkeypatch.setattr(startup, "docker", docker)
    with pytest.raises(RuntimeError, match="超时"):
        startup.ensure_engine()
    assert sum(a[0] == "desktop" for a in offline) == 1
    assert not any(a[0] == "start" for a in offline)
