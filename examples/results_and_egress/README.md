# Results and egress

How do I get rows out of a relation as dicts, dataclasses or Pydantic models?

[example.py](example.py): run from the repository root, after the [shared setup](../README.md#setup):

```bash
hatch run test:python examples/results_and_egress/example.py
```

Expected output:

```text
dicts: {'order_id': 1, 'customer_id': 10, 'amount': 120.0}
tuples: (1, 10, 120.0)
columns: {'order_id': [1, 2, 5], 'customer_id': [10, 11, 11], 'amount': [120.0, 80.0, 50.0]}
dataclass: Order(order_id=1, amount=120.0, note='none')
pydantic: order_id='1' amount=120.0
```

`to_dicts()`, `to_tuples()` and `to_dict()` return plain Python rows or columns. `to_dataclasses` and `to_pydantic` build one object per row, matching columns to fields by name, and ignore any column that has no field, here `customer_id`, which the objects lack. A field with a default and no column keeps its default (`note='none'` in the dataclass line); a required field with no column raises `MissingModelFieldsError`. Pydantic coerces `order_id` to the model's `str`.

Book: [Egress formats](https://docs.mountainash.io/mountainash/chapters/08-collecting-results/#egress-formats). Next: [python_data_in](../python_data_in/).
