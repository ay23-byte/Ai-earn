"""Safe, modular website and SaaS application project generator."""
from .generator import ApplicationGenerator, GeneratedApplication
from .templates import TEMPLATES, get_template, select_template

__all__ = ["ApplicationGenerator", "GeneratedApplication", "TEMPLATES", "get_template", "select_template"]
