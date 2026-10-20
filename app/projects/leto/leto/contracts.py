from __future__ import annotations

import hashlib
import json
from typing import Any, Literal
from pydantic import Field, model_validator
from jsonschema import Draft202012Validator
from referencing import Registry
from .config import Strict


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',',':')).encode()).hexdigest()


def check_schema(schema: dict) -> None:
    Draft202012Validator.check_schema(schema)
    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in {'$ref','$dynamicRef'} and (not isinstance(item,str) or not item.startswith('#')):
                    raise ValueError('only local JSON Schema references are allowed')
                walk(item)
        elif isinstance(value,list):
            for item in value: walk(item)
    walk(schema)


def validate_output(content: str, mode: str, schema: dict | None) -> Any:
    if mode == 'text': return content
    raw = content.strip().lstrip('\ufeff')
    if raw.startswith('```') and raw.endswith('```'):
        raw = raw.split('\n',1)[1].rsplit('```',1)[0].strip()
    parsed = json.loads(raw)
    if mode == 'json_object' and not isinstance(parsed,dict):
        raise ValueError('JSON root must be an object')
    if schema:
        Draft202012Validator(schema, registry=Registry()).validate(parsed)
    return parsed


class Operation(Strict):
    name: str = Field(pattern=r'^[a-zA-Z0-9_.-]{1,120}$')
    version: str = Field(default='1', min_length=1, max_length=120)


class Input(Strict):
    type: Literal['text','structured_context','pdf_upload','text_chunks'] = 'text'
    content: Any = None
    filename: str = Field(default='document.pdf', max_length=200)
    sha256: str | None = Field(default=None, pattern=r'^[a-f0-9]{64}$')
    chunks: list[str] = Field(default_factory=list, max_length=12)

    @model_validator(mode='after')
    def shape(self):
        if self.type=='text' and not isinstance(self.content,str): raise ValueError('text content must be a string')
        if self.type=='structured_context' and not isinstance(self.content,(dict,list)): raise ValueError('context must be structured')
        if self.type=='text_chunks' and not self.chunks: raise ValueError('chunks are required')
        if self.type=='pdf_upload' and self.content is not None: raise ValueError('PDF must use multipart upload')
        return self


class Instructions(Strict):
    system_prompt: str = Field(default='', max_length=100000)
    user_prompt: str = Field(default='', max_length=100000)
    response_mode: Literal['text','json_object','json_schema'] = 'json_object'
    response_schema: dict | None = None
    merge_prompt: str | None = Field(default=None, max_length=100000)
    prompt_id: str = Field(default='', max_length=120)
    prompt_version: str = Field(default='1', max_length=120)

    @model_validator(mode='after')
    def schema_valid(self):
        if self.response_mode=='json_schema' and self.response_schema is None: raise ValueError('JSON Schema is required')
        if self.response_schema is not None: check_schema(self.response_schema)
        return self


class Preferences(Strict):
    preferred: list[str] = Field(min_length=1, max_length=12)
    allow_fallback: bool = True


class RunRequest(Strict):
    delivery: Literal['sync','async'] = 'sync'
    operation: Operation
    input: Input
    instructions: Instructions
    model_preferences: Preferences
    deadline_seconds: int = Field(default=120, ge=1, le=1800)
    max_tokens: int = Field(default=3000, ge=16, le=65536)
    max_attempts: int = Field(default=3, ge=1, le=32)
    repair_format: bool = False
    temperature: float | None = Field(default=None, ge=0, le=2)
    thinking_mode: Literal['enabled','disabled'] | None = None
    client_reference: str = Field(default='', max_length=160)

    @model_validator(mode='after')
    def chunks_contract(self):
        if self.input.type=='text_chunks' and not self.instructions.merge_prompt:
            raise ValueError('caller must provide merge prompt for multi-stage execution')
        if self.input.type=='text_chunks' and self.max_attempts<len(self.input.chunks)+1:
            raise ValueError('max_attempts must cover every map stage and the final merge')
        return self
