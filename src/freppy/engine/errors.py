from ..interfaces import WorkerError


class NotFound(LookupError):
    pass


class Conflict(RuntimeError):
    pass


class BudgetExceeded(WorkerError):
    pass
