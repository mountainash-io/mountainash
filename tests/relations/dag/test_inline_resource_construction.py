"""Inline resource data builds its values with the PyData constructor, then converges (A4, A7)."""
from __future__ import annotations

import uuid

import narwhals as nw
import polars as pl
import pytest

from mountainash.core.errors import BackendConversionError, PydataConstructionError
from mountainash.typespec.datapackage import DataResource

from .test_resource_read_cross_backend import _collect_pl, _get_ibis_ext, _get_narwhals_ext, _get_polars_ext

EXTENSIONS = {"polars": _get_polars_ext, "narwhals": _get_narwhals_ext, "ibis": _get_ibis_ext}


@pytest.fixture(params=list(EXTENSIONS))
def extension(request):
    return EXTENSIONS[request.param]()


def inline(data, **kwargs) -> DataResource:
    return DataResource(name="t", data=data, format="json", **kwargs)


def test_every_backend_reads_every_inline_value_with_the_constructor_rules(extension):
    frame = _collect_pl(extension.read_resource(inline([{"a": 1}] * 150 + [{"a": 2.5}, {"b": "late"}])))
    assert frame.schema == {"a": pl.Float64, "b": pl.String}
    assert frame["a"].to_list()[-2:] == [2.5, None]
    assert frame["b"].to_list()[-1] == "late"


def test_an_inexact_inline_mix_is_a_typed_error_on_every_backend(extension):
    with pytest.raises(PydataConstructionError):
        extension.read_resource(inline([{"a": 1}, {"a": "x"}]))


def test_inline_dict_of_lists_reads_the_same_everywhere(extension):
    frame = _collect_pl(extension.read_resource(inline({"a": [1, 2], "b": ["x", None]})))
    assert frame.to_dict(as_series=False) == {"a": [1, 2], "b": ["x", None]}


def test_polars_keeps_inline_object_values_as_the_original_objects():
    marker = uuid.uuid4()
    lazy = _get_polars_ext().read_resource(inline([{"id": marker}]))
    assert lazy.collect()["id"].to_list()[0] is marker


def test_narwhals_without_a_destination_keeps_inline_objects_lazily_in_polars():
    marker = uuid.uuid4()
    lazy = _get_narwhals_ext().read_resource(inline([{"id": marker}]))
    assert isinstance(lazy, nw.LazyFrame)
    assert lazy.collect().to_native()["id"].to_list()[0] is marker


def test_ibis_cannot_hold_inline_objects_and_says_so():
    with pytest.raises(BackendConversionError):
        _get_ibis_ext().read_resource(inline([{"id": uuid.uuid4()}]))
