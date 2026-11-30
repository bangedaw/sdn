"""Common schema primitives; imports no component or other model module."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.1"
SchemaVersion = Literal["1.1"]
NonNegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Percentage = Annotated[float, Field(ge=0, le=100, allow_inf_nan=False)]
ASN = Annotated[int, Field(ge=1, le=4294967295)]
NodeName = Annotated[str, Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")]
InterfaceName = Annotated[str, Field(pattern=r"^(lo|eth[1-9][0-9]*)$")]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_default=True)
