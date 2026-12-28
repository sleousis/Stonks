"""One module per data source, named after its ``source_id``.

A case module gives the contract suite (``tests/contract/test_data_sources.py``)
the source on recorded answers. It defines:

- ``make(mode)``: the source, answering offline in one of :data:`kit.Mode`;
- ``ARGS`` (optional): ``{method: {parameter: value}}`` where the recording
  needs other arguments than :data:`kit.DEFAULTS`;
- ``VOLUME_GAP`` (optional): why the daily volume is not as traded yet.

A new source is one new file here. No list names the sources.
"""
