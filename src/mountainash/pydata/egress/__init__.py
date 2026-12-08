"""
Egress module: relation result -> Python data.

``PythonColumns`` reads a result's Python values once, from Arrow (or from a Polars frame whose
Object columns have no Arrow form); ``EgressPydata`` builds dictionaries, tuples, named tuples,
indexed collections, dataclasses and Pydantic models from them.
"""

import lazy_loader

__getattr__, __dir__, __all__ = lazy_loader.attach(
    __name__,
    submodules=[],
    submod_attrs={
        "egress_pydata": ["EgressPydata"],  # PythonColumns stays internal
        "egress_helpers": ["apply_native_conversions_for_egress", "apply_custom_converters_to_python_data"],
    },
)
