"""Offline evidence reconciliation, not an execution or authenticity verifier."""
from .audit import InputError, audit

__all__ = ["InputError", "audit"]
