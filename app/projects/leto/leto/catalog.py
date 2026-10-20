"""Private file-backed provider pools. Keys never enter runtime database rows."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, SecretStr, ValidationError
import yaml

from .config import Config, Credential, Endpoint, Strict
from .store import RuntimeErrorCode


class PoolKey(Credential):
    enabled: bool = True
    secret: SecretStr | None = Field(default=None,repr=False)


class PoolModel(Strict):
    alias: str = Field(pattern=r'^[a-zA-Z0-9_.-]{1,80}$')
    model: str = Field(min_length=1,max_length=500)
    callers: list[str] = Field(default_factory=list,max_length=64)
    key_ids: list[str] | None = None
    options: dict = Field(default_factory=dict)


class ProviderPool(Strict):
    id: str = Field(pattern=r'^[a-zA-Z0-9_.-]{1,80}$')
    provider: str = Field(min_length=1,max_length=80)
    base_url: str = Field(min_length=1,max_length=2048)
    protocol: Literal['openai','ollama'] = 'openai'
    authentication: Literal['bearer','none'] = 'bearer'
    keys: list[PoolKey] = Field(default_factory=list,max_length=128)
    models: list[PoolModel] = Field(default_factory=list,max_length=128)


class CatalogDocument(Strict):
    providers: list[ProviderPool] = Field(max_length=64)


def _hash(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _serialize(document):
    data=document.model_dump(exclude={'providers':{'__all__':{'keys':{'__all__':{'secret_value'}}}}})
    for pool,raw in zip(document.providers,data['providers']):
        for key,item in zip(pool.keys,raw['keys']):
            item['secret']=key.secret.get_secret_value() if key.secret else None
    return yaml.safe_dump(data,sort_keys=False,allow_unicode=True).encode()


class ProviderCatalog:
    def __init__(self,config: Config,path: str | Path | None):
        self.config=config
        self.base=config.model_copy(deep=True)
        self.path=Path(path) if path else None
        self.initial=self._import()
        self.active_revision=''
        document,revision=self.read()
        self.apply(self.compile(document))
        self.active_revision=revision

    def _import(self):
        pools={}
        for alias,endpoint in self.base.endpoints.items():
            origin=(endpoint.provider,endpoint.base_url,endpoint.protocol)
            pool_id='provider-'+_hash(json.dumps(origin).encode())[:16]
            if pool_id not in pools:
                pools[pool_id]=ProviderPool(id=pool_id,provider=endpoint.provider,base_url=endpoint.base_url,
                    protocol=endpoint.protocol,authentication='bearer' if any(c.secret_env or c.secret_value for c in endpoint.credentials) else 'none')
            pool=pools[pool_id]
            known={key.id for key in pool.keys}
            for credential in endpoint.credentials:
                if credential.id not in known:
                    pool.keys.append(PoolKey(**credential.model_dump(),secret=credential.secret_value))
                    known.add(credential.id)
            options=endpoint.model_dump(exclude={'provider','base_url','protocol','model','credentials'})
            pool.models.append(PoolModel(alias=alias,model=endpoint.model,options=options,
                callers=[name for name,policy in self.base.callers.items() if alias in policy.models],
                key_ids=[c.id for c in endpoint.credentials]))
        for pool in pools.values():
            for model in pool.models:
                if set(model.key_ids)=={key.id for key in pool.keys}:model.key_ids=None
        return CatalogDocument(providers=list(pools.values()))

    def read(self):
        if not self.path or not self.path.exists():
            return self.initial.model_copy(deep=True),_hash(_serialize(self.initial))
        if self.path.is_symlink() or self.path.stat().st_mode & 0o077:
            raise RuntimeErrorCode('CONFIG_FILE_PERMISSIONS',503)
        try:
            raw=self.path.read_bytes()
            if len(raw)>2*1024*1024:raise ValueError()
            return CatalogDocument.model_validate(yaml.safe_load(raw)),_hash(raw)
        except (ValueError,TypeError,ValidationError,yaml.YAMLError):
            raise RuntimeErrorCode('INVALID_PROVIDER_CONFIG',503) from None

    @staticmethod
    def _secret(key):
        if key.secret:return key.secret.get_secret_value()
        return os.environ.get(key.secret_env,'') if key.secret_env else ''

    def public(self):
        document,revision=self.read()
        providers=[]
        for pool in document.providers:
            data=pool.model_dump(exclude={'keys'})
            data['keys']=[]
            for key in pool.keys:
                value=self._secret(key)
                data['keys'].append({**key.model_dump(exclude={'secret','secret_env','secret_value'}),
                    'configured':bool(value),'hint':('••••'+value[-4:] if len(value)>8 else '••••') if value else ''})
            for model in data['models']:
                model['required_callers']=[name for name,policy in self.base.callers.items() if model['alias'] in policy.models]
            providers.append(data)
        return {'revision':revision,'applied_revision':self.active_revision,'storage':'file','environment':self.config.environment,
                'editable':self.path is not None,'callers':list(self.base.callers),'providers':providers}

    def compile(self,document):
        endpoints={};permissions={name:[] for name in self.base.callers}
        ids=set();key_owners={};secret_ids=set()
        for pool in document.providers:
            if pool.id in ids:raise RuntimeErrorCode('DUPLICATE_PROVIDER',422)
            ids.add(pool.id)
            url=urlparse(pool.base_url)
            if url.query or url.fragment or url.username or url.password or url.scheme not in {'http','https'} or not url.hostname:
                raise RuntimeErrorCode('INVALID_PROVIDER_URL',422)
            keys={}
            for key in pool.keys:
                if key.id in key_owners:raise RuntimeErrorCode('DUPLICATE_KEY_ID',422)
                key_owners[key.id]=pool.id
                value=self._secret(key)
                if '\r' in value or '\n' in value or len(value)>8192:raise RuntimeErrorCode('INVALID_PROVIDER_KEY',422)
                if key.enabled:
                    if pool.authentication=='bearer' and not value:raise RuntimeErrorCode('PROVIDER_KEY_REQUIRED',422)
                    if pool.authentication=='bearer' and value:
                        fingerprint=_hash(value.encode())
                        if fingerprint in secret_ids:raise RuntimeErrorCode('DUPLICATE_PROVIDER_KEY',422)
                        secret_ids.add(fingerprint)
                    keys[key.id]=Credential(**key.model_dump(exclude={'secret','enabled','secret_value'}),
                        secret_value=SecretStr(value) if value and pool.authentication=='bearer' else None)
                    if pool.authentication=='none':keys[key.id].secret_env=''
            for model in pool.models:
                if model.alias in endpoints:raise RuntimeErrorCode('DUPLICATE_MODEL_ALIAS',422)
                if set(model.options)-set(Endpoint.model_fields) or set(model.options)&{'provider','base_url','protocol','model','credentials'}:
                    raise RuntimeErrorCode('INVALID_MODEL_OPTIONS',422)
                selected=list(keys) if model.key_ids is None else [key for key in model.key_ids if key in keys]
                if model.key_ids is not None and set(model.key_ids)-{k.id for k in pool.keys}:
                    raise RuntimeErrorCode('UNKNOWN_MODEL_KEY',422)
                if not selected:raise RuntimeErrorCode('MODEL_HAS_NO_ENABLED_KEY',422)
                endpoints[model.alias]=Endpoint(provider=pool.provider,base_url=pool.base_url,protocol=pool.protocol,
                    model=model.model,credentials=[keys[k] for k in selected],**model.options)
                for caller in model.callers:
                    if caller not in permissions:raise RuntimeErrorCode('UNKNOWN_CALLER',422)
                    permissions[caller].append(model.alias)
        # Existing business aliases/permissions cannot disappear through pool edits.
        for caller,policy in self.base.callers.items():
            if set(policy.models)-set(permissions[caller]):raise RuntimeErrorCode('MODEL_IN_USE',409)
        data=self.base.model_dump()
        data['endpoints']=endpoints
        data['callers']={name:policy.model_copy(update={'models':permissions[name]}) for name,policy in self.base.callers.items()}
        return Config.model_validate(data)

    def apply(self,candidate):
        self.config.endpoints=candidate.endpoints
        self.config.callers=candidate.callers

    @contextmanager
    def locked(self):
        if not self.path:raise RuntimeErrorCode('CONFIG_READ_ONLY',503)
        self.path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
        if self.path.parent.is_symlink() or self.path.parent.stat().st_mode & 0o077:
            raise RuntimeErrorCode('CONFIG_DIRECTORY_PERMISSIONS',503)
        fd=os.open(str(self.path)+'.lock',os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX)
            yield
        finally:os.close(fd)

    @staticmethod
    def atomic(path,raw):
        fd,name=tempfile.mkstemp(prefix='.'+path.name+'.',dir=path.parent)
        try:
            with os.fdopen(fd,'wb') as stream:
                os.fchmod(stream.fileno(),0o600);stream.write(raw);stream.flush();os.fsync(stream.fileno())
            os.replace(name,path)
            directory=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(directory)
            finally:os.close(directory)
        finally:
            if os.path.exists(name):os.unlink(name)

    def prepare(self,payload,revision):
        previous,current=self.read()
        if not revision or revision!=current:raise RuntimeErrorCode('CONFIG_CHANGED',409)
        # The browser may submit a replacement secret, never an env reference.
        for pool in payload.get('providers',[]):
            for key in pool.get('keys',[]):
                if 'secret_env' in key or 'secret_value' in key:raise RuntimeErrorCode('INVALID_PROVIDER_CONFIG',422)
                key.pop('configured',None);key.pop('hint',None)
            for model in pool.get('models',[]):model.pop('required_callers',None)
        document=CatalogDocument.model_validate(payload)
        old={(pool.id,key.id):key for pool in previous.providers for key in pool.keys}
        for pool in document.providers:
            for key in pool.keys:
                if not key.secret or not key.secret.get_secret_value().strip():
                    saved=old.get((pool.id,key.id))
                    key.secret=saved.secret if saved else None
                    key.secret_env=saved.secret_env if saved else ''
                else:key.secret=SecretStr(key.secret.get_secret_value().strip())
        return document,self.compile(document)

    def save(self,payload,revision):
        with self.locked():
            document,candidate=self.prepare(payload,revision)
            if self.path.exists():self.atomic(self.path.with_suffix('.previous.yaml'),self.path.read_bytes())
            raw=_serialize(document);self.atomic(self.path,raw)
            self.apply(candidate);self.active_revision=_hash(raw)
        return self.public()
