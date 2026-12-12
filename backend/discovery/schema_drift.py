"""Offline compatibility of a deliberately small JSON Schema fragment.

No server discovery, invocation, input generation, reference retrieval or I/O.
Compare acceptance sets, not implementation behaviour or security properties.
"""
from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
import math

MAX_BYTES = 65536
MAX_NODES = 2048
MAX_DEPTH = 12
MAX_PROPERTIES = 64
MAX_ENUM = 64
ANNOTATIONS = {'title', 'description', '$comment', 'default', 'examples', 'deprecated', 'readOnly', 'writeOnly'}
DIALECT = 'https://json-schema.org/draft/2020-12/schema'

class Unsupported(ValueError):
    pass


def _check_json(value):
    stack = [(value, 0)]
    seen = 0
    text = 0
    while stack:
        x, depth = stack.pop()
        seen += 1
        if depth > MAX_DEPTH or seen > MAX_NODES:
            raise Unsupported('JSON structural budget exceeded')
        t = type(x)
        if t is str:
            if len(x) > 4096:
                raise Unsupported('string budget exceeded')
            try:
                text += len(x.encode('utf-8'))
            except UnicodeError:
                raise Unsupported('invalid Unicode') from None
        elif t is int:
            if x.bit_length() > 53:
                raise Unsupported('integer representation exceeds supported range')
        elif t is float:
            if not math.isfinite(x) or abs(x) > 2**53-1:
                raise Unsupported('unsupported numeric representation')
        elif t in (dict, list):
            if seen + len(stack) + len(x)*(2 if t is dict else 1) > MAX_NODES:
                raise Unsupported('JSON node budget exceeded')
            if t is dict:
                for k, v in x.items():
                    if type(k) is not str:
                        raise Unsupported('non-string key')
                    stack.extend(((k, depth+1), (v, depth+1)))
            else:
                stack.extend((v, depth+1) for v in x)
        elif t not in (bool, type(None)):
            raise Unsupported('not built-in JSON data')
        if text > MAX_BYTES:
            raise Unsupported('text budget exceeded')
    raw = json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    if len(raw) > MAX_BYTES:
        raise Unsupported('encoded schema budget exceeded')
    return raw


def _annotations(s):
    for k in ('title', 'description', '$comment'):
        if k in s and type(s[k]) is not str:
            raise Unsupported('invalid annotation: '+k)
    for k in ('deprecated','readOnly','writeOnly'):
        if k in s and type(s[k]) is not bool:
            raise Unsupported('invalid annotation: '+k)
    if 'examples' in s and type(s['examples']) is not list:
        raise Unsupported('invalid examples annotation')


def _value_key(x):
    if type(x) is bool: return ('boolean', x)
    if x is None: return ('null', None)
    if type(x) is str: return ('string', x)
    if type(x) in (int, float): return ('numeric', Fraction(x))
    raise Unsupported('non-scalar enum or const')

@dataclass(frozen=True)
class Domain:
    kind: str
    lo: int | None = None
    hi: int | None = None
    finite: frozenset | None = None

EMPTY = Domain('empty', finite=frozenset())
ANY = Domain('any')


def _contains(d, key):
    if d.kind == 'any': return True
    if d.finite is not None: return key in d.finite
    kind, v = key
    if d.kind == 'integer':
        if kind != 'numeric' or v.denominator != 1: return False
        n = v
    elif d.kind == 'string':
        if kind != 'string': return False
        n = len(v)
    else:
        return False
    return (d.lo is None or n >= d.lo) and (d.hi is None or n <= d.hi)


def _domain(s):
    if type(s) is not dict: raise Unsupported('boolean/non-object property schema')
    _annotations(s)
    t = s.get('type')
    if t not in ('integer','string','boolean','null'):
        raise Unsupported('unsupported scalar type')
    allowed = {'type','enum','const'} | ANNOTATIONS
    lo = hi = None
    if t == 'integer':
        allowed |= {'minimum','maximum','exclusiveMinimum','exclusiveMaximum'}
        for k in ('minimum','maximum','exclusiveMinimum','exclusiveMaximum'):
            if k not in s: continue
            v = s[k]
            if type(v) not in (int,float): raise Unsupported('invalid numeric bound')
            # JSON Schema integer values; exact binary-float semantics for parsed numbers.
            if k == 'minimum': n = math.ceil(v)
            elif k == 'exclusiveMinimum': n = math.floor(v)+1
            elif k == 'maximum': n = math.floor(v)
            else: n = math.ceil(v)-1
            if k in ('minimum','exclusiveMinimum'): lo = n if lo is None else max(lo,n)
            else: hi = n if hi is None else min(hi,n)
    elif t == 'string':
        allowed |= {'minLength','maxLength'}
        lo = 0
        for k in ('minLength','maxLength'):
            if k not in s: continue
            v = s[k]
            if type(v) not in (int,float) or v < 0 or int(v) != v:
                raise Unsupported('invalid string length')
            if k == 'minLength': lo = int(v)
            else: hi = int(v)
    if set(s)-allowed: raise Unsupported('unsupported property keywords: '+', '.join(sorted(set(s)-allowed)))
    d = Domain(t, lo, hi)
    if t == 'boolean': d = Domain(t, finite=frozenset({('boolean',True),('boolean',False)}))
    if t == 'null': d = Domain(t, finite=frozenset({('null',None)}))
    if lo is not None and hi is not None and lo > hi: d = EMPTY
    if 'enum' in s:
        e = s['enum']
        if type(e) is not list or not 1 <= len(e) <= MAX_ENUM:
            raise Unsupported('unsupported enum size')
        keys = [_value_key(x) for x in e]
        if len(set(keys)) != len(keys): raise Unsupported('duplicate enum values')
        d = Domain(t, finite=frozenset(k for k in keys if _contains(d,k)))
    if 'const' in s:
        k = _value_key(s['const'])
        d = Domain(t, finite=frozenset({k}) if _contains(d,k) else frozenset())
    return d


def _empty(d): return d.finite == frozenset()


def _subset(a,b):
    if _empty(a) or b.kind == 'any': return True
    if a.kind == 'any' or _empty(b): return False
    if a.finite is not None: return all(_contains(b,k) for k in a.finite)
    if b.finite is not None:
        if a.kind == 'integer' and a.lo is not None and a.hi is not None:
            if a.hi-a.lo+1 > len(b.finite): return False
            return all(_contains(b,('numeric',Fraction(v))) for v in range(a.lo,a.hi+1))
        if a.kind == 'string' and a.hi == 0: return _contains(b,('string',''))
        return False
    if a.kind != b.kind: return False
    return (b.lo is None or (a.lo is not None and a.lo >= b.lo)) and (b.hi is None or (a.hi is not None and a.hi <= b.hi))

@dataclass
class ObjectDomain:
    props: dict
    required: frozenset
    additional: bool
    empty: bool

    def domain(self,k): return self.props.get(k,ANY if self.additional else EMPTY)


def _parse(s):
    if type(s) is not dict or s.get('type') != 'object': raise Unsupported('root must declare object type')
    _annotations(s)
    if '$schema' in s and s['$schema'] != DIALECT: raise Unsupported('unsupported schema dialect')
    allowed = {'type','properties','required','additionalProperties','$schema'} | ANNOTATIONS
    if set(s)-allowed: raise Unsupported('unsupported root keywords: '+', '.join(sorted(set(s)-allowed)))
    p, r, extra = s.get('properties',{}), s.get('required',[]), s.get('additionalProperties',True)
    if type(p) is not dict or len(p)>MAX_PROPERTIES or type(r) is not list or len(r)>MAX_PROPERTIES or type(extra) is not bool:
        raise Unsupported('unsupported object shape')
    if any(type(k) is not str for k in r) or len(set(r))!=len(r): raise Unsupported('invalid required list')
    props = {k:_domain(v) for k,v in p.items()}
    o = ObjectDomain(props, frozenset(r), extra, False)
    o.empty = any(_empty(o.domain(k)) for k in r)
    return o


def _object_subset(a,b):
    if a.empty: return True
    if b.empty: return False
    if not b.required <= a.required: return False
    if a.additional and not b.additional: return False
    return all(_subset(a.domain(k),b.domain(k)) for k in a.props.keys() | b.props.keys() | a.required | b.required)


def compare_schemas(old,new):
    """Direction is OLD -> NEW; 'incomparable' includes overlap and disjointness.

    Absent $schema means assumed Draft 2020-12. Unsupported cases abstain,
    including identical unsupported schemas. Hashes here are comparison-local.
    """
    try:
        old_raw,new_raw = _check_json(old),_check_json(new)
        a,b = _parse(old),_parse(new)
    except Unsupported as e:
        return {'classification':'unknown','reason':str(e),'old_subset_new':None,'new_subset_old':None}
    ab,ba = _object_subset(a,b),_object_subset(b,a)
    kind = ('identical' if old_raw==new_raw else 'equivalent') if ab and ba else 'expanded' if ab else 'restricted' if ba else 'incomparable'
    return {'classification':kind,'old_subset_new':ab,'new_subset_old':ba,'old_unsatisfiable':a.empty,'new_unsatisfiable':b.empty,'old_hash':hashlib.sha256(old_raw).hexdigest(),'new_hash':hashlib.sha256(new_raw).hexdigest()}
