"""Read-only OCS calculator and L0 event evaluator."""
from .combat import calculate
from .probability import evaluate

__all__ = ['calculate', 'evaluate']
