"""Start and destroy our own disposable PostgreSQL container; never touch project DBs."""
import json
import os
import secrets
import subprocess
import sys
import time
import uuid
from pathlib import Path

root=Path(__file__).resolve().parents[2]
name='codex-platform-test-'+uuid.uuid4().hex[:10]
dbname='codex_platform_test_'+uuid.uuid4().hex[:10]
password=secrets.token_hex(24)
env=dict(os.environ,POSTGRES_PASSWORD=password)
created=False
try:
    subprocess.run(['docker','run','-d','--name',name,'--label','codex-purpose=platform-test',
                    '-e','POSTGRES_PASSWORD','-e','POSTGRES_DB='+dbname,'-p','127.0.0.1::5432','postgres:15'],env=env,check=True,capture_output=True)
    created=True
    for _ in range(40):
        r=subprocess.run(['docker','exec',name,'pg_isready','-U','postgres','-d',dbname],capture_output=True)
        if r.returncode==0:break
        time.sleep(.5)
    else:raise RuntimeError('PostgreSQL readiness timeout')
    data=json.loads(subprocess.check_output(['docker','inspect',name]))[0]
    port=data['NetworkSettings']['Ports']['5432/tcp'][0]['HostPort']
    env.update(EVAL_TEST_DATABASE_URL=f'postgresql+psycopg://postgres:{password}@127.0.0.1:{port}/{dbname}',PYTHONUTF8='1')
    test=subprocess.run([sys.executable,'-m','pytest','platform/tests/test_platform.py','-q','--tb=short',
                         '--basetemp=.local-tmp/pg-'+uuid.uuid4().hex[:8]],cwd=root,env=env,timeout=180)
    if test.returncode:raise SystemExit(test.returncode)
    print('Disposable PostgreSQL integration tests passed.')
finally:
    if created:subprocess.run(['docker','rm','-f',name],check=True,capture_output=True)
