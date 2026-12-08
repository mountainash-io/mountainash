"""
mountainash-pydata: Python Data Conversion for DataFrames

This package provides bidirectional conversion between Python data structures
and DataFrames:

- **Ingress**: Python data (dataclass, Pydantic, dict, list) → Arrow table
- **Egress**: relation result → Python data (dataclass, Pydantic, dict, list)

Example:
    from mountainash.pydata import constants

    # Ingress: Python → Arrow
    from mountainash.pydata.ingress.pydata_ingress_factory import PydataIngressFactory

    # Egress: result → Python
    from mountainash.pydata.egress.egress_pydata import EgressPydata
"""

from __future__ import annotations

from .ingress.pydata_ingress import PydataIngress

__all__: list[str] = [
    # Public API will be added as modules are stabilized
    "PydataIngress"
]
