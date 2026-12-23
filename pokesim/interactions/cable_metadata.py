"""Shared verified Gen1 link metadata, including Yellow, from pokecore."""
from pokecore.gen1_link_metadata import (
    ADAPTER_ID as ADAPTER_ID,
    BUILDS as BUILDS,
    SOURCE_REVISION as SOURCE_REVISION,
    YELLOW_CODE as YELLOW_CODE,
)

# Raised when Gold, Silver or Crystal reports the incoming Pokémon "appears to be abnormal".
ABNORMAL = 'The Gold, Silver or Crystal game rejected the incoming Pokémon as abnormal'
# How a link worker ends when it could not read or write its working files (link_worker.main).
FILE_FAILURE = 'Cable session could not read or write its files'
