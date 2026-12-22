"""Friendly local launcher: reuse a running dashboard instead of failing startup."""
import os
from pathlib import Path
import runpy
import socket

import httpx


def main():
    try:
        port = int(os.environ.get('AGENT_EVAL_UI_PORT', '8765'))
        if not 1 <= port <= 65535:
            raise ValueError
    except ValueError:
        print('AGENT_EVAL_UI_PORT must be an integer between 1 and 65535.')
        return 1
    url = f'http://127.0.0.1:{port}'
    try:
        with httpx.Client(trust_env=False, timeout=3) as client:
            response = client.get(url + '/openapi.json')
            if response.status_code == 200 and response.json().get('info', {}).get('title') == 'Agent Eval · Local Console':
                print(f'Agent Eval dashboard is already running: {url}')
                print('Open this URL in your browser. No second server was started.')
                return 0
    except (httpx.HTTPError, ValueError):
        pass
    with socket.socket() as probe:
        try:
            probe.bind(('127.0.0.1', port))
        except OSError:
            print(f'Port {port} is occupied or unavailable. No existing process was stopped.')
            print('Check the existing service or set AGENT_EVAL_UI_PORT to a free port.')
            return 1
    lock_path = Path(__file__).resolve().parents[1] / '.dashboard/server.lock'
    if lock_path.exists():
        try:
            with lock_path.open('r+b') as handle:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(handle, fcntl.LOCK_UN)
        except OSError:
            print('Another dashboard instance holds the workspace lock, or the lock file is inaccessible.')
            print('Use the existing dashboard or close its terminal with Ctrl+C before restarting.')
            print('Do not delete server.lock while a dashboard is running.')
            return 1
    print(f'Agent Eval dashboard: {url}')
    print('Press Ctrl+C to stop the server and its active evaluation.')
    runpy.run_path(str(Path(__file__).with_name('server.py')), run_name='__main__')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
