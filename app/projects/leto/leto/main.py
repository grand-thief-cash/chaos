import argparse
import os
from pathlib import Path
import uvicorn
from .catalog import ProviderCatalog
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
    try:
        catalog=ProviderCatalog(config,os.environ.get('LETO_CATALOG_FILE',str(Path(args.config).resolve().parent/'catalog/providers.yaml')))
    except Exception:
        raise RuntimeError('Leto provider catalog could not be loaded; verify private configuration') from None
    uvicorn.run(create_app(config,catalog=catalog),host=config.host,port=config.port,access_log=False)


if __name__=='__main__': main()
