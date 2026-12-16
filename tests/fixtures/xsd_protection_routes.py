"""Route classification for declared XSD result protection (backlog 408), closed over ALL_BACKENDS."""
# Native XSD parse silently returns NULL on invalid input (declared RESULT_PROTECTION).
PROTECTED = ["pandas", "narwhals-polars", "narwhals-pandas", "narwhals-lazy", "narwhals-pyarrow", "ibis-duckdb"]
# The engine already raises its own error (left as is, owner decision 2026-12-10).
ENGINE_RAISES = ["polars", "polars-lazy"]
# Declared GATE refusal of throw mode.
REFUSED = ["ibis-sqlite"]
EXECUTES_THROW = PROTECTED + ENGINE_RAISES
NARWHALS_PROTECTED = [name for name in PROTECTED if name != "ibis-duckdb"]  # accept Narwhals native expressions
