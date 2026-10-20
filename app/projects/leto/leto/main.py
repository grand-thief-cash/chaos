import argparse
import uvicorn
from .config import load
from .store import Store
from .api import create_app


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('-c','--config',required=True)
    parser.add_argument('--migrate',action='store_true')
    args=parser.parse_args()
    config=load(args.config)
    if args.migrate:
        store=Store(config)
        try: store.migrate()
        finally: store.close()
        return
    uvicorn.run(create_app(config),host=config.host,port=config.port,access_log=False)


if __name__=='__main__': main()
