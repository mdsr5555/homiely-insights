"""CI runs the tests in parts (TEST_SHARD, tests/conftest.py): whole files, about the same size,
every test in exactly one part."""
from types import SimpleNamespace

from .conftest import shard


def test_parts_hold_whole_files_about_the_same_size_and_every_test_once():
    items = [SimpleNamespace(nodeid=f"tests/test_{f}.py::t{n}") for f, count in (("a", 9), ("b", 5), ("c", 4), ("d", 3), ("e", 1))
             for n in range(count)]
    parts = [shard(items, k, 3) for k in (1, 2, 3)]
    assert sorted(i.nodeid for p in parts for i in p) == sorted(i.nodeid for i in items)
    assert [len(p) for p in parts] == [9, 6, 7]
    for p in parts:  # a file is never split
        files = {i.nodeid.split("::")[0] for i in p}
        assert all(sum(1 for i in items if i.nodeid.startswith(f)) == sum(1 for i in p if i.nodeid.startswith(f)) for f in files)
