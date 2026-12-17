"""Shared executor identities and tool capabilities."""
from enum import Enum


class Variant(str, Enum):
    CODE = "code"
    TOOLS = "tools"
    CODE_CLAIMS = "code+claims"
    TOOLS_CLAIMS = "tools+claims"
    VALIDATED = "validated"


VARIANTS = tuple(variant.value for variant in Variant)
CODE_VARIANTS = frozenset((Variant.CODE, Variant.CODE_CLAIMS))
CLAIM_VARIANTS = frozenset((Variant.CODE_CLAIMS, Variant.TOOLS_CLAIMS, Variant.VALIDATED))
