"""R3.2: exact rational numeric intervals plus R3.1 dialect handling."""
from ._schema_drift_r3_core import compare_analytic

def compare_schemas(old, new):
    return compare_analytic(old, new, mode=2)
