import moot


def test_version():
    assert moot.__version__


def test_monty_runs(pool):
    with pool.checkout() as session:
        assert session.feed_run("1 + 1") == 2
