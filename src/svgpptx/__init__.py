"""Convert SVG figures into editable single-slide PPTX files."""
from .api import (ConversionResult, ConversionWarning, Converter, ConverterConfig, ErrorCode, IsolationConfig,
                  IsolationUnavailableError)

__version__ = "1.0.0"

__all__ = [
    "ConversionResult",
    "ConversionWarning",
    "Converter",
    "ConverterConfig",
    "ErrorCode",
    "IsolationConfig",
    "IsolationUnavailableError",
    "__version__",
]
