"""Per-rig publication configuration primitives, not a protocol endpoint.

Historian values are already acquired/converted. This layer records the
acquisition conversion as evidence but never applies it a second time.
"""
from dataclasses import dataclass, replace
from typing import Mapping, Tuple

from services.witsml_publishing import ChannelMapping, numeric_sample


def _required(value, label):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise ValueError(f'{label} is required')
    return value


@dataclass(frozen=True)
class RigProfile:
    rig_id: str
    rig_name: str
    rig_type: str

    def __post_init__(self):
        for value, label in ((self.rig_id, 'rig ID'), (self.rig_name, 'rig name'), (self.rig_type, 'rig type')):
            _required(value, label)


@dataclass(frozen=True)
class RigWellBinding:
    rig_id: str
    well_uid: str
    wellbore_uid: str
    device_name: str

    def __post_init__(self):
        for value, label in ((self.rig_id, 'rig ID'), (self.well_uid, 'well UID'),
                             (self.wellbore_uid, 'wellbore UID'), (self.device_name, 'device')):
            _required(value, label)


@dataclass(frozen=True)
class RigCurve:
    rig_id: str
    source_field: str
    mnemonic: str
    source_unit: str
    acquisition_conversion: str
    historian_unit: str
    output_unit: str
    enabled: bool = False
    verified: bool = False
    verification_evidence: str = ''

    def __post_init__(self):
        for value, label in ((self.rig_id, 'rig ID'), (self.source_field, 'historian field'),
                             (self.mnemonic, 'mnemonic'), (self.source_unit, 'source unit'),
                             (self.acquisition_conversion, 'existing conversion'),
                             (self.historian_unit, 'historian unit'), (self.output_unit, 'output unit')):
            _required(value, label)
        if self.verified and not self.verification_evidence.strip():
            raise ValueError('Verified curves require evidence')
        if self.enabled and (not self.verified or self.historian_unit != self.output_unit):
            raise ValueError('Publication requires verification and matching historian/output units')


def instantiate_template(template: Tuple[RigCurve, ...], rig_id: str) -> Tuple[RigCurve, ...]:
    """Templates must be reviewed independently for each installation."""
    _required(rig_id, 'rig ID')
    return tuple(replace(curve, rig_id=rig_id, enabled=False, verified=False,
                         verification_evidence='') for curve in template)


def validate_catalog(profiles: Tuple[RigProfile, ...], bindings: Tuple[RigWellBinding, ...]):
    """Reject conflicting well ownership instead of guessing a rig identity."""
    ids = [profile.rig_id for profile in profiles]
    if len(ids) != len(set(ids)):
        raise ValueError('Duplicate rig profile ID')
    owners = {}
    seen = set()
    for binding in bindings:
        if binding.rig_id not in ids:
            raise ValueError('Well binding references an unknown rig profile')
        if binding.well_uid in owners and owners[binding.well_uid] != binding.rig_id:
            raise ValueError('Well is assigned to more than one rig profile')
        owners[binding.well_uid] = binding.rig_id
        identity = (binding.well_uid, binding.wellbore_uid)
        if identity in seen:
            raise ValueError('Duplicate wellbore publication binding')
        seen.add(identity)


def publish_values(profile: RigProfile, binding: RigWellBinding, requested_well: str,
                   requested_wellbore: str, device_name: str,
                   curves: Tuple[RigCurve, ...], row: Mapping):
    """Fail closed on identity conflicts; missing samples stay unavailable."""
    if (profile.rig_id != binding.rig_id or requested_well != binding.well_uid or
            requested_wellbore != binding.wellbore_uid or device_name != binding.device_name):
        raise ValueError('Rig, well, wellbore or device does not match its binding')
    if any(curve.rig_id != profile.rig_id for curve in curves):
        raise ValueError('Curve belongs to a different rig profile')
    active = [curve for curve in curves if curve.enabled and curve.verified]
    keys = [curve.mnemonic.casefold() for curve in active]
    if len(keys) != len(set(keys)):
        raise ValueError('Duplicate published mnemonic')
    return {curve.mnemonic: numeric_sample(row, ChannelMapping(
        curve.source_field, curve.mnemonic, curve.output_unit, True)) for curve in active}
