"""Driver protocol for the M4-A benchmark (INTERFACES 5.2).

A driver executes declarative actor steps against a page and exposes ground
truth for oracle evaluation. Drivers never decide success: the runner pairs
each actor run with an oracle over observed context.
"""


class DriverError(RuntimeError):
    """Step failure with a stable error_class for the benchmark report."""

    def __init__(self, error_class, message=""):
        super().__init__(message or error_class)
        self.error_class = error_class


class Driver:
    """Minimal protocol.

    open(config)      -> None          config: {base, partner, out_dir}
    close()           -> None
    step(step, ctx)   -> None          raise DriverError on failure
    observe(target)   -> {"visible": bool, ...}
    page_text()       -> str           visible text of the current page
    url()             -> str
    files()           -> [str]         files saved during this run
    get_state()       -> dict          fixture server ground truth
    inject(spec)      -> None          v1: {"op": "tab_steal"}
    """

    def open(self, config):
        raise NotImplementedError

    def close(self):
        raise NotImplementedError

    def step(self, step, ctx):
        raise NotImplementedError

    def observe(self, target):
        raise NotImplementedError

    def page_text(self):
        return ""

    def url(self):
        return ""

    def files(self):
        return []

    def get_state(self):
        return {}

    def inject(self, spec):
        raise DriverError("unsupported_inject", str(spec))
