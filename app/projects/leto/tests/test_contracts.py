import pytest
from leto.contracts import RunRequest, check_schema, validate_output
from leto.config import Config


def request(**kwargs):
    return RunRequest.model_validate({'operation':{'name':'atlas.test'},'input':{'type':'text','content':'prepared'},
      'instructions':{},'model_preferences':{'preferred':['local']},**kwargs})


def test_remote_reference_rejected_recursively():
    for schema in [{'properties':{'x':{'$ref':'http://localhost/private'}}},{'$ref':'file:///etc/passwd'}]:
        with pytest.raises(ValueError): check_schema(schema)


def test_local_reference_validates():
    schema={'$defs':{'s':{'type':'string'}},'type':'object','properties':{'x':{'$ref':'#/$defs/s'}}}
    check_schema(schema)
    assert validate_output('```json\n{"x":"yes"}\n```','json_schema',schema)=={'x':'yes'}
    with pytest.raises(Exception): validate_output('{"x":42}','json_schema',schema)


def test_untrusted_runtime_fields_rejected():
    with pytest.raises(ValueError): request(base_url='http://evil')
    with pytest.raises(ValueError): request(input={'type':'object_storage','content':'s3://bucket'})
    with pytest.raises(ValueError): request(input={'type':'text_chunks','chunks':['a','b']})
    with pytest.raises(ValueError): request(input={'type':'text_chunks','chunks':['a','b','c']},instructions={'merge_prompt':'merge'})


def test_production_cannot_use_dev_schema():
    with pytest.raises(ValueError): Config(environment='production',schema_name='leto_dev',endpoints={},callers={})
