"""Fail-closed data preparation for future read-only WITSML servers.

This module does not expose a network service or poll a PLC. Protocol
implementations must independently validate their output against the relevant
official schemas before it can be published.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import math
from typing import Any, Iterable, Mapping, Optional, Tuple


@dataclass(frozen=True)
class ChannelMapping:
    source: str
    mnemonic: str
    unit: str
    unit_verified: bool = False

    def __post_init__(self):
        if not all(isinstance(v, str) and v.strip() for v in (self.source, self.mnemonic, self.unit)):
            raise ValueError('Source, mnemonic and unit are required')
        if self.unit_verified is not True:
            raise ValueError('Unit must be explicitly verified before publishing')


@dataclass(frozen=True)
class PublishedLog:
    """Explicit persisted identities, never derived from a changeable well name."""
    well_uid: str
    wellbore_uid: str
    log_uid: str
    channels: Tuple[ChannelMapping, ...]

    def __post_init__(self):
        for uid in (self.well_uid, self.wellbore_uid, self.log_uid):
            if not isinstance(uid, str) or not uid.strip() or uid != uid.strip():
                raise ValueError('Explicit well, wellbore and log identifiers are required')
        if not self.channels or not all(isinstance(c, ChannelMapping) for c in self.channels):
            raise ValueError('At least one verified channel is required')
        mnemonics = [channel.mnemonic.casefold() for channel in self.channels]
        if len(mnemonics) != len(set(mnemonics)):
            raise ValueError('Channel mnemonics must be unique within a log')


def prepare_sample(row: Mapping[str, Any], channels: Iterable[ChannelMapping]):
    """Prepare one historian row without interpolating or filling missing values."""
    timestamp = utc_timestamp(row.get('time'))
    return timestamp, {channel.mnemonic: numeric_sample(row, channel) for channel in channels}


def utc_timestamp(value: Any) -> datetime:
    """Reject missing or timezone-naive timestamps instead of inventing one."""
    if isinstance(value, datetime):
        timestamp = value
    elif isinstance(value, str) and value.strip():
        timestamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    else:
        raise ValueError('A timezone-aware sample timestamp is required')
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError('A timezone-aware sample timestamp is required')
    return timestamp.astimezone(timezone.utc)


def numeric_sample(row: Mapping[str, Any], mapping: ChannelMapping) -> Optional[float]:
    """Return a finite numeric reading, or None for missing/invalid values."""
    value = row.get(mapping.source)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return float(value) if math.isfinite(value) else None
    except (OverflowError, TypeError):
        return None
