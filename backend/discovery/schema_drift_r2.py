"""R2: conservative recursive JSON Schema inclusion, entirely offline.

The R1 implementation remains frozen for comparison. No execution or generation.
"""
from dataclasses import dataclass
import hashlib
from . import schema_drift as r1

@dataclass(frozen=True)
class ArrayDomain:
    items: object
    lo: int
    hi: int | None
    empty: bool


def _empty(d):
    if isinstance(d, (r1.ObjectDomain, ArrayDomain)):
        return d.empty
    return r1._empty(d)


def _cardinality(s, k, default):
    if k not in s:
        return default
    v = s[k]
    if type(v) not in (int, float) or v < 0 or int(v) != v:
        raise r1.Unsupported('invalid array cardinality: ' + k)
    return int(v)


def _parse(s, *, root=False):
    if root and (type(s) is not dict or s.get('type') != 'object'):
        raise r1.Unsupported('root must declare object type')
    if s is True:
        return r1.ANY
    if s is False:
        return r1.EMPTY
    if type(s) is not dict:
        raise r1.Unsupported('non-object schema')
    t = s.get('type')
    if t not in ('object', 'array'):
        return r1._domain(s)
    r1._annotations(s)
    allowed = {'type'} | r1.ANNOTATIONS
    if root:
        allowed.add('$schema')
        if '$schema' in s and s['$schema'] != r1.DIALECT:
            raise r1.Unsupported('unsupported schema dialect')
    if t == 'object':
        allowed |= {'properties', 'required', 'additionalProperties'}
    else:
        allowed |= {'items', 'minItems', 'maxItems'}
    if set(s) - allowed:
        raise r1.Unsupported('unsupported structural keywords: ' + ', '.join(sorted(set(s) - allowed)))
    if t == 'array':
        lo = _cardinality(s, 'minItems', 0)
        hi = _cardinality(s, 'maxItems', None)
        items = _parse(s.get('items', True))
        if _empty(items):
            hi = 0  # Only the empty array can satisfy an impossible items schema.
        return ArrayDomain(items, lo, hi, hi is not None and lo > hi)
    props, req, extra = s.get('properties', {}), s.get('required', []), s.get('additionalProperties', True)
    if type(props) is not dict or len(props) > r1.MAX_PROPERTIES or type(req) is not list or len(req) > r1.MAX_PROPERTIES or type(extra) is not bool:
        raise r1.Unsupported('unsupported object shape')
    if any(type(k) is not str for k in req) or len(set(req)) != len(req):
        raise r1.Unsupported('invalid required list')
    parsed = {k: _parse(v) for k, v in props.items()}
    d = r1.ObjectDomain(parsed, frozenset(req), extra, False)
    d.empty = any(_empty(d.domain(k)) for k in req)
    return d


def _subset(a, b):
    if _empty(a) or b is r1.ANY:
        return True
    if a is r1.ANY or _empty(b):
        return False
    if isinstance(a, r1.ObjectDomain) and isinstance(b, r1.ObjectDomain):
        if not b.required <= a.required or (a.additional and not b.additional):
            return False
        return all(_subset(a.domain(k), b.domain(k)) for k in a.props.keys() | b.props.keys() | a.required | b.required)
    if isinstance(a, ArrayDomain) and isinstance(b, ArrayDomain):
        if a.lo < b.lo or (b.hi is not None and (a.hi is None or a.hi > b.hi)):
            return False
        return a.hi == 0 or _subset(a.items, b.items)
    if isinstance(a, (r1.ObjectDomain, ArrayDomain)) or isinstance(b, (r1.ObjectDomain, ArrayDomain)):
        return False  # Supported scalar and structural types are disjoint.
    return r1._subset(a, b)


def compare_schemas(old, new):
    """Compare OLD -> NEW for the supported fragment, or explicitly abstain."""
    try:
        old_raw, new_raw = r1._check_json(old), r1._check_json(new)
        a, b = _parse(old, root=True), _parse(new, root=True)
    except r1.Unsupported as exc:
        return {'classification': 'unknown', 'reason': str(exc), 'old_subset_new': None, 'new_subset_old': None}
    ab, ba = _subset(a, b), _subset(b, a)
    label = ('identical' if old_raw == new_raw else 'equivalent') if ab and ba else 'expanded' if ab else 'restricted' if ba else 'incomparable'
    return {'classification': label, 'old_subset_new': ab, 'new_subset_old': ba,
            'old_unsatisfiable': _empty(a), 'new_unsatisfiable': _empty(b),
            'old_hash': hashlib.sha256(old_raw).hexdigest(), 'new_hash': hashlib.sha256(new_raw).hexdigest()}
