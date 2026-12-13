"""R3.1: offline common-fragment dialect adaptation; R1/R2 remain frozen."""
import hashlib
from . import schema_drift as r1, schema_drift_r2 as r2

# Explicit allowlist of standard meta-schema identifiers and empty-fragment variants.
DIALECTS = {
    'http://json-schema.org/draft-06/schema': 'draft6',
    'http://json-schema.org/draft-07/schema': 'draft7',
    'https://json-schema.org/draft/2019-09/schema': '2019-09',
    'https://json-schema.org/draft/2020-12/schema': '2020-12',
}

def dialect(schema):
    if type(schema) is not dict or '$schema' not in schema:
        return 'assumed-2020-12'
    uri = schema['$schema']
    if type(uri) is not str:
        return 'invalid-dialect'
    if uri.endswith('#'):
        uri = uri[:-1]
    if uri == 'http://json-schema.org/draft-04/schema':
        return 'draft4'
    return DIALECTS.get(uri, 'unknown-dialect')


def prepare(schema):
    raw = r1._check_json(schema)
    d = dialect(schema)
    if d in ('draft4', 'unknown-dialect', 'invalid-dialect'):
        raise r1.Unsupported('unsupported dialect: ' + d)
    if type(schema) is not dict:
        raise r1.Unsupported('root must declare object type')
    # Change only the root dialect marker on a shallow copy. R2 rejects every
    # assertion outside its common fragment, including nested dialects/refs,
    # format, tuple arrays and composition. Original schema is never modified.
    normalized = dict(schema)
    if '$schema' in normalized:
        normalized['$schema'] = r1.DIALECT
    domain = r2._parse(normalized, root=True)
    return raw, domain, d


def compare_schemas(old, new):
    try:
        a_raw, a, da = prepare(old)
        b_raw, b, db = prepare(new)
    except r1.Unsupported as e:
        return {'classification':'unknown','reason':str(e),'old_subset_new':None,'new_subset_old':None}
    ab, ba = r2._subset(a,b), r2._subset(b,a)
    label = ('identical' if a_raw == b_raw else 'equivalent') if ab and ba else 'expanded' if ab else 'restricted' if ba else 'incomparable'
    return {'classification':label,'old_subset_new':ab,'new_subset_old':ba,
            'old_unsatisfiable':r2._empty(a),'new_unsatisfiable':r2._empty(b),
            'old_hash':hashlib.sha256(a_raw).hexdigest(),'new_hash':hashlib.sha256(b_raw).hexdigest(),
            'old_dialect':da,'new_dialect':db,'method':'common-fragment-analytic-r31'}
