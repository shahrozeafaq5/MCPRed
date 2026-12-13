"""R3.3: type unions, nullable types, anyOf and conservative allOf."""
from ._schema_drift_r3_core import compare_analytic

def compare_schemas(old, new):
    return compare_analytic(old, new, mode=3)
