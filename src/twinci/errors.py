"""C11: components translate external exceptions into these boundary errors."""


class TwinCIError(Exception):
    """Base component failure."""


class NetBoxUnavailableError(TwinCIError):
    """NetBox cannot be reached."""


class DataContractError(TwinCIError):
    """External input violates the structural contract."""


class RenderError(TwinCIError):
    """Lab files could not be generated."""


class LabError(TwinCIError):
    """Deploy, inspect, or cleanup failed, possibly after partial deployment."""


class ProbeError(TwinCIError):
    """Probe execution or parsing failed."""


class ReportingError(TwinCIError):
    """Write-back failed; the local validation verdict remains unchanged."""


class ConfigurationError(TwinCIError):
    """A component is missing required runtime configuration."""


class BaselineError(TwinCIError):
    """P5 target/preflight/Ansible application failed; no routing verdict is implied."""
