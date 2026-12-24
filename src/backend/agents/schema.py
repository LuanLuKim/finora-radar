"""Check the JSON Schema subset used by business prompts and tools."""
from __future__ import annotations

import math

_KINDS = {'object': (dict,), 'array': (list,), 'string': (str,), 'integer': (int,),
          'number': (int, float), 'boolean': (bool,), 'null': (type(None),)}
_KEYWORDS = {'type', 'properties', 'required', 'additionalProperties', 'items', 'enum', 'const',
             'description', 'title', 'minimum', 'maximum', 'minItems', 'maxItems', 'minLength', 'maxLength'}


def schema_issue(value: object, schema: dict, path: str = '$') -> str | None:
    """Name the first rule a value breaks and where, without repeating the value itself."""
    if set(schema) - _KEYWORDS:
        raise ValueError('unsupported JSON Schema keyword')
    kind = schema.get('type')
    if kind and not any(type(value) in _KINDS[item] for item in (kind if isinstance(kind, list) else [kind])):
        return f'{path}: type must be {" or ".join(kind) if isinstance(kind, list) else kind}'
    if 'enum' in schema and not any(type(value) is type(item) and value == item for item in schema['enum']):
        return f'{path}: must be one of {", ".join(map(str, schema["enum"]))}'
    if 'const' in schema and (type(value) is not type(schema['const']) or value != schema['const']):
        return f'{path}: must be {schema["const"]}'
    if isinstance(value, dict):
        if missing := [key for key in schema.get('required', []) if key not in value]:
            return f'{path}: missing {", ".join(missing)}'
        properties, additional = schema.get('properties', {}), schema.get('additionalProperties', True)
        for key, item in value.items():
            if key not in properties and additional is False:
                return f'{path}: only {", ".join(properties)} allowed'
            rule = properties.get(key, additional)
            if isinstance(rule, dict) and (issue := schema_issue(item, rule, f'{path}.{key}' if key in properties else
                                                                 f'{path}.*')):
                return issue
    if isinstance(value, list):
        low, high = schema.get('minItems', 0), schema.get('maxItems', math.inf)
        if not low <= len(value) <= high:
            return f'{path}: needs {low} to {high} items'
        return next((issue for index, item in enumerate(value)
                     if (issue := schema_issue(item, schema.get('items', {}), f'{path}[{index}]'))), None)
    if isinstance(value, str) and not schema.get('minLength', 0) <= len(value) <= schema.get('maxLength', math.inf):
        return f'{path}: length must be {schema.get("minLength", 0)} to {schema.get("maxLength", "any")} characters'
    if type(value) in (int, float) and not schema.get('minimum', -math.inf) <= value <= schema.get('maximum', math.inf):
        return f'{path}: must be {schema.get("minimum", "any")} to {schema.get("maximum", "any")}'
    return None


def check_schema(value: object, schema: dict) -> bool:
    return schema_issue(value, schema) is None
