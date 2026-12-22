import argparse
import getpass
from sqlalchemy import select
from . import db
from .security import load_env,password_hash
from .catalog import sync_tasks,import_configs

def main():
    load_env()
    parser=argparse.ArgumentParser();parser.add_argument('command',choices=['init','sync','admin','serve','scheduler'])
    parser.add_argument('--host',default='127.0.0.1');parser.add_argument('--port',type=int,default=8766)
    args=parser.parse_args();db.initialize()
    if args.command=='admin':
        name=input('管理员用户名: ').strip();password=getpass.getpass('密码（至少 12 位）: ')
        if not name or len(password)<12:raise ValueError('用户名不能为空，密码至少 12 位')
        with db.transaction() as s:
            if s.scalar(select(db.User).where(db.User.name==name)):raise ValueError('用户已存在')
            s.add(db.User(name=name,password=password_hash(password),role='admin'))
    elif args.command=='sync':print({'tasks':sync_tasks(),'models':import_configs()})
    elif args.command=='serve':
        import uvicorn
        uvicorn.run('eval_platform.api:app',host=args.host,port=args.port)
    elif args.command=='scheduler':
        from .scheduler import main as schedule
        schedule()
    else:print('Schema initialized.')

if __name__=='__main__':main()
